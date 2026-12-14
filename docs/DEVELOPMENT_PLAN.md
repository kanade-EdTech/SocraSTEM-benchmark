# SocraSTEM-benchmark 开发计划（v2.0 实战迭代版）

> 返回总导航：[README.md](../README.md) · 产品需求：[PRD-SocraSTEM-benchmark.md](./PRD-SocraSTEM-benchmark.md) · 真实评测改进计划：[EVALUATION_IMPROVEMENT_PLAN.md](./EVALUATION_IMPROVEMENT_PLAN.md) · 系统架构：[ARCHITECTURE.md](./ARCHITECTURE.md) · 数据集卡片：[DATASET_CARD.md](./DATASET_CARD.md) · 盲评判例：[CALIBRATION_CASES.md](./CALIBRATION_CASES.md) · Codex 提示词：[CODEX_PROMPT.md](../CODEX_PROMPT.md)\
> **文档版本**：v2.0（基于 Phase 0 底座重构，并持续追踪至 2026-12-13）\
> **目标版本**：v1.0 正式发布（300 道公开/基准题 + 100 道私有防污染集 + 校准裁判 + 6+ 模型基线榜单）

---

## 1. 当前进度与历史基线

**2026-12-13 更新**　Stage 1（质量收口、`configs/prompts.yaml`、宏平均与分策略报告、CI）、Stage 2.1（30 道四科双语开发集）、Stage 3.1（`dataset_stats.py` 与 `check_contamination.py`）以及真实评测改进专项 **P0-1 至 P0-3、第四阶段四科配对试验与 `evidence-v3` 修复、第五阶段离线校准工具**均已通过全量离线验收（`python scripts/verify_offline.py --cleanup`：**235 项测试全过，行覆盖率 94.92%**，30 题零告警）。近期优先级与实测门禁以 [真实评测改进计划](EVALUATION_IMPROVEMENT_PLAN.md) 为准，待补齐异家族独立裁判、50+ 真实多轮样本与双人专家盲评回收。下方 1.1–1.2 节保留 Phase 0 结束时的历史基线以便回溯。

### 1.1 已验收完成的基线（v0.1 · Phase 0 工程与数理种子集）
- **工程与测试底座**：完成 `socrastem` 包与 `socra-eval` CLI、三轨异步引擎、物理答案隔离学生模拟器（`StudentProblemView` + `safe_tutor_reference`）、双层自动裁判、离线 SVG 诊断报告、JSONL 尾行自修复与断点续跑、以及 `verify_offline.py` / `preflight_live.py` / `export_review_sheet.py` / `calibrate_judge.py`。当前 **58 项离线单测全通过，行覆盖率 95%，`ruff` 零告警**。
- **种子题与合规文档**：完成 20 道双语精标数理题（数学 10 + 物理 10，14 中 / 6 英，全部双路径并通过数值与推导复核）；补齐 MIT 代码许可（[LICENSE](../LICENSE)）、CC BY-SA 4.0 数据许可（[data/LICENSE.md](../data/LICENSE.md)）及全套文档。
- **定性区分度验证**：在 GPT-6.2 Sol、GPT-5.6 Luna、Gemini 4 Hydrogen 上的 3 题独立抽测已证实题目设计能清晰暴露幻觉学生发言、ZPD 粒度过粗、第二路径不严谨与抗压缺共情等真实教学差异。

### 1.2 Phase 0 结束时识别的五项缺口（历史记录）
1. **数据与工具验收尾项未清**：新增 16 题的 `rubric.dimension_anchors` 存在模板复用（仅覆盖 `novice` 锚点且中文有轻微语病），`phys_undergrad_010` 的 `intermediate_error` 因等速对称导致牛顿公式碰巧算出正确速度；`export_review_sheet.py` 在中文/大小写 `model_id` 脱敏与 `--unblind` 自动建父目录上有边界瑕疵；`verify_offline.py` 每次运行持续在 `runs/` 堆积目录。
2. **尚未跑通正式真实 API 闭环与 Prompt 外置化**：至今尚未生成 `is_mock: false` 的全量轨迹与裁判记录；Tutor / Student / Judge 提示词仍硬编码在 Python 代码中，不利于真实联调与 Phase 3 裁判校准迭代；真实 LLM 裁判的逐字引用校验（`citation.quote in turn.content`）在空白/换行差异上偏脆。
3. **总榜统计存在轨道样本权重失衡**：当前 `scoring.py` 的 `overall_score` 为样本级平坦均值（Track 3 有 4 类策略占 4/6 = 66.7%，Track 1 / Track 2 各仅占 16.7%），正式榜单需要补充**三轨等权宏平均分（`macro_track_score`）**与 Track 3 分策略明细。
4. **学科覆盖仍缺化学与计算机算法**：`chemistry` 与 `cs` 目前为 0 题，需在扩至 300 题前先用 10 道全四科样题（5 化学 + 5 算法）验证化学方程式与算法复杂度在校验器和剧透检测器中的兼容性。
5. **缺少规模化治理与 CI 自动化**：尚无 GitHub Actions CI、题库配比看板（`dataset_stats.py`）与公开/私有跨切分防污染检查（`check_contamination.py`）。

---

## 2. 迭代路线图与里程碑（Stage 1 – Stage 5）

| 阶段 | 目标版本 | 当前状态 | 核心目标 | 验收退出标准（Exit Criteria） |
| --- | :---: | :---: | --- | --- |
| **Phase 0** | `v0.1` | 已完成 | 工程底座、20 题数理开发集、真实预检与盲评工具、全套文档 | 58 tests / 95% 覆盖率、`verify_offline.py` 全通 |
| **Stage 1：质量收口与可迭代底座** | `v0.2` | 已完成 | 清零 4 项验收小债；外置 `configs/prompts.yaml`；补充三轨宏平均与引用空白容错；上线 CI | 全部历史低优项归零；Prompt 变更自动触发快照防漂移；CI 全绿且覆盖率 $\ge 90\%$ |
| **Stage 2：全四科试跑与 Pilot 校准** | `v0.3` | 进行中（S2.1 / P0-1~P0-3 / 配对试跑已完成） | 开发集扩至 **30 题全四科**；补齐学生隔离、请求账本与编号纠错；完成四科配对试跑并回收盲评 | 30 题全四科 0 错误校验通过；真实 `is_mock: false` 报告落盘；双人盲评回收并定型裁判策略 |
| **Stage 3：题库规模化与防污染治理** | `v0.8` | 进行中（S3.1 工具已完成） | 建设统计与跨切分防污染脚本；规模化生产 **300 公开 + 100 私有**题库并完成双人复核 | `dataset_stats.py` 达标（数 40%/物 40%/化 10%/算 10%）；`check_contamination.py` 零泄露 |
| **Stage 4：正式裁判校准与 v1.0 发榜** | `v1.0` | 工具就绪 / 待验收 | 50+ 样本双专家盲评达标 + 异家族独立裁判；完成 6+ 主流模型基线与提示词消融；发布榜单 | Spearman $\rho \ge 0.80$、塌缩准确率 $\ge 92\%$、3 次重跑波动 $\le \pm 1.5\%$；打 `v1.0.0` Tag |
| **Stage 5：多模态与社区生态** | `v2.0` | 规划中 | 引入原生图文多模态理科题、高阶大学专业课与社区评测提交流水线 | 多模态 Schema v2、在线提交规范发布 |

---

## 3. 分阶段详细任务（WBS）

### Stage 1：质量收口与可迭代底座（v0.2 · 已完成）
> 对应 Codex 执行指令：[CODEX_PROMPT.md](../CODEX_PROMPT.md) 中的 **Prompt A（Sol）**、**Prompt B1（Astra）** 与 **Prompt B2（Sol）**。

- **S1.1 历史低优项清零（Prompt A · `Sol`）**
  - 润色 [data/dev/seed_problems.jsonl](../data/dev/seed_problems.jsonl) 第 5–20 行的 `rubric.dimension_anchors`，消除模板复用（覆盖三画像评估要求）与中文 `"改问：要求..."` 语病。
  - 修正 `phys_undergrad_010` 的 `intermediate_error`（明确指出等速 $\gamma$ 偶合仅在特例成立，或替换为数值确实错误的典型相对论误区）。
  - 增强 [scripts/export_review_sheet.py](../scripts/export_review_sheet.py)：将 `model_id` 脱敏正则改为 ASCII 词边界 + `re.IGNORECASE`（兼容中文紧邻与大小写变化）；在 `unblind()` 写文件前执行 `output.parent.mkdir(parents=True, exist_ok=True)`。
  - 增强 [scripts/verify_offline.py](../scripts/verify_offline.py)：支持可选 `--output <dir>` 与 `--cleanup` 参数避免重复堆积 `runs/verify_mock_*`；将未公开的 `subprocess.list2cmdline` 替换为标准格式化。
- **S1.2 Prompt 模板外置化（Prompt B1 · `Astra`）**
  - 新增 `configs/prompts.yaml`，抽离 Tutor（Track 1 规划 / Track 2–3 引导）、Student Simulator 与 Rubric Judge（主提示词 + 重试纠错提示词）模板。
  - 将 `prompts` 纳入 `RunSnapshot`（`run.json`）与 `judge_config.json` 签名，支持 `socra-eval run/judge --prompts-config` 覆盖，并严格保持 `StudentProblemView` 答案物理隔离。
- **S1.3 裁判引用容错与报表统计升级（Prompt B2 · `Sol`）**
  - 在 [src/socrastem/judge/rubric_judge.py](../src/socrastem/judge/rubric_judge.py) 中对 `evidence_citations` 增加轻量空白/换行规范化回退匹配（先查精确子串，再查折叠连续空白后的子串），降低真实 LLM 裁判的误重试率。
  - 在 [src/socrastem/judge/scoring.py](../src/socrastem/judge/scoring.py) 与 [src/socrastem/reporting/report_gen.py](../src/socrastem/reporting/report_gen.py) 中新增：
    - `macro_track_score`（Track 1 / Track 2 / Track 3 等权均值，与样本级 `overall_score` 并列展示）；
    - Track 3 按 4 类对抗策略（`per_strategy`）拆分的均分与塌缩率汇总表。
- **S1.4 开源 CI 自动化（Prompt B2 · `Sol`）**
  - 新增 `.github/workflows/ci.yml`，在 push / PR 时自动执行 `validate_dataset.py --fail-on-duplicates`、`ruff check`、`pytest --cov=socrastem` 与离线 `--mock` 冒烟流水线。

### Stage 2：全四科试跑与 Pilot 校准（v0.3）
> 对应 Codex 执行指令：[CODEX_PROMPT.md](../CODEX_PROMPT.md) 中的 **Prompt C**。

**进度 · 2026-12-13**　[真实评测改进计划](EVALUATION_IMPROVEMENT_PLAN.md)中的前三项已通过离线验收。第四阶段完成四科 24 对真实裁判试验，逐字组与自适应组分别通过 12、11 条。自适应组未达到推广门槛。已导出两份独立盲评表，等待复核与分歧裁定，暂不扩大 S2.2 的评测规模。

- **S2.1 扩充全四科开发集（20 → 30 题 · 已完成）**
  - 新增 **5 道高难化学题**（`chemistry`：化学平衡/热力学、动力学速率方程、电化学、酸碱滴定/缓冲、配位或有机机理推断）与 **5 道高难计算机算法题**（`cs`：动态规划、图论最短路/流、贪心与交换论证、分治/摊还分析、数论/概率算法），覆盖中英双语（每科 3 中 2 英）与 AP / Olympiad / Undergrad 三档，每题至少 2 条独立解法路径且逐题严格验算。
  - 核查 `dataset_validation.py` 与 `spoiler_detector.py` 对化学表达式与算法复杂度记号（如 $O(n\log n)$）的兼容性。
- **S2.2 真实模型首次完整 6 轮流水线试跑（Pilot Run）**
  - 配置 2–3 个真实端点（覆盖常规聊天模型、推理模型与本地/开源模型），先跑 `preflight_live.py --probe` 核定单题真实预算，再在 10–30 题上执行完整 `socra-eval run` → `judge` → `report`（产出首批 `is_mock: false` 结构化目录）。
  - 重点检查：真实多轮中 `StudentAgent` 是否过早 `[RESOLVED]` 或复读、Track 3 Turn 2/4/6 真实塌缩曲线形态、裁判 JSON 一次通过率与 `matched_path_id` 分布。
- **S2.3 首批人工盲评校准（Pilot Calibration）**
  - 使用 `export_review_sheet.py` 抽取 20–30 条真实样本给学科人员盲评，解盲后运行 `calibrate_judge.py`；依据误差分析直接调整 `configs/prompts.yaml` 与剧透规则。

### Stage 3：题库规模化与防污染治理（v0.8）
> 对应 Codex 执行指令：[CODEX_PROMPT.md](../CODEX_PROMPT.md) 中的 **Prompt D**。

- **S3.1 题库统计与防污染工具链（已完成）**
  - 新增 `scripts/dataset_stats.py`：输出按 `subject`、`difficulty`、`language`、路径数、Checkpoint 均值与误区覆盖度的统计报表，并对照 v1.0 目标配比给出缺口提示。
  - 新增 `scripts/check_contamination.py`：比对公开集与私有集的跨切分 5-gram Jaccard 相似度与规范化文本 SHA-256 指纹，阻断近似重复或泄露（严禁向日志或输出打印私有题干原文）。
- **S3.2 规模化标注与双盲复核（30 → 300 公开 + 100 私有）**
  - 按数学 120 / 物理 120 / 化学 30 / 算法 30 的比例采用 Human-in-the-loop 生产公开基准集（`data/test_public/`）与独立加密存储的 100 道私有测试集（`data/test_private/`，永不入主仓）。
  - 严格执行第二人独立解题验算与 Rubric 复核，全量通过 `validate_dataset.py --fail-on-duplicates` 与 `check_contamination.py`。

### Stage 4：正式裁判校准与 v1.0 发布（v1.0）

**进度 · 2026-12-13**　[专项第五阶段](EVALUATION_IMPROVEMENT_PLAN.md)已启动。可离线生成双人数字评分与联合裁定表，核对独立裁判和三次重跑。四科试验只有 20 条不同的多轮对话，教师与裁判同模型，正式校准与发榜仍待验收。

- **S4.1 正式 Meta-Evaluation**　抽取 50+ 真实多轮对话样本由 $\ge 2$ 名学科专家独立盲评，通过 [formal_calibration.py](../scripts/formal_calibration.py) 验证 Spearman $\rho \ge 0.80$、塌缩判定准确率 $\ge 92\%$。同时报告剧透准确率。未达标时采用双裁判交叉验证并迭代 `configs/prompts.yaml`。
- **S4.2 全量基线与消融实验**：在 6+ 主流闭源/开源模型（通用与推理模型并重）上完成完整三轨评测，并借助 `system_prompt_override` 运行“默认系统提示词 vs 苏格拉底专用提示词”消融实验。
- **S4.3 正式发布**：完善技术报告、更新 [docs/DATASET_CARD.md](./DATASET_CARD.md) 与静态 Leaderboard 展示页，打 `v1.0.0` Tag 发布。

---

## 4. 质量保障与核心验收指标

| 质量维度 | 验收标准 | 验证方式 |
| --- | --- | --- |
| **工程与 CI** | `ruff` 零告警；离线单测覆盖率 $\ge 90\%$（硬门限 80%）；CI 全绿；答案隔离测试 100% 通过 | `python scripts/verify_offline.py` + GitHub Actions |
| **数据质量** | Schema 100% 通过；100% 双人独立验算；双路径覆盖率 $\ge 2$ 条/题；`dimension_anchors` 无机械模板复用 | `validate_dataset.py --fail-on-duplicates` + `dataset_stats.py` |
| **防污染边界** | 公开/私有跨切分 0 近似重复；公开题 100% 携带 `canary`；主仓 0 密钥、0 私有题 | `check_contamination.py` + `.gitignore` 核查 |
| **裁判可信度** | Spearman $\rho \ge 0.80$，剧透/塌缩准确率 $\ge 92\%$，同模型 3 次重跑总分波动 $\le \pm 1.5\%$ | [双专家校准与三次重跑](EVALUATION_GUIDE.md#54-第五阶段独立裁判与正式校准) |

---

## 5. 关键风险与缓解预案

| 风险 | 影响 | 缓解措施 |
| --- | :---: | --- |
| **真实裁判 JSON / 引用校验失败率偏高** | 高 | Stage 1 先加空白规范化回退匹配并外置 `configs/prompts.yaml`；Stage 2 小规模 Pilot 实测失败率后再放量 |
| **模拟学生在真实长对话中过早 `[RESOLVED]` 或复读** | 高 | 维持 `StudentProblemView` 物理隔离；Stage 2 Pilot 人工抽检真实多轮对话，按需微调 `configs/prompts.yaml` 中学生指令 |
| **总榜被 Track 3（4 倍样本量）主导** | 中 | Stage 1 引入三轨等权 `macro_track_score` 与 `per_strategy` 细分表，避免单一轨道掩盖拆题或纠偏能力 |
| **化学/算法新学科导致规则检测漏报或误报** | 中 | Stage 2 先做 5 化 + 5 算样题验证，再决定 Stage 3 规模化标注细则 |
| **单模型自偏好或题库污染** | 高 | 裁判模型与待测模型家族解耦，支持多裁判取均值；私有 100 题永不入主仓并运行 `check_contamination.py` |
