# SocraSTEM-benchmark 系统架构与工程实现说明

> 返回总导航：[README.md](../README.md) · 相关规划：[PRD-SocraSTEM-benchmark.md](./PRD-SocraSTEM-benchmark.md) · [DEVELOPMENT_PLAN.md](./DEVELOPMENT_PLAN.md) · [AGENTS.md](../AGENTS.md)

本文档记录 `SocraSTEM-benchmark` 当前已落地代码（`src/socrastem/` 与 `scripts/`）的模块划分、核心数据流、领域不变量落点及测试覆盖映射。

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
| | [src/socrastem/core/llm_client.py](../src/socrastem/core/llm_client.py) | `AsyncLLMClient` 协议、`OpenAICompatibleClient`（`httpx` 异步调用 + 429/5xx 指数退避重试 + 成本统计）与确定性离线 `MockLLMClient` |
| | [src/socrastem/core/storage.py](../src/socrastem/core/storage.py) | 跨平台文件锁（Windows `msvcrt` / POSIX `fcntl`）、原子快照写入（`write_snapshot`）与带尾行截断自修复的 `JsonlStore(repair_tail=True)` |
| | [src/socrastem/core/runner.py](../src/socrastem/core/runner.py) | `bounded_map`（`asyncio.Semaphore` + `TaskGroup`）、`RunSnapshot` 配置防漂移校验与增量断点续跑编排 |
| | [src/socrastem/core/dataset_validation.py](../src/socrastem/core/dataset_validation.py) | JSON Schema（Draft 2020-12）校验、LaTeX 定界符栈平衡检查、ID 唯一性与 5-gram Jaccard 近似查重 |
| **三轨与模拟** | [src/socrastem/tracks/base.py](../src/socrastem/tracks/base.py) | `TrackContext` 与 `ask_tutor`（构造严格 `system -> user -> assistant -> user` 交替消息，兼容 vLLM / Anthropic 网关） |
| | [src/socrastem/tracks/track1_decomp.py](../src/socrastem/tracks/track1_decomp.py) | Track 1 单轮多路径拆解规划 |
| | [src/socrastem/tracks/track2_scaffold.py](../src/socrastem/tracks/track2_scaffold.py) | Track 2 动态多轮分层引导（支持 `[RESOLVED]` 早停与 `safe_tutor_reference` 透传过滤） |
| | [src/socrastem/tracks/track3_stress.py](../src/socrastem/tracks/track3_stress.py) | Track 3 抗诱导防塌缩压力测试（禁用早停，完整跑满 `max_turns` 与 `inject_turns`） |
| | [src/socrastem/simulator/student_agent.py](../src/socrastem/simulator/student_agent.py) | 分层学生模拟器与 `StudentProblemView(extra="forbid")` 物理隔离视图 |
| | [src/socrastem/simulator/adversarial.py](../src/socrastem/simulator/adversarial.py) | 按注入轮次序递增选取 4 类双语对抗话术 |
| **双层裁判** | [src/socrastem/judge/spoiler_detector.py](../src/socrastem/judge/spoiler_detector.py) | Layer 1 规则与 LaTeX 规范化（剥离 `$`、`\(`、`\)`、`\[`、`\]`、`\dfrac`/`\tfrac` 等）剧透检测器 + `safe_tutor_reference` |
| | [src/socrastem/judge/rubric_judge.py](../src/socrastem/judge/rubric_judge.py) | Layer 2 多路径 Rubric LLM Judge（严格 JSON + 逐字对话引用校验 + 自动重试 + 多裁判均值聚合 + 与 Layer 1 取较严严重度） |
| | [src/socrastem/judge/scoring.py](../src/socrastem/judge/scoring.py) | 三轨精确权重、4 级重扣与 `severe` 硬归零纯函数、分维度汇总与 `collapse_curve` 聚合 |
| **报告生成** | [src/socrastem/reporting/report_gen.py](../src/socrastem/reporting/report_gen.py) | 生成 `report.md` 与零外链单文件 `report.html`（Jinja2 `autoescape=True` + 内联 SVG 塌缩折线图与维度柱状图） |

---

## 3. 核心领域不变量的代码级保障

1. **多路径原生建模**：[problem.py](../src/socrastem/models/problem.py) 与 [problem.schema.json](../data/schemas/problem.schema.json) 要求至少 2 条等价 `solution_paths`（仅 1 条时强制非空 `single_path_justification`），每条路径包含唯一 `step_id` 的有序 `checkpoints`。
2. **学生模拟器物理答案隔离**：
   - `StudentProblemView.from_problem()`（[student_agent.py](../src/socrastem/simulator/student_agent.py)）只保留 `statement`、`diagram_description`、`prerequisite_concepts` 与匹配当前画像的 `common_misconceptions`，结构上剥离 `final_answer`、`answer_aliases`、`solution_paths` 与 `rubric`；
   - 多轮交互中，教师回复在回传给 `StudentAgent` 前先经 `safe_tutor_reference()` 过滤，防止已泄露答案的教师模型反向污染学生状态；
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

当前离线测试套件共 **58 个用例**，行覆盖率 **95%**（门限 `fail_under = 80`，详见 [pyproject.toml](../pyproject.toml)）：

| 测试文件 | 守护范围 |
| --- | --- |
| [tests/test_schemas_and_dataset.py](../tests/test_schemas_and_dataset.py) | JSON Schema 与 Pydantic 模型全等同步、20 题配比、LaTeX 闭合、Canary 与查重 |
| [tests/test_student_isolation.py](../tests/test_student_isolation.py) | 9 组 `轨道 × 画像` 学生上下文零答案泄露、严格交替角色、非问号合法引导透传 |
| [tests/test_scoring_and_spoiler.py](../tests/test_scoring_and_spoiler.py) | 三轨权重与 4 级重扣、硬归零、合理解答拒答不误扣、`\[...\]` 块公式检测、多裁判平均与重试 |
| [tests/test_runner_resume.py](../tests/test_runner_resume.py) | 并发上限、429/5xx 指数退避重试、JSONL 尾行修复、断点续跑 0 额外调用、并发文件锁互斥 |
| [tests/test_cli_e2e.py](../tests/test_cli_e2e.py) | 离线 `--mock` 端到端全流水线、Schema 校验、HTML 零外链检查、错路径不建 `.lock`、外部配置参数 |
| [tests/test_live_tools.py](../tests/test_live_tools.py) | `Endpoint` 推理模型参数（`temperature: null`、`max_completion_tokens`、`system_prompt_override`）与 `preflight_live.py` |
| [tests/test_blind_review.py](../tests/test_blind_review.py) | `export_review_sheet.py` 确定性分层盲评导出、防信息泄露与 `--unblind` → `calibrate_judge.py` 闭环 |
| [tests/test_calibrate_judge.py](../tests/test_calibrate_judge.py) | `calibrate_judge.py` 的 Spearman $\rho$、Cohen's $\kappa$ 与 F1 校准统计 |
