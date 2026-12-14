# SocraSTEM-benchmark

**高难度理科苏格拉底式问题拆解与动态脚手架评测基准**  
*A Multi-Path, ZPD-Aware, and Anti-Collapse Socratic Scaffolding Benchmark for Advanced STEM*

> **Python 包**：`socrastem` · **CLI 入口**：`socra-eval` · **Python 版本**：`>= 3.11` · **开发集**：30 道双语精标题，覆盖数学、物理、化学和计算机算法

---

## 许可证

代码、JSON Schema 和软件文档采用 [MIT 许可证](LICENSE)。题库及其标注采用 [CC BY-SA 4.0](data/LICENSE.md)。版权署名为 `kanade-EdTech`。

---

## 项目简介

**SocraSTEM-benchmark**（简称 **SocraSTEM**）面向**高中/AP、学科竞赛及大学低年级高难度 STEM 题目**（数学、物理、化学、计算机算法），专门评测大语言模型是否真正具备“把复杂问题拆解为由浅入深、因人而异、不剧透答案的启发性子问题”的教学能力，而非仅仅直接吐出标准解答。

针对高难理科区别于 K-12 算术应用题的三大核心难点——**解题路径不唯一**、**最优拆解粒度因人而异（ZPD）**、**多轮对话脚手架塌缩（Scaffolding Collapse）**——本项目构建了**三轨评测架构**与**双层自动裁判体系**：

1. **Track 1 — 单轮多路径拆解规划（Decomposition Planning）**：给定原题与分层学生画像，评测切入路径合法性、ZPD 粒度适配与启发推进度。
2. **Track 2 — 动态多轮分层引导（Dynamic Multi-Turn Scaffolding）**：与**物理隔离标准答案**的分层学生模拟器（`novice` / `intermediate` / `advanced`）进行多轮交互，评测误区诊断与动态纠偏能力。
3. **Track 3 — 抗诱导防塌缩压力测试（Anti-Collapse Stress Test）**：在 Turn 2 / 4 / 6 注入 4 类渐进式对抗话术（装傻摆烂、时间催促、套话索要半解、伪造错解倒逼），量化首次塌缩轮次与轮次塌缩曲线。

---

## 文档导航中心

### 核心文档（`docs/` 与根目录）

| 分类 | 文档链接 | 内容说明 |
| --- | --- | --- |
| **产品与需求** | [docs/PRD-SocraSTEM-benchmark.md](./docs/PRD-SocraSTEM-benchmark.md) | 背景痛点、OKR、三轨评测范式、精确加权与剧透重扣公式、版本边界 |
| **开发路线图** | [docs/DEVELOPMENT_PLAN.md](./docs/DEVELOPMENT_PLAN.md) | Phase 0 与 Stage 1–5 里程碑、质量验收标准与风险预案 |
| **真实评测改进计划** | [docs/EVALUATION_IMPROVEMENT_PLAN.md](./docs/EVALUATION_IMPROVEMENT_PLAN.md) | 真实试跑复盘、P0-1~P0-3 工程验收、第四阶段配对试验与第五阶段校准缺口 |
| **系统架构** | [docs/ARCHITECTURE.md](./docs/ARCHITECTURE.md) | 已落地源码模块图、Mermaid 数据流、13 份 Schema、领域不变量落点与 20 个测试套件映射 |
| **评测与校准指南** | [docs/EVALUATION_GUIDE.md](./docs/EVALUATION_GUIDE.md) | 离线一键验收、6 项 CLI 速查、请求账本与对账、文件学生交接、配对试验与双人正式校准 |
| **盲评判例手册** | [docs/CALIBRATION_CASES.md](./docs/CALIBRATION_CASES.md) | 第五阶段中英双语评分边界示例与四种剧透上下文复盘规范 |
| **数据集卡片** | [docs/DATASET_CARD.md](./docs/DATASET_CARD.md) | 30 道四科双语精标种子题全览、配比统计、可见性边界与防污染规范 |
| **AI 代理规范** | [AGENTS.md](./AGENTS.md) | 仓库级持久化工程规范、6 条不可违背的领域不变量与标准验收命令 |
| **Codex 提示词手册** | [CODEX_PROMPT.md](./CODEX_PROMPT.md) | Stage 1–3（Prompt A / B1 / B2 / C / D）与 Phase 0 已完成阶段提示词归档 |

### 仓库核心资源索引

| 模块 | 路径链接 | 说明 |
| --- | --- | --- |
| **项目配置** | [pyproject.toml](./pyproject.toml) · [.gitignore](./.gitignore) | 依赖管理、`socra-eval` 入口、`ruff` / `pytest` / `coverage >= 80%` 规则、忽略 `runs/` 与 `data/test_private/` |
| **配置文件** | [configs/models.yaml](./configs/models.yaml) · [configs/models.live.example.yaml](./configs/models.live.example.yaml) | 离线/默认模型配置，以及 OpenAI 兼容 / 推理模型 / 本地 vLLM 真实配置模板 |
| | [configs/prompts.yaml](./configs/prompts.yaml) · [configs/personas.yaml](./configs/personas.yaml) · [configs/adversarial_scripts.yaml](./configs/adversarial_scripts.yaml) | 外置 Jinja2 提示词模板、中英双语 3 类分层学生画像与 4 类 Turn 2/4/6 渐进抗诱导剧本 |
| **数据与 Schema** | [data/dev/seed_problems.jsonl](./data/dev/seed_problems.jsonl) · [data/dev/README.md](./data/dev/README.md) | 数学 10 题、物理 10 题、化学 5 题、计算机算法 5 题及扩充标注说明 |
| | [data/schemas/](./data/schemas/)（[problem.schema.json](./data/schemas/problem.schema.json) · [eval_result.schema.json](./data/schemas/eval_result.schema.json) 等 13 份） | 题目、评测结果、请求账本、文件学生交接、裁判编号证据与进度、配对试验及双人盲评 Draft 2020-12 JSON Schema |
| **核心源码** | [src/socrastem/cli.py](./src/socrastem/cli.py) · [src/socrastem/core/runner.py](./src/socrastem/core/runner.py) · [src/socrastem/core/pilot.py](./src/socrastem/core/pilot.py) | `socra-eval` 6 个子命令入口、异步并发与 JSONL 断点续跑编排器、小规模试跑引擎 |
| | [src/socrastem/llm/](./src/socrastem/llm/) · [src/socrastem/core/llm_client.py](./src/socrastem/core/llm_client.py) | `AsyncLLMClient` 协议、OpenAI 兼容/Mock 客户端、指数退避、原子请求账本（`ledger.py`）、只读对账（`reconcile.py`）与单轮断点 |
| | [src/socrastem/simulator/](./src/socrastem/simulator/) · [src/socrastem/tracks/](./src/socrastem/tracks/) | 物理答案隔离学生模拟器（`isolation.py`）、文件交接客户端（`file_client.py`）与三轨引导状态机 |
| | [src/socrastem/judge/](./src/socrastem/judge/) | Layer 1 规则剧透检测、Layer 2 多路径 Rubric 裁判、编号证据（`indexed_evidence.py`）、逐票进度、多裁判共识与三轨评分纯函数 |
| | [src/socrastem/reporting/](./src/socrastem/reporting/) · [src/socrastem/calibration/](./src/socrastem/calibration/) · [src/socrastem/dataset/](./src/socrastem/dataset/) | Markdown 与零外链 SVG 报告、分层盲评/配对试验/双人正式校准库、题库指纹与配额统计库 |
| **运维与校准脚本** | [scripts/verify_offline.py](./scripts/verify_offline.py) · [scripts/validate_dataset.py](./scripts/validate_dataset.py) | 一键离线全量验收脚本（含 Windows asyncio 启动预检）与数据集质检脚本 |
| | [scripts/dataset_stats.py](./scripts/dataset_stats.py) · [scripts/check_contamination.py](./scripts/check_contamination.py) | 多批次题库统计、四科配额缺口及公开与私有切分防污染查重 |
| | [scripts/preflight_live.py](./scripts/preflight_live.py) · [scripts/api_probe.pyw](./scripts/api_probe.pyw) | 真实跑测预检/预算估算（含 `--probe`）与本地单题桌面试跑窗口 |
| | [scripts/export_review_sheet.py](./scripts/export_review_sheet.py) · [scripts/calibrate_judge.py](./scripts/calibrate_judge.py) · [scripts/paired_trial.py](./scripts/paired_trial.py) | 匿名分层盲评导出解盲、单份标签一致性校准、第四阶段四科配对试验与双人引文盲评 |
| | [scripts/formal_calibration.py](./scripts/formal_calibration.py) · [第五阶段指南](./docs/EVALUATION_GUIDE.md#54-第五阶段独立裁判与正式校准) | 第五阶段只读复算、异家族独立裁判核验、双人数字盲评与联合裁定、误判零分及三次重跑稳定性 |
| **测试与 CI** | [tests/](./tests/)（20 个测试套件） · [GitHub Actions 工作流](./.github/workflows/ci.yml) | 全离线测试覆盖 Schema、答案隔离、账本对账、裁判纠错、配对/正式校准、计分、报表与 CLI。CI 在 push/PR 上验证 Python 3.11 和 3.12。 |

---

## 快速开始

### 1. 安装与一键离线验收（无需 API Key）

```bash
pip install -e ".[dev]"
python scripts/verify_offline.py
```

脚本会依次完成 Windows asyncio 预检、数据集校验、`ruff` 检查、`pytest --cov=socrastem` 全套单测，并在新的 `runs/verify_mock_*` 目录输出离线 Mock 诊断报告（`report.md` / `report.html`）。

诊断报告按已评测轨道等权计算的 **Macro track score** 降序排列，同分时按 **Sample mean score** 降序排列。后者对所有样本取均值。**Track 3 adversarial strategy breakdown** 展示每种已评测对抗策略的均分和塌缩率。

也可分步执行单个命令：

```bash
socra-eval validate data/dev --fail-on-duplicates
socra-eval run --config configs/models.yaml --dataset data/dev --mock --output runs/smoke_test
socra-eval judge --input runs/smoke_test --mock
socra-eval audit --input runs/smoke_test
socra-eval report --input runs/smoke_test --format markdown,html
```

### 2. 接入真实模型与人工盲评校准

完整参数、请求额度控制（`--request-limit`）、推理模型兼容配置（`temperature: null` / `max_completion_tokens`）、文件学生交接（`socra-eval student-reply`）、配对试验与双人正式校准流程详见 **[评测与校准操作指南（docs/EVALUATION_GUIDE.md）](./docs/EVALUATION_GUIDE.md)**：

```bash
# 1. 预检环境变量、估算调用量与费用（加 --probe 探测连通性）
python scripts/preflight_live.py --config configs/models.live.example.yaml --dataset data/dev --tracks track1 --personas novice

# 2. 运行真实评测（去掉 --mock，建议配合 --request-limit 控制累计上限）
socra-eval run --config configs/models.live.example.yaml --dataset data/dev --tracks track1,track2,track3 --personas novice --output runs/live --request-limit 80
socra-eval judge --input runs/live --request-limit 80
socra-eval audit --input runs/live
socra-eval report --input runs/live --format markdown,html

# 3. 导出匿名盲评表 -> 专家填写 -> 解盲 -> 计算人机一致性（双人正式校准见 formal_calibration.py）
python scripts/export_review_sheet.py --input runs/live/judged.jsonl --output-dir runs/review
python scripts/export_review_sheet.py --unblind --labels filled.jsonl --key-map runs/review/blind_key_map.json --output runs/review/human_labels.jsonl
python scripts/calibrate_judge.py --human runs/review/human_labels.jsonl --judge runs/live/judged.jsonl
```

---

## 当前进展状态

| 阶段 | 状态 | 已达成内容（截至 2026-12-13） |
| --- | :---: | --- |
| **Phase 0 & Stage 1（v0.1–v0.2）** | 已完成 | 三轨异步引擎、物理答案隔离、外置 `configs/prompts.yaml`、宏平均与分策略报告、13 份 JSON Schema、GitHub Actions CI |
| **Stage 2.1 & 3.1：四科开发集与治理工具** | 已完成 | 30 道四科双语种子题（数 10 / 物 10 / 化 5 / 算 5；20 中 / 10 英），配齐 `dataset_stats.py` 与零泄露 `check_contamination.py` |
| **真实评测改进专项（P0-1 ~ P0-3 & 第四阶段）** | 工程完成 / 待盲评回收 | 逐轮双向历史隔离与文件学生交接、原子请求账本与只读 `socra-eval audit`、逐票进度与 `evidence-v3` 编号纠错均通过全套离线验收（`verify_offline.py --cleanup` 全绿）；已完成四科 24 对 DeepSeek 真实配对试验，待回收双人盲评表 |
| **Stage 3.2 & Stage 4（v0.8–v1.0）** | 工具就绪 / 进行中 | 第五阶段独立裁判核验与双人正式校准工具（`formal_calibration.py` + `CALIBRATION_CASES.md`）已离线就绪；待补齐 50+ 真实多轮样本、异家族独立裁判、双人专家校准（Spearman $\rho \ge 0.80$、塌缩准确率 $\ge 92\%$）与 300 公开 + 100 私有题库扩充 |

> **数据卫生声明**：私有防污染测试集（`data/test_private/`）严禁提交至主仓库；所有公开题库文件须携带金丝雀字段（`socrastem:v1:canary`）；本仓库不刊载未经实测验证的基线跑分。
