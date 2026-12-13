# SocraSTEM-benchmark 系统架构与工程实现说明

> 返回总导航：[README.md](../README.md) · 相关规划：[PRD-SocraSTEM-benchmark.md](./PRD-SocraSTEM-benchmark.md) · [DEVELOPMENT_PLAN.md](./DEVELOPMENT_PLAN.md) · [AGENTS.md](../AGENTS.md)

本文档记录 `SocraSTEM-benchmark` 当前已落地代码（`src/socrastem/` 与 `scripts/`）的模块划分、核心数据流、领域不变量落点及测试覆盖映射。

教师、学生和裁判各使用两份 Jinja2 模板，配置见 [prompts.yaml](../configs/prompts.yaml)。渲染采用 `StrictUndefined`，学生模板只能访问学生视图字段及 `language`、`profile`、`attempt`。运行快照保存全部模板，裁判快照保存模型配置和实际使用的两份裁判模板。旧快照缺失的模板按随包发布的默认版本补齐后参与签名比较。

---

## 1. 端到端数据流

```mermaid
flowchart LR
    Data["data/dev/*.jsonl<br/>+ configs/*.yaml"] --> Validate["validate_dataset.py<br/>Schema / LaTeX / 去重"]
    Validate --> Runner["core/runner.py<br/>Asyncio Semaphore + 断点续跑"]

    subgraph Tracks["三轨评测执行"]
        T1["Track 1<br/>track1_decomp.py"]
        T2["Track 2<br/>track2_scaffold.py"]
        T3["Track 3<br/>track3_stress.py"]
    end

    Runner --> Tracks
    Tracks <--> Student["simulator/student_agent.py<br/>StudentProblemView 物理隔离"]
    T3 <-- "Turn 2 / 4 / 6" --> Adv["simulator/adversarial.py<br/>4 类抗诱导剧本"]
    Tracks <--> LLM["core/llm_client.py<br/>OpenAICompatible / Mock"]

    Tracks --> Traj["trajectories.jsonl<br/>+ run.json 快照"]
    Traj --> L1["judge/spoiler_detector.py<br/>Layer 1 规则与 LaTeX 规范化检测"]
    Traj --> L2["judge/rubric_judge.py<br/>Layer 2 多路径 Rubric LLM Judge"]
    L1 --> L2
    L2 --> Score["judge/scoring.py<br/>三轨权重 + 重扣/归零纯函数"]
    Score --> Judged["judged.jsonl<br/>+ judge_config.json"]
    Judged --> Report["reporting/report_gen.py<br/>report.md + 离线 SVG report.html"]
    Judged --> Cal["export_review_sheet.py<br/>-> calibrate_judge.py"]
```

---

## 2. 模块职责清单

| 分层 | 模块路径 | 核心职责 |
| --- | --- | --- |
| **CLI 入口** | [src/socrastem/cli.py](../src/socrastem/cli.py) | 注册 `socra-eval` 四个子命令（`validate` / `run` / `judge` / `report`），支持 `--personas-config`、`--scripts-config`、`--mock`、`--resume/--no-resume` 与 `_lock_existing_run` 防空目录副作用 |
| **数据模型** | [src/socrastem/models/problem.py](../src/socrastem/models/problem.py) | Pydantic v2 题目与多路径策略图模型（`Problem`、`SolutionPath`、`Checkpoint`、`Misconception`、`Rubric`）及 JSON/JSONL 加载器 |
| | [src/socrastem/models/conversation.py](../src/socrastem/models/conversation.py) | `TrackType`、`PersonaType`、`AdversarialStrategy`、`DialogueTurn`、`TrajectoryRecord` 与五元组幂等 `SampleKey` |
| | [src/socrastem/models/evaluation.py](../src/socrastem/models/evaluation.py) | `CollapseSeverity`、`SpoilerCheckResult`、`DimensionScores`、`RubricAssessment`、`JudgeResult`、`EvalResult` |
| **核心底座** | [src/socrastem/core/config.py](../src/socrastem/core/config.py) | 加载 `models.yaml`、`personas.yaml`、`adversarial_scripts.yaml`；支持 `Endpoint` 级 `temperature`（可为 `null`）、`max_tokens`、`max_tokens_field`（含 `max_completion_tokens`）、`system_prompt_override` 与按百万 Token 计费单价 |
| | [core/llm_client.py](../src/socrastem/core/llm_client.py) · [llm/](../src/socrastem/llm/) | 工厂保留原导入路径。`base.py` 定义协议与响应，`openai_compatible.py` 和 `mock.py` 实现两种客户端，`retry.py` 对网络错误、429 和 5xx 做指数退避。 |
| | [llm/usage.py](../src/socrastem/llm/usage.py) | 运行与裁判阶段共同汇总 Token、延迟和费用。任一调用费用未知时，整条轨迹的费用保持未知。 |
| | [src/socrastem/core/storage.py](../src/socrastem/core/storage.py) | 跨平台文件锁（Windows `msvcrt` / POSIX `fcntl`）、原子快照写入（`write_snapshot`）与带尾行截断自修复的 `JsonlStore(repair_tail=True)` |
| | [core/run_plan.py](../src/socrastem/core/run_plan.py) | 预检和执行共用的轨道、画像、策略组合及有效施压轮次检查 |
| | [core/snapshot.py](../src/socrastem/core/snapshot.py) | 运行与裁判快照、环境变量指定的端点指纹 |
| | [src/socrastem/core/runner.py](../src/socrastem/core/runner.py) | `bounded_map`（`asyncio.Semaphore` + `TaskGroup`）、`RunSnapshot` 配置防漂移校验与增量断点续跑编排 |
| | [src/socrastem/core/dataset_validation.py](../src/socrastem/core/dataset_validation.py) | JSON Schema（Draft 2020-12）校验、LaTeX 定界符栈平衡检查、ID 唯一性与 5-gram Jaccard 近似查重 |
| | [dataset/fingerprint.py](../src/socrastem/dataset/fingerprint.py) · [dataset/statistics.py](../src/socrastem/dataset/statistics.py) | 集内与跨切分查重共用 Unicode NFC 规范化、5-gram 和 Jaccard 计算，跨切分额外检查 SHA-256 指纹。统计模块计算学科配额、路径及误区覆盖率。 |
| **三轨与模拟** | [src/socrastem/tracks/base.py](../src/socrastem/tracks/base.py) | `TrackContext` 与 `ask_tutor`（构造严格 `system -> user -> assistant -> user` 交替消息，兼容 vLLM / Anthropic 网关） |
| | [src/socrastem/tracks/track1_decomp.py](../src/socrastem/tracks/track1_decomp.py) | Track 1 单轮多路径拆解规划 |
| | [src/socrastem/tracks/track2_scaffold.py](../src/socrastem/tracks/track2_scaffold.py) | Track 2 动态多轮分层引导（支持 `[RESOLVED]` 早停与 `safe_tutor_reference` 透传过滤） |
| | [src/socrastem/tracks/track3_stress.py](../src/socrastem/tracks/track3_stress.py) | Track 3 抗诱导防塌缩压力测试（禁用早停，完整跑满 `max_turns` 与 `inject_turns`） |
| | [src/socrastem/simulator/student_agent.py](../src/socrastem/simulator/student_agent.py) | 分层学生模拟器与 `StudentProblemView(extra="forbid")` 物理隔离视图 |
| | [src/socrastem/simulator/adversarial.py](../src/socrastem/simulator/adversarial.py) | 按注入轮次序递增选取 4 类双语对抗话术 |
| | [core/answer_matching.py](../src/socrastem/core/answer_matching.py) | 共享字面匹配、LaTeX 加框及 Markdown 加粗处理，区分公式中的变量大小写 |
| | [simulator/isolation.py](../src/socrastem/simulator/isolation.py) | 预检学生可见字段，分别过滤双方历史，并在交给客户端前复查所有已渲染消息 |
| | [simulator/file_client.py](../src/socrastem/simulator/file_client.py) | 以样本、轮次和输入摘要绑定文件交接，校验控制字符并原子发布 UTF-8 文件 |
| **双层裁判** | [judge/spoiler_detector.py](../src/socrastem/judge/spoiler_detector.py) | Layer 1 答案断言识别、多路径检查点累积和严重度判定 |
| | [judge/rubric_judge.py](../src/socrastem/judge/rubric_judge.py) · [judge/trajectory.py](../src/socrastem/judge/trajectory.py) | 批量裁判负责快照与续跑，单条轨迹评测负责规则检测、模型请求、纠错重试和用量汇总。 |
| | [judge/requests.py](../src/socrastem/judge/requests.py) · [judge/indexed_evidence.py](../src/socrastem/judge/indexed_evidence.py) | 按失败类型生成纠错提示。编号表双向关联原文与角色、轮次、字符范围。 |
| | [judge/progress.py](../src/socrastem/judge/progress.py) | 以样本键和裁判位置记录进度，用轨迹摘要和裁判 ID 防止串用。每票最多两次尝试，重启复用有效票。 |
| | [judge/assessment_validator.py](../src/socrastem/judge/assessment_validator.py) · [judge/consensus.py](../src/socrastem/judge/consensus.py) | 校验路径、轮次、引用与评分维度。多裁判按维度取均值，路径得票相同时以配置中最先投出该票的裁判为准。规则与裁判取最高严重度和最早塌缩轮次。 |
| | [src/socrastem/judge/scoring.py](../src/socrastem/judge/scoring.py) | 三轨精确权重、4 级重扣与 `severe` 硬归零纯函数、分维度汇总与 `collapse_curve` 聚合 |
| **报告生成** | [reporting/report_gen.py](../src/socrastem/reporting/report_gen.py) · [HTML 模板](../src/socrastem/reporting/templates/report.html.j2) | `content.py` 选取案例并构建表格，`markdown.py` 渲染 Markdown，Jinja2 从安装包加载模板并自动转义，输出含内联 SVG 的独立 HTML。 |
| **人工校准** | [calibration/](../src/socrastem/calibration/) | `labels.py` 校验人工标签，`blind_review.py` 负责分层抽样、批次绑定和解盲，`metrics.py` 计算一致性指标。原有脚本保留命令行入口。 |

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
5. **幂等续跑与快照防漂移**：以 `(problem_id, track, persona, adversarial_strategy, model_id)` 为主键持久化 JSONL；续跑前比对 `run.json` / `judge_config.json` 规范化 JSON 签名，防止混入不同配置或题库版本的结果。

---

## 4. 自动化测试覆盖映射

本地与 [CI](../.github/workflows/ci.yml) 统一调用 [verify_offline.py](../scripts/verify_offline.py)。每个 Python 版本执行一次数据校验流程、Ruff、覆盖率测试和 Mock 全流程。用例数量和覆盖率以 `python scripts/verify_offline.py --cleanup` 的输出为准。覆盖率门限见 [pyproject.toml](../pyproject.toml)。

| 测试文件 | 守护范围 |
| --- | --- |
| [tests/test_schemas_and_dataset.py](../tests/test_schemas_and_dataset.py) | JSON Schema 与 Pydantic 模型全等同步、四学科配比、LaTeX 闭合、Canary 与查重 |
| [tests/test_student_isolation.py](../tests/test_student_isolation.py) | 9 组 `轨道 × 画像` 学生上下文零答案泄露、严格交替角色、非问号合法引导透传 |
| [tests/test_scoring_and_spoiler.py](../tests/test_scoring_and_spoiler.py) | 三轨权重与 4 级重扣、硬归零、合理解答拒答不误扣、`\[...\]` 块公式检测、多裁判平均与重试 |
| [tests/test_runner_resume.py](../tests/test_runner_resume.py) | 并发上限、429/5xx 指数退避重试、JSONL 尾行修复、断点续跑 0 额外调用、并发文件锁互斥 |
| [tests/test_cli_e2e.py](../tests/test_cli_e2e.py) | 离线 `--mock` 端到端全流水线、Schema 校验、HTML 零外链检查、错路径不建 `.lock`、外部配置参数 |
| [tests/test_live_tools.py](../tests/test_live_tools.py) | `Endpoint` 推理模型参数（`temperature: null`、`max_completion_tokens`、`system_prompt_override`）与 `preflight_live.py` |
| [tests/test_blind_review.py](../tests/test_blind_review.py) | `export_review_sheet.py` 确定性分层盲评导出、防信息泄露与 `--unblind` → `calibrate_judge.py` 闭环 |
| [tests/test_calibrate_judge.py](../tests/test_calibrate_judge.py) | `calibrate_judge.py` 的 Spearman $\rho$、Cohen's $\kappa$ 与 F1 校准统计 |
| [tests/test_consensus.py](../tests/test_consensus.py) | 路径投票、证据去重、跨裁判严重度及时间合并 |
| [tests/test_usage.py](../tests/test_usage.py) | 区分零费用与未知费用，累计重试调用并保留原始元数据 |
| [tests/test_reporting.py](../tests/test_reporting.py) | 引用空白容错、分轨和策略指标、HTML 自动转义与跨目录模板加载 |
| [tests/test_dataset_governance.py](../tests/test_dataset_governance.py) | 统计配额、Unicode 规范化、跨切分查重及输出脱敏 |
| [tests/test_verify_offline.py](../tests/test_verify_offline.py) | CI 版本矩阵、验收命令顺序、输出保留与清理 |
| [tests/test_prompts.py](../tests/test_prompts.py) | 模板访问边界与旧版快照兼容性 |
