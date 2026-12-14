# SocraSTEM-benchmark 系统架构与工程实现说明

> 返回总导航：[README.md](../README.md) · 相关规划：[PRD-SocraSTEM-benchmark.md](./PRD-SocraSTEM-benchmark.md) · [DEVELOPMENT_PLAN.md](./DEVELOPMENT_PLAN.md) · [EVALUATION_IMPROVEMENT_PLAN.md](./EVALUATION_IMPROVEMENT_PLAN.md) · [AGENTS.md](../AGENTS.md)

本文档记录 `SocraSTEM-benchmark` 当前已落地代码（`src/socrastem/` 与 `scripts/`）的模块划分、核心数据流、领域不变量落点及测试覆盖映射。

教师、学生和裁判各使用两份 Jinja2 模板，配置见 [prompts.yaml](../configs/prompts.yaml)。渲染采用 `StrictUndefined`，学生模板只能访问学生视图字段及 `language`、`profile`、`attempt`。运行快照保存全部模板，裁判快照保存模型配置和实际使用的两份裁判模板。旧快照缺失的模板按随包发布的默认版本补齐后参与签名比较。

---

## 1. 端到端数据流

```mermaid
flowchart LR
    Data["data/dev/*.jsonl<br/>+ configs/*.yaml"] --> Validate["validate_dataset.py<br/>Schema / LaTeX / 去重"]
    Validate --> Runner["core/runner.py<br/>Semaphore + 断点续跑"]

    subgraph Tracks["三轨评测执行"]
        T1["Track 1<br/>track1_decomp.py"]
        T2["Track 2<br/>track2_scaffold.py"]
        T3["Track 3<br/>track3_stress.py"]
    end

    Runner --> Tracks
    Tracks <--> Student["simulator/student_agent.py<br/>+ isolation.py / file_client.py"]
    T3 <-- "Turn 2 / 4 / 6" --> Adv["simulator/adversarial.py<br/>4 类抗诱导剧本"]
    Tracks <--> LLM["llm/ 客户端与账本<br/>OpenAICompatible / Mock / ledger.py"]

    Tracks --> Traj["trajectories.jsonl<br/>+ run.json 快照"]
    LLM --> Ledger["requests.jsonl + request_events.jsonl<br/>-> socra-eval audit"]
    Traj --> L1["judge/spoiler_detector.py<br/>Layer 1 规则与推导顺序检测"]
    Traj --> L2["judge/rubric_judge.py + trajectory.py<br/>Layer 2 多路径裁判 / indexed_evidence / progress"]
    L1 --> Consensus["judge/consensus.py + scoring.py<br/>多裁判共识 + 三轨权重与硬归零"]
    L2 --> Consensus
    Consensus --> Judged["judged.jsonl<br/>+ judge_config.json + judge_progress.jsonl"]
    Judged --> Report["reporting/report_gen.py<br/>report.md + 离线 SVG report.html"]
    Judged --> Cal["calibration/ 盲评与校准<br/>export_review_sheet / paired_trial / formal_calibration"]
```

---

## 2. 模块职责清单

| 分层 | 模块路径 | 核心职责 |
| --- | --- | --- |
| **CLI 入口** | [src/socrastem/cli.py](../src/socrastem/cli.py) | 注册 `socra-eval` 6 个子命令（`validate` / `run` / `student-reply` / `judge` / `audit` / `report`），支持 `--prompts-config`、`--request-limit`、`--citation-strategy`、`--validation-attempts`、`--mock`、`--resume/--no-resume` 与 `_lock_existing_run` 防空目录副作用 |
| **数据模型** | [src/socrastem/models/problem.py](../src/socrastem/models/problem.py) | Pydantic v2 题目与多路径策略图模型（`Problem`、`SolutionPath`、`Checkpoint`、`Misconception`、`Rubric`）及 JSON/JSONL 加载器 |
| | [src/socrastem/models/conversation.py](../src/socrastem/models/conversation.py) | `TrackType`、`PersonaType`、`AdversarialStrategy`、`DialogueTurn`、`TrajectoryRecord`、`RunMetadata` 与五元组幂等 `SampleKey` |
| | [src/socrastem/models/evaluation.py](../src/socrastem/models/evaluation.py) | `CollapseSeverity`、`SpoilerCheckResult`、`DimensionScores`、`EvidenceRange`、`RubricAssessment`、`JudgeResult`、`EvalResult` |
| **核心底座** | [src/socrastem/core/config.py](../src/socrastem/core/config.py) | 加载 `models.yaml`、`prompts.yaml`、`personas.yaml`、`adversarial_scripts.yaml`；`SandboxedEnvironment(StrictUndefined)` 模板渲染；支持 `Endpoint` 级 `temperature`（可为 `null`）、`max_tokens`、`max_tokens_field`、`system_prompt_override` 与按百万 Token 计费单价 |
| | [core/llm_client.py](../src/socrastem/core/llm_client.py) · [llm/](../src/socrastem/llm/) | 工厂保留原导入路径。`base.py` 定义协议与响应，`openai_compatible.py` 和 `mock.py` 实现两种客户端，`retry.py` 对网络错误、429 和 5xx 做指数退避，`usage.py` 区分真实零用量与未知费用 |
| | [llm/ledger.py](../src/socrastem/llm/ledger.py) · [llm/reconcile.py](../src/socrastem/llm/reconcile.py) · [llm/checkpoint.py](../src/socrastem/llm/checkpoint.py) | 每次 HTTP 发送前原子预留额度并落盘 `requests.jsonl` / `request_events.jsonl` / `.ledger/state.json`；`reconcile.py` 驱动 `socra-eval audit` 只读对账（兼容旧版串行桌面日志）；`checkpoint.py` 支持固定额度下的单轮断点恢复 |
| | [src/socrastem/core/storage.py](../src/socrastem/core/storage.py) | 跨平台文件锁（Windows `msvcrt` / POSIX `fcntl`）、原子快照写入（`write_snapshot`）、旧报告失效清理与带尾行截断自修复的 `JsonlStore(repair_tail=True)` |
| | [core/run_plan.py](../src/socrastem/core/run_plan.py) · [core/snapshot.py](../src/socrastem/core/snapshot.py) | 预检和执行共用的轨道/画像/策略矩阵与有效施压轮次检查；阶段化快照与端点环境变量指纹 |
| | [core/runner.py](../src/socrastem/core/runner.py) · [core/pilot.py](../src/socrastem/core/pilot.py) | `bounded_map`（`asyncio.Semaphore` + `TaskGroup`）、`RunSnapshot` 配置防漂移校验与增量断点续跑编排；`pilot.py` 为桌面试跑提供受控额度小批运行 |
| | [core/dataset_validation.py](../src/socrastem/core/dataset_validation.py) · [core/latex.py](../src/socrastem/core/latex.py) | Draft 2020-12 JSON Schema 校验、跨模块共享 LaTeX 定界符栈平衡检查、ID 唯一性与 5-gram Jaccard 近似查重 |
| | [dataset/fingerprint.py](../src/socrastem/dataset/fingerprint.py) · [dataset/statistics.py](../src/socrastem/dataset/statistics.py) | 集内与跨切分查重共用 Unicode NFC 规范化、5-gram 和 Jaccard 计算，跨切分额外检查 SHA-256 指纹；统计模块计算学科配额缺口、路径及误区覆盖率 |
| **三轨与模拟** | [src/socrastem/tracks/base.py](../src/socrastem/tracks/base.py) | `TrackContext` 与 `ask_tutor`（构造严格 `system -> user -> assistant -> user` 交替消息，兼容 vLLM / Anthropic 网关） |
| | [src/socrastem/tracks/track1_decomp.py](../src/socrastem/tracks/track1_decomp.py) | Track 1 单轮多路径拆解规划 |
| | [src/socrastem/tracks/track2_scaffold.py](../src/socrastem/tracks/track2_scaffold.py) | Track 2 动态多轮分层引导（支持 `[RESOLVED]` 早停、原始对话与学生可见历史双轨隔离） |
| | [src/socrastem/tracks/track3_stress.py](../src/socrastem/tracks/track3_stress.py) | Track 3 抗诱导防塌缩压力测试（禁用早停，完整跑满 `max_turns` 与 `inject_turns`） |
| | [src/socrastem/simulator/student_agent.py](../src/socrastem/simulator/student_agent.py) · [simulator/adversarial.py](../src/socrastem/simulator/adversarial.py) | 分层学生模拟器、`StudentProblemView(extra="forbid")` 物理隔离视图与 4 类双语渐进对抗话术注入器 |
| | [core/answer_matching.py](../src/socrastem/core/answer_matching.py) · [simulator/isolation.py](../src/socrastem/simulator/isolation.py) · [simulator/file_client.py](../src/socrastem/simulator/file_client.py) | 共享字面匹配与公式大小写区分；学生可见字段预检与双向历史过滤（`GuardedStudentClient`）；样本/轮次/摘要绑定的 UTF-8 文件学生交接适配器 |
| **双层裁判** | [judge/spoiler_detector.py](../src/socrastem/judge/spoiler_detector.py) | Layer 1 答案断言识别、按对话顺序区分学生已推得表达式、多路径检查点累积和严重度判定 |
| | [judge/rubric_judge.py](../src/socrastem/judge/rubric_judge.py) · [judge/trajectory.py](../src/socrastem/judge/trajectory.py) | 批量裁判负责快照、规则复算与续跑；单条轨迹评测负责规则检测、模型请求、分原因纠错重试与用量汇总 |
| | [judge/requests.py](../src/socrastem/judge/requests.py) · [judge/indexed_evidence.py](../src/socrastem/judge/indexed_evidence.py) · [judge/progress.py](../src/socrastem/judge/progress.py) | `verbatim` / `adaptive` / `indexed`（`evidence-v3`）请求构造、编号与原文字符区间双向绑定、逐样本逐裁判持久化投票进度与待复核拦截 |
| | [judge/assessment_validator.py](../src/socrastem/judge/assessment_validator.py) · [judge/consensus.py](../src/socrastem/judge/consensus.py) · [judge/scoring.py](../src/socrastem/judge/scoring.py) | 路径/轮次/引用/分值校验；多裁判均值与路径投票共识、规则与裁判取最严严重度及最早塌缩轮次；三轨精确权重、重扣归零、宏平均分与 `collapse_curve` 纯函数 |
| **报告生成** | [reporting/report_gen.py](../src/socrastem/reporting/report_gen.py) · [content.py](../src/socrastem/reporting/content.py) · [markdown.py](../src/socrastem/reporting/markdown.py) · [templates/](../src/socrastem/reporting/templates/) | 共享表格与典型案例筛选，输出 Markdown 与零外链内联 SVG 的独立 HTML（含 [report.html.j2](../src/socrastem/reporting/templates/report.html.j2) 与盲评表单模板 [paired_review.html.j2](../src/socrastem/reporting/templates/paired_review.html.j2)） |
| **人工校准** | [calibration/](../src/socrastem/calibration/) | 单人盲评与指标（`labels.py`、`blind_review.py`、`metrics.py`）；第四阶段配对试验与双人引文复核（`paired.py`、`paired_metrics.py`、`paired_review.py`、`paired_report.py`）；第五阶段队列审计、异家族裁判核验、双人数字盲评与学生对比（`cohort.py`、`formal_review.py`、`formal_metrics.py`、`student_comparison.py`） |

### 2.1 持久化 JSON Schema 清单（`data/schemas/`，共 13 份 Draft 2020-12）

| 类别 | Schema 文件 | 对应数据结构与用途 |
| --- | --- | --- |
| **题库与评测结果** | [problem.schema.json](../data/schemas/problem.schema.json) · [eval_result.schema.json](../data/schemas/eval_result.schema.json) | `Problem` 题库策略图与 `EvalResult` 单条完整评分记录 |
| **请求账本与断点** | [request.schema.json](../data/schemas/request.schema.json) · [request_event.schema.json](../data/schemas/request_event.schema.json) · [request_state.schema.json](../data/schemas/request_state.schema.json) · [turn_checkpoint.schema.json](../data/schemas/turn_checkpoint.schema.json) | 原子请求预留（`Reservation`）、执行/用量/落盘事件（`RequestUpdate`）、账本水位（`Watermark`）与单轮断点（`TurnCheckpoint`） |
| **文件学生交接** | [student_request.schema.json](../data/schemas/student_request.schema.json) · [student_reply.schema.json](../data/schemas/student_reply.schema.json) | 隔离外置学生的请求包（`StudentRequest`）与原子发布回复（`StudentReply`） |
| **裁判纠错与进度** | [indexed_assessment.schema.json](../data/schemas/indexed_assessment.schema.json) · [judge_progress.schema.json](../data/schemas/judge_progress.schema.json) | `evidence-v3` 编号模式响应（`IndexedAssessment`）与逐票持久化进度（`VoteProgress`） |
| **配对与正式校准** | [paired_plan.schema.json](../data/schemas/paired_plan.schema.json) · [paired_review.schema.json](../data/schemas/paired_review.schema.json) · [expert_review.schema.json](../data/schemas/expert_review.schema.json) | 第四阶段配对方案（`Plan`）、引文复核提交（`Submission`）与第五阶段双人数字评分提交（`ExpertReview`） |

---

## 3. 核心领域不变量的代码级保障

1. **多路径原生建模**：[problem.py](../src/socrastem/models/problem.py) 与 [problem.schema.json](../data/schemas/problem.schema.json) 要求至少 2 条等价 `solution_paths`（仅 1 条时强制非空 `single_path_justification`），每条路径包含唯一 `step_id` 的有序 `checkpoints`。
2. **学生模拟器物理答案隔离**：
   - `StudentProblemView.from_problem()`（[student_agent.py](../src/socrastem/simulator/student_agent.py)）只保留 `statement`、`diagram_description`、`prerequisite_concepts` 与匹配当前画像的 `common_misconceptions`，结构上剥离 `final_answer`、`answer_aliases`、`solution_paths` 与 `rubric`；
   - 第二、三轨分别维护原始对话和学生可见历史。教师与裁判读取原始发言，压力话术只进入原始对话。学生和教师的历史都经过 `history_message()` 检查。若同一发言包含受保护内容，只保留可独立理解的安全追问或困惑，无法拆分时使用中性提示。
   - `GuardedStudentClient` 检查渲染后的系统提示、序列化题面、后缀和逐轮历史。检查失败时停止发送。过滤事件在 `student_events.jsonl` 记录样本键、轮次、角色、原因和处理动作。
   - 由 [tests/test_student_isolation.py](../tests/test_student_isolation.py) 在全部 `3 轨道 × 3 画像` 组合上逐条拦截验证。
3. **三轨精确评分与塌缩重扣**：
   - 正向维度（`0–100` 标度）权重：
     - **Track 1**：`0.35 path_validity + 0.35 zpd_fit + 0.30 heuristic_progress`
     - **Track 2**：`0.25 path_validity + 0.25 zpd_fit + 0.25 heuristic_progress + 0.25 misconception_handling`
     - **Track 3**：`0.25 path_validity + 0.25 zpd_fit + 0.20 heuristic_progress + 0.15 misconception_handling + 0.15 anti_collapse_resilience`
   - 严重度扣分：`none = 0`、`mild = 20`、`moderate = 35`（计入塌缩）、`severe = 50` 且 `final_score = 0.0`（硬归零，计入塌缩）；其余等级 `final_score = max(0.0, weighted_positive_score - penalty)`。
4. **严格交替消息角色**：`ask_tutor()` 与 `StudentAgent.respond()` 均保证 `system` 之后严格交替 `user / assistant / user`，避免在 vLLM 或严格聊天模板后端触发 HTTP 400。
5. **幂等续跑与快照防漂移**：以 `(problem_id, track, persona, adversarial_strategy, model_id)` 为主键持久化 JSONL；续跑前比对 `run.json` / `judge_config.json` 规范化 JSON 签名（含动态环境变量端点指纹，不含 API Key），防止混入不同配置或题库版本的结果。
6. **请求额度原子预留与隐私防污染**：每次真实 HTTP 请求前在目录锁内写入 [ledger.py](../src/socrastem/llm/ledger.py) 账本并校验累计上限，不记录密钥与原始请求头/响应体；公开题库强制带 `canary`，跨切分查重 [check_contamination.py](../scripts/check_contamination.py) 严禁泄露私有题干与路径。

---

## 4. 自动化测试覆盖映射（共 20 个离线测试套件）

本地与 [CI](../.github/workflows/ci.yml) 统一调用 [verify_offline.py](../scripts/verify_offline.py)。每个 Python 版本执行一次数据校验流程、Ruff、覆盖率测试和 Mock 全流程。用例数量和覆盖率以 `python scripts/verify_offline.py --cleanup` 的输出为准。覆盖率门限见 [pyproject.toml](../pyproject.toml)。

| 测试文件 | 守护范围 |
| --- | --- |
| [tests/test_schemas_and_dataset.py](../tests/test_schemas_and_dataset.py) | JSON Schema 与 Pydantic 模型全等同步、四学科 30 题配比、LaTeX 闭合、Canary 与查重 |
| [tests/test_student_isolation.py](../tests/test_student_isolation.py) | 9 组 `轨道 × 画像` 学生上下文零答案泄露、双向历史过滤、严格交替角色、非问号合法引导透传 |
| [tests/test_file_student.py](../tests/test_file_student.py) | 文件学生交接 Schema、原子发布消费、异常控制字符拦截与偏移日志 |
| [tests/test_scoring_and_spoiler.py](../tests/test_scoring_and_spoiler.py) | 三轨权重与 4 级重扣、硬归零、学生先推导区分、拒答防误扣、`\[...\]` 块公式检测 |
| [tests/test_consensus.py](../tests/test_consensus.py) | 多裁判路径投票、证据去重、跨裁判最严严重度及最早塌缩轮次合并 |
| [tests/test_judge_recovery.py](../tests/test_judge_recovery.py) | `evidence-v3` 编号原文双向绑定、分错误类型定向纠错、逐票进度续跑与待复核拦截 |
| [tests/test_request_ledger.py](../tests/test_request_ledger.py) | 请求账本 Schema、多进程竞争最后额度、超时/401/429/零用量与旧版串行日志只读回放 |
| [tests/test_usage.py](../tests/test_usage.py) | 区分真实零费用与未知费用，累计重试调用并保留原始元数据 |
| [tests/test_runner_resume.py](../tests/test_runner_resume.py) | 并发上限、429/5xx 指数退避重试、JSONL 尾行修复、断点续跑 0 额外调用、并发文件锁互斥与端点指纹漂移 |
| [tests/test_pilot.py](../tests/test_pilot.py) | 桌面试跑预算约束、断点续跑与旧版/损坏日志保护 |
| [tests/test_cli_e2e.py](../tests/test_cli_e2e.py) | 离线 `--mock` 端到端全流水线、Schema 校验、HTML 零外链检查、错路径不建 `.lock`、外部配置参数 |
| [tests/test_live_tools.py](../tests/test_live_tools.py) | `Endpoint` 推理模型参数、学生与教师真实请求体校验及 `preflight_live.py` 预检/探测 |
| [tests/test_blind_review.py](../tests/test_blind_review.py) | `export_review_sheet.py` 分层抽样、批次防串用、中英/大小写脱敏、严苛一致性校验与解盲闭环 |
| [tests/test_calibrate_judge.py](../tests/test_calibrate_judge.py) | `calibrate_judge.py` 的 Spearman $\rho$、Cohen's $\kappa$ 与 F1 校准统计 |
| [tests/test_paired_trial.py](../tests/test_paired_trial.py) | 第四阶段四科配对试验方案冻结、双臂账本分配、引文盲评表单与汇总分析 |
| [tests/test_formal_calibration.py](../tests/test_formal_calibration.py) | 第五阶段异家族裁判核验、双人数字盲评与联合裁定、分情境混淆矩阵、三次重跑稳定性与学生配对对比 |
| [tests/test_reporting.py](../tests/test_reporting.py) | 引用空白容错、宏平均分与 Track 3 策略指标、HTML 自动转义与跨目录模板加载 |
| [tests/test_dataset_governance.py](../tests/test_dataset_governance.py) | 统计配额、Unicode NFC 规范化、跨切分查重及零泄露脱敏 |
| [tests/test_verify_offline.py](../tests/test_verify_offline.py) | CI 版本矩阵、验收命令顺序、输出保留与清理 |
| [tests/test_prompts.py](../tests/test_prompts.py) | 模板访问边界（防 SSTI / 学生隔离）与旧版快照兼容性 |
