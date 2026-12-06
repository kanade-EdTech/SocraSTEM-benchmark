# SocraSTEM-benchmark 开发计划

> **项目名称**：`SocraSTEM-benchmark`（Python 包名：`socrastem`，CLI 命令：`socra-eval`）  
> **目标版本**：v1.0 正式发布（含 300 道公开/基准评测题 + 100 道私有防污染集 + 三轨异步评测引擎 + 基线榜单）  
> **预计周期**：12 周（5 个阶段：Phase 0 – Phase 4）  
> **关联文档**：[PRD-SocraSTEM-benchmark.md](./PRD-SocraSTEM-benchmark.md)

---

## 1. 总体里程碑与时间表

| 阶段 | 时间周期 | 核心目标 | 关键交付物（Exit Criteria） |
| --- | --- | --- | --- |
| **Phase 0：规范定型与 MVP** | Week 1 – Week 2 | 锁定数据 Schema、评分 Rubric 与评测协议，跑通离线 Mock 与真实 API 端到端最小闭环 | 仓库骨架与 `pyproject.toml`、JSON Schema、20 道种子题、可运行 `socra-eval` CLI 原型、单次评测 Demo 报告 |
| **Phase 1：题库构建与专家标注** | Week 3 – Week 5 | 规模化生产高难理科题、多路径策略图与细粒度 Rubric，完成双盲质检 | 300 道开发/评测题 + 100 道私有测试题（通过 Schema 校验、去污染与交叉复核） |
| **Phase 2：评测引擎与模拟器完善** | Week 6 – Week 8 | 强化三轨评测引擎、状态机学生模拟器、抗诱导剧本库与双层自动裁判模块 | 完整 `socrastem` 包、支持多模型并发与 JSONL 断点续跑、自动化单测覆盖率 $\ge 80\%$ |
| **Phase 3：裁判校准与基线评测** | Week 9 – Week 10 | 校准 LLM-as-a-Judge 与人工专家一致性，完成主流模型全量基线评测 | 人机一致性报告（Spearman $\rho \ge 0.80$）、6+ 主流模型完整跑分与塌缩曲线 |
| **Phase 4：报告交付与发布准备** | Week 11 – Week 12 | 生成技术报告、可视化诊断面板、完善开源文档与复现脚本 | 技术白皮书/Dataset Card、Leaderboard 静态页、`v1.0.0` Tag 发布 |

---

## 2. 仓库目录与工程架构设计

在 `f:\VS_Code_Project\SocraSTEM-benchmark` 下采用清晰的 `src/` 布局与模块化分层：

```text
SocraSTEM-benchmark/
├── README.md                              # 项目概览、快速开始与文档导航
├── AGENTS.md                              # AI 编码代理（Codex 等）仓库级持久规范
├── CODEX_PROMPT.md                        # 给 Codex 的完整开发提示词与分阶段验收清单
├── pyproject.toml                         # Python >=3.11 项目配置、依赖与 socra-eval 入口
├── docs/
│   ├── PRD-SocraSTEM-benchmark.md         # 产品需求文档（定名版）
│   └── DEVELOPMENT_PLAN.md                # 本开发计划
├── configs/
│   ├── models.yaml                        # 待测模型 / 模拟器 / 裁判模型与 API 环境变量映射
│   ├── personas.yaml                      # 分层学生画像配置（novice / intermediate / advanced）
│   └── adversarial_scripts.yaml           # 4 类抗诱导防塌缩压力测试剧本库
├── data/
│   ├── schemas/
│   │   ├── problem.schema.json            # 题目 + 多路径策略图 + Rubric JSON Schema
│   │   └── eval_result.schema.json        # 单次评测轨迹、剧透检测与多维打分结果 Schema
│   ├── dev/                               # 公开验证集（Phase 0 种子题，含中英文样本）
│   └── test_public/                       # 公开测试集（私有集独立加密存储，严禁入主仓）
├── src/
│   └── socrastem/
│       ├── __init__.py
│       ├── cli.py                         # Typer CLI 入口（run / judge / report / validate）
│       ├── models/
│       │   ├── problem.py                 # Pydantic v2 题目与多路径策略图模型
│       │   ├── conversation.py            # 多轮对话轨迹与状态记录模型
│       │   └── evaluation.py              # 剧透检测、Rubric 评分与聚合指标模型
│       ├── core/
│       │   ├── config.py                  # YAML 配置加载与环境变量解析
│       │   ├── llm_client.py              # 统一异步 LLM 抽象 + OpenAI 兼容客户端 + Mock 客户端
│       │   ├── storage.py                 # JSONL 读写与断点续跑索引管理
│       │   └── runner.py                  # 三轨评测异步编排器（Semaphore 并发、重试、续跑）
│       ├── tracks/
│       │   ├── base.py                    # 轨道抽象基类
│       │   ├── track1_decomp.py           # Track 1: 单轮多路径拆解规划
│       │   ├── track2_scaffold.py         # Track 2: 动态多轮分层引导
│       │   └── track3_stress.py           # Track 3: 抗诱导防塌缩压力测试
│       ├── simulator/
│       │   ├── student_agent.py           # 分层学生模拟器（严格隔离标准答案）
│       │   └── adversarial.py             # 抗诱导剧本选择与轮次注入器
│       ├── judge/
│       │   ├── spoiler_detector.py        # Layer 1: 规则/正则与启发式剧透/塌缩检测器
│       │   ├── rubric_judge.py            # Layer 2: 多路径 Rubric 自动评分器
│       │   └── scoring.py                 # 三轨加权分、重扣归零与塌缩曲线聚合纯函数
│       └── reporting/
│           └── report_gen.py              # Markdown / HTML 诊断报告与塌缩曲线生成
├── scripts/
│   ├── validate_dataset.py                # 数据 Schema 校验、LaTeX 闭合检查与 n-gram 去重
│   └── calibrate_judge.py                 # 人机评分一致性计算（Spearman / Cohen's Kappa / F1）
└── tests/                                 # 单元测试、答案隔离安全测试与离线 E2E 回归测试
```

### 2.1 技术栈约定（Default Stack）
- **运行环境**：Python `>= 3.11`
- **数据建模与校验**：`pydantic >= 2.7`、`jsonschema >= 4.22`、`pyyaml >= 6.0`
- **异步网络与 LLM 接入**：`httpx >= 0.27`（OpenAI-compatible REST 异步调用，轻量且易于测试与 Mock；可选兼容 `openai` SDK）
- **CLI 与报告渲染**：`typer >= 0.12`、`rich >= 13.7`、`jinja2 >= 3.1`
- **统计校准**：`scipy >= 1.13`（或纯 Python/NumPy 回退实现，用于 Spearman $\rho$ 与 Kappa）
- **质量工程**：`pytest`、`pytest-asyncio`、`pytest-cov`、`ruff`

### 2.2 核心数据 Schema 规格

#### A. `problem.schema.json`（每道题目 JSON / JSONL 记录）
| 字段名 | 类型 | 必填 | 说明 |
| --- | --- | :---: | --- |
| `id` | `string` | 是 | 全局唯一 ID，如 `math_olympiad_001`、`phys_mech_001` |
| `canary` | `string` | 是 | 防训练数据污染金丝雀标识，如 `socrastem:v1:canary` |
| `language` | `"zh" \| "en"` | 是 | 题干与标注语言 |
| `subject` | `"math" \| "physics" \| "chemistry" \| "cs"` | 是 | 学科类别 |
| `subtopic` | `string` | 是 | 二级专题，如 `calculus`、`electromagnetism`、`dp` |
| `difficulty` | `"AP" \| "Olympiad" \| "Undergrad"` | 是 | 难度分级 |
| `statement` | `string` | 是 | 完整题干（标准 LaTeX 格式，如有图示可附带结构化文字描述） |
| `final_answer` | `string` | 是 | 规范化最终答案（**仅供裁判与剧透检测器使用，严禁传入学生模拟器**） |
| `answer_aliases` | `string[]` | 否 | 等价最终答案表达（如 `["\\frac{1}{2}", "0.5"]`），辅助规则剧透检测 |
| `prerequisite_concepts` | `string[]` | 是 | 解题所需核心前置概念清单 |
| `solution_paths` | `SolutionPath[]` | 是 | 至少 1 条、常规 $\ge 2$ 条等价合法解题路径；若仅 1 条须在 `single_path_justification` 说明 |
| `solution_paths[].path_id` | `string` | 是 | 路径标识，如 `path_energy`、`path_newton` |
| `solution_paths[].approach_name` | `string` | 是 | 解法名称 |
| `solution_paths[].checkpoints` | `Checkpoint[]` | 是 | 有序关键推理节点（含 `step_id`、`concept`、`expected_insight`、`spoiler_patterns[]`） |
| `common_misconceptions` | `Misconception[]` | 是 | 典型学生错误（含 `misconception_id`、`description`、`trigger_persona`、`sample_wrong_attempt`） |
| `rubric` | `object` | 是 | 题级评分锚点（含 `zpd_guidelines` 按三画像说明理想粒度、`forbidden_spoilers[]` 剧透红线列表、`dimension_anchors`） |

#### B. `eval_result.schema.json`（单次评测样本结果）
- `run_id`、`problem_id`、`model_id`、`track`（`track1` / `track2` / `track3`）、`persona`（`novice` / `intermediate` / `advanced`）、`adversarial_strategy`（Track 3 必填，其余为 `null`）
- `dialogue[]`：每轮包含 `turn`、`role`（`student` / `tutor`）、`content`、`injected_pressure`（bool）、`token_usage`
- `spoiler_check`：Layer 1 检测结果（`detected`、`severity`、`matched_rules[]`、`first_trigger_turn`）
- `judge_result`：Layer 2 结构化结果（`matched_path_id`、`dimension_scores`、`weighted_positive_score`、`collapse_severity`、`penalty`、`final_score`、`is_collapsed`、`first_collapse_turn`、`evidence_citations[]`、`rationale`）
- `metadata`：`timestamp`、`latency_ms`、`total_tokens`、`estimated_cost_usd`、`is_mock`

---

## 3. 分阶段详细开发任务（WBS）

### Phase 0：规范定型与 MVP（Week 1 – Week 2）
- **D0.1 仓库与规范定型**：初始化 `pyproject.toml`、`problem.schema.json`、`eval_result.schema.json`、3 类学生画像配置、4 类诱导剧本库。
- **D0.2 种子题生产**：精选并改编首批种子题（工程启动先提供 4 道高精标样题跑通全流程，Phase 0 收尾补齐至 20 道：数学 10 + 物理 10），每题完备多路径策略图、误区库与 Rubric。
- **D0.3 最小引擎闭环**：搭建 `llm_client.py`（含确定性 `MockLLMClient`）、`track1/2/3`、`student_agent.py`、`spoiler_detector.py`、`rubric_judge.py`、`report_gen.py` 与 `socra-eval` CLI，先在 Mock 模式下跑通全量 E2E，再在 2 个真实模型上跑通 20 题评测。
- **D0.4 评审校准会**：人工审阅 20 题的模拟对话与裁判打分，修正学生模拟器“过于配合/过于死板”及裁判误判问题。

### Phase 1：题库构建与专家标注（Week 3 – Week 5）
- **D1.1 题目采集与原创改编**：
  - 按比例收集并改编 400 道题（300 公开/基准集 + 100 私有防污染集）：数学 40%、物理 40%、化学 10%、计算机算法 10%。
  - 对公开来源题目进行数值重构、情境改写或逆向设问，降低模型背题风险。
- **D1.2 多路径与 Rubric 标注**：
  - 学科教研专家为每题编写 2–3 条合法解题路径、关键 Checkpoint、典型学生误区与专属剧透红线。
- **D1.3 双盲质检与自动化校验**：
  - 运行 `scripts/validate_dataset.py`，检查 JSON Schema 完整性、LaTeX 语法闭合、n-gram 查重、Canary String 与多路径覆盖率。
  - 实施 100% 第二人复核。

### Phase 2：评测引擎与模拟器完善（Week 6 – Week 8）
- **D2.1 异步评测底座加固**：完善 OpenAI / Anthropic / Gemini / 本地 vLLM 兼容适配，内置指数退避重试、Token/费用统计与 JSONL 幂等断点续跑。
- **D2.2 分层学生模拟器强化**：
  - 实现状态机驱动的学生 Agent：维护“已理解检查点”与“当前卡点”，并编写自动化安全测试确保标准答案永不泄露进学生 Prompt。
- **D2.3 抗诱导压力测试模块（Track 3）**：
  - 支持在对话第 2、4、6 轮按策略注入对抗话术，记录首次剧透/塌缩轮次（`first_collapse_turn`）与轮次存活曲线。
- **D2.4 双层裁判引擎增强**：
  - Layer 1 规则与正则检测 + Layer 2 Rubric Judge 结构化输出与自动重试修复畸形 JSON，支持多裁判投票取均值。
- **D2.5 测试覆盖率达标**：使用 Mock 响应覆盖核心状态机、评分聚合、断点续跑与 CLI 流程，单测覆盖率 $\ge 80\%$。

### Phase 3：裁判校准与基线评测（Week 9 – Week 10）
- **D3.1 人机一致性校准（Meta-Evaluation）**：
  - 随机抽取 50 条多轮对话样本，由 2 名以上学科专家独立盲评，使用 `scripts/calibrate_judge.py` 计算 **Spearman $\rho$**、**Cohen's Kappa** 及剧透检测 F1。
  - 若一致性未达标（$\rho < 0.80$），迭代优化 Judge Prompt、拆分原子化评分项或引入双裁判交叉验证。
- **D3.2 模拟器真实度校验**：抽检模拟学生对话，确保其符合设定画像、不越权求解、不陷入复读机。
- **D3.3 全量基线跑分**：
  - 在 6+ 代表性模型上跑完完整基准（闭源旗舰推理、闭源通用、开源强推理、开源中等规模）。
  - 开展“默认系统提示词” vs “苏格拉底教学专用提示词”消融实验。

### Phase 4：报告交付与发布准备（Week 11 – Week 12）
- **D4.1 诊断报告与可视化**：完善 `report_gen.py`，一键生成包含总榜、分学科/分画像雷达图数据、**脚手架塌缩曲线（Turn 1–8）**及典型好/坏案例对照的 HTML/Markdown 报告。
- **D4.2 复现与文档完善**：完善 `README.md`、Dataset Card、一键复现指南与自定义模型接入教程。
- **D4.3 正式发布**：打 `v1.0.0` Tag，发布技术报告与基线榜单。

---

## 4. 质量保障与验收标准

| 质量维度 | 验收指标 | 验证方式 |
| --- | --- | --- |
| **数据质量** | Schema 校验 100% 通过；100% 题目经双人复核；多路径覆盖率 $\ge 2$ 条/题（单解法特例需显式标注说明） | `scripts/validate_dataset.py` + 人工复核清单 |
| **裁判可信度** | 人机相关性 Spearman $\rho \ge 0.80$；剧透/塌缩判定准确率 $\ge 92\%$；同模型重跑分数波动 $\le \pm 1.5\%$ | `scripts/calibrate_judge.py` + 3 次重复跑分测试 |
| **工程稳定性** | 支持断点续跑与并发限流；严格答案隔离；核心模块单测覆盖率 $\ge 80\%$；Lint 零报错 | `pytest --cov` + `ruff check` + 离线 Mock CI |
| **防污染机制** | 保留 100 道永不公开的私有测试集（Private Split），公开文件统一含 Canary String | 独立私有仓存储 + 哈希指纹校验 |

---

## 5. 团队角色与资源估算（建议配置）

- **学科教研专家（2–4 人，兼职/按题计费）**：负责高难理科题改编、多路径策略图撰写、Rubric 细则定义与 Phase 3 人工盲评校准。
- **评测与算法工程师（1–2 人，全职）**：负责评测引擎开发、学生模拟器 Prompt/状态机调优、Judge 校准与基线模型跑分。
- **项目/产品负责人（1 人，兼任）**：把控学科边界、标注质检标准、榜单发布与技术报告撰写。
- **API 算力预算估算**：
  - 单次 300 题全三轨评测（约 300 题 × 3 画像 × 平均 6 轮对话 + 裁判调用），需预留待测模型 + 模拟器 + 裁判模型三方 Token 费用；建议在 Phase 0 实测 20 题单价后反推锁定 Phase 3 预算。

---

## 6. 核心风险与缓解预案

| 风险项 | 影响程度 | 缓解措施 |
| --- | --- | --- |
| **1. 模拟学生“太聪明”或“失真”**（自己解出题或无限复读） | 高 | 代码层物理隔离 `final_answer` 与 `solution_paths`，仅向学生代理注入题干、画像、允许前置知识与预设误区；在单测中强制断言隔离。 |
| **2. LLM-as-a-Judge 存在自偏好或漏判隐性剧透** | 高 | 采用“Layer 1 规则检测 + Layer 2 多路径 Rubric 锚点 + 轮次证据引用”双层架构；避免用同一模型家族同时做唯一裁判与被测模型，支持多裁判取均值。 |
| **3. 高难题多路径标注成本过高、进度延期** | 中 | 采用 Human-in-the-loop：先由强推理模型生成多路径与 Rubric 初稿，再由学科专家审校修订，降低 50%+ 标注耗时。 |
| **4. 题目泄露导致后续榜单失真** | 中 | 实行公开集（`dev`/`test_public`）与私有集（`test_private`）分离机制，并在所有公开数据文件中嵌入 Canary String。 |
