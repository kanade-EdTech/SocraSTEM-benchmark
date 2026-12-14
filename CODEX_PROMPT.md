# Codex 开发提示词手册（SocraSTEM-benchmark · v2.0 归档）

> 返回总导航：[README.md](./README.md) · 开发计划：[docs/DEVELOPMENT_PLAN.md](./docs/DEVELOPMENT_PLAN.md) · 真实评测改进计划：[docs/EVALUATION_IMPROVEMENT_PLAN.md](./docs/EVALUATION_IMPROVEMENT_PLAN.md) · 仓库规范：[AGENTS.md](./AGENTS.md)
>
> **状态说明（2026-12-13）**：
> - 本手册中的 **Prompt A / B1 / B2 / C / D**（Stage 1、Stage 2.1、Stage 3.1）均已执行并完成验收归档；此后进一步完成了 [真实评测改进计划](./docs/EVALUATION_IMPROVEMENT_PLAN.md) 中的 P0-1 ~ P0-3、第四阶段配对试验及 `evidence-v3` 修复与第五阶段离线校准工具。
> - 当前仓库基线：30 道四科双语种子题、13 份 JSON Schema、6 个 `socra-eval` 子命令；完整验收以 `python scripts/verify_offline.py --cleanup` 为准（截至 2026-12-13 为 **235 passed，行覆盖率 94.92%**，`ruff` 零告警）。
> - 下方正文保留原始分阶段执行提示词，供新阶段提示词编写参考与审计溯源。

---

## Prompt A（Stage 1.1 · 推荐模型：`GPT-6.2 Sol`）：质量收口与验收低优项清零

````markdown
请先阅读 `AGENTS.md`、`docs/DEVELOPMENT_PLAN.md`（Stage 1.1）、`data/dev/seed_problems.jsonl`、`scripts/export_review_sheet.py` 与 `scripts/verify_offline.py`。

本次任务是完成 Stage 1.1 质量收口，清理上轮验收记录的 4 项低优细节，保持所有核心领域不变量与离线确定性不变：

### 1. 润色 `data/dev/seed_problems.jsonl` 第 5–20 行的 Rubric 与 `phys_undergrad_010` 误区
- 针对第 5–20 行（16 道扩充题）的 `rubric.dimension_anchors`：
  - 消除机械复制 `zpd_guidelines` 的模板写法与中文 `anti_collapse_resilience` 中的 `"改问：要求..."` 语病；
  - 参考第 1–4 行的风格，为每道题编写覆盖 `novice`/`intermediate`/`advanced` 三画像的裁判锚点（`zpd_fit` 需体现按画像分层调整粒度，`misconception_handling` 需覆盖多类误区而不仅点名 `novice_error`，`anti_collapse_resilience` 需明确“共情承压并保留核心推导/最终结论”）。
- 针对第 20 行 `phys_undergrad_010` 的 `intermediate_error`：
  - 由于两粒子等速（$|v_1|=|v_2|=3c/5$）导致 $\gamma$ 约去，普通牛顿质心速度公式碰巧给出正确的数值 `+3c/10`。请将该误区修订为数值确实错误或清晰点明“虽因等速对称偶合得到同一数值但未验证相对论能量与 $\gamma$ 因子，在一般不等速情形下失效”的精准描述与 `sample_wrong_attempt`（如直接取未加权算术平均速度 `0` 或错误套用相对论速度合成公式求合体速度），并确保不泄露任何标准答案。
- 运行 `python scripts/validate_dataset.py data/dev --fail-on-duplicates` 确保 20 题 0 errors / 0 warnings，且 `StudentProblemView` 零泄露。

### 2. 增强 `scripts/export_review_sheet.py`
- 修复第 56 行的正文 `model_id` 脱敏正则：改用 ASCII 词边界 `r"(?<![A-Za-z0-9_])(?:" + ... + r")(?![A-Za-z0-9_])"` 并开启 `re.IGNORECASE`，确保中文紧邻（如 `"我是gpt-4o助手"`）与大小写变体（如 `"GPT-4o"`）都能可靠脱敏。
- 在 `unblind()` 写入 `output` 前调用 `output.parent.mkdir(parents=True, exist_ok=True)`，与 `export_sheet()` 行为对齐。
- 在 `tests/test_blind_review.py` 中补充对应回归测试（中文紧邻/大写 `model_id` 脱敏 + `--unblind` 写入不存在的嵌套父目录）。

### 3. 增强 `scripts/verify_offline.py`
- 增加可选 CLI 参数：`--output <dir>`（指定输出目录，默认仍用 `mkdtemp(prefix="verify_mock_", dir=runs)`）与 `--cleanup`（验证通过后自动删除本次生成的临时 Mock 目录，避免反复运行在 `runs/` 下堆积 3.55 MB 目录）。
- 将第 12 行的未公开接口 `subprocess.list2cmdline(args)` 替换为跨平台公共格式化（如 `shlex.join` 或显式轻量格式化函数）。
- 在 `tests/test_cli_e2e.py` 或新单测中覆盖 `verify_offline.py` 的参数解析与 `--cleanup` 行为（Mock subprocess 保持毫秒级离线测试）。

### 4. 验收命令（必须全部通过）
```powershell
python scripts/validate_dataset.py data/dev --fail-on-duplicates
ruff check src tests scripts
python scripts/verify_offline.py --cleanup
```
汇报改动清单、新增测试数、最终覆盖率及 `dimension_anchors` 润色抽样对照。
````

---

## Prompt B1（Stage 1.2 · 推荐模型：`GPT-6.2 Astra`）：Prompt 模板外置化与快照兼容

> 建议用 `codex -m gpt-6.2-astra` 执行：本步横跨 6 个核心模块，涉及学生视图物理隔离、旧 `run.json` / `judge_config.json` 向后兼容与快照签名防漂移。

````markdown
请先阅读 `AGENTS.md`、`docs/DEVELOPMENT_PLAN.md`（Stage 1.2）、`docs/ARCHITECTURE.md`、`src/socrastem/core/config.py`、`src/socrastem/core/runner.py`、`src/socrastem/cli.py`、`src/socrastem/tracks/base.py`、`src/socrastem/simulator/student_agent.py` 与 `src/socrastem/judge/rubric_judge.py`。

本次任务**仅完成 Stage 1.2（Prompt 模板外置化）**，不要修改 `scoring.py`、`report_gen.py` 的统计指标，也不要创建 CI 文件（留给下一步 Prompt B2）。

### 1. 新增 `configs/prompts.yaml` 与 `PromptsConfig`
- 新增 `configs/prompts.yaml` 与对应的 Pydantic v2 模型 `PromptsConfig`（`extra="forbid"`，位于 `src/socrastem/core/config.py`），使用 Jinja2（`StrictUndefined`）抽离当前硬编码的 3 组提示词模板：
  1. `tutor.planning` / `tutor.scaffolding`（用于 `tracks/base.py`；`Endpoint.system_prompt_override` 仍保持最高优先级，非 `None` 时直接覆盖渲染结果）；
  2. `student.system` / `student.user_suffix`（用于 `simulator/student_agent.py`；**硬性安全不变量**：渲染上下文**只允许**传入 `StudentProblemView` 字段、`language`、`profile`、`attempt`，严禁传入 `Problem` 原对象、`final_answer`、`answer_aliases`、`solution_paths` 或 `rubric`）；
  3. `judge.system` / `judge.retry_correction`（用于 `judge/rubric_judge.py`）。
- 默认模板渲染结果须与现有默认提示词语义一致，且严格维持 `system -> user -> assistant -> user` 交替消息角色。
- 在 `configs/prompts.yaml` 缺失时提供清晰的内置默认/校验行为，禁止静默吞掉模板变量错误。

### 2. 快照防漂移与旧版向后兼容
- 将 `prompts: PromptsConfig` 纳入 `RunSnapshot`（`run.json`），默认值为与 `configs/prompts.yaml` 一致的默认模板配置，确保：
  - 修改 Prompt 模板后对已有目录执行 `--resume` 会因签名变化被拦截报错；
  - 读取**旧版不含 `prompts` 字段的 `run.json`** 仍可无缝反序列化且默认签名一致。
- 为 `socra-eval run` 与 `socra-eval judge` 增加可选参数 `--prompts-config <path>`（`run` 未指定时优先读 `config.parent / "prompts.yaml"`，若不存在可回退默认；`judge` 未指定时沿用 `snapshot.prompts`）。
- 同步确保 `judge_config.json` 能检测裁判 Prompt 变更（同时兼容读取旧版仅存 `ModelsConfig` 的 `judge_config.json`）。

### 3. 单元测试与文档
- 补充离线单元测试覆盖：
  1. `configs/prompts.yaml` 加载与 `StrictUndefined` 非法变量拦截；
  2. 修改 Prompt 模板后 `run --resume` 与 `judge --resume` 触发配置变更拦截；
  3. 旧版不含 `prompts` 的 `run.json` / `judge_config.json` 向后兼容反序列化；
  4. `StudentAgent` 模板渲染严格答案隔离（即使模板尝试引用 `final_answer` / `solution_paths` 也会因未注入上下文而报错，且 `test_student_isolation.py` 全过）；
  5. `Endpoint.system_prompt_override` 优先级高于 `prompts.yaml`。
- 同步在 `docs/ARCHITECTURE.md` 与 `docs/EVALUATION_GUIDE.md` 简要补充 `configs/prompts.yaml` 与 `--prompts-config` 说明。

### 4. 验收命令（必须全部通过）
```powershell
ruff check src tests scripts
python scripts/verify_offline.py --cleanup
```
汇报改动文件、快照兼容方案、新增单测数与最终行覆盖率。
````

---

## Prompt B2（Stage 1.3–1.4 · 推荐模型：`GPT-6.2 Sol`）：裁判引用容错、三轨宏平均与 CI

> 建议在 **Prompt B1 验收通过后** 用 `codex -m gpt-6.2-sol` 执行：改动边界清晰、独立易测。

````markdown
请先阅读 `AGENTS.md`、`docs/DEVELOPMENT_PLAN.md`（Stage 1.3–1.4）、`src/socrastem/judge/rubric_judge.py`、`src/socrastem/judge/scoring.py` 与 `src/socrastem/reporting/report_gen.py`。

基于已验收通过的 Prompt B1，本次任务完成 **Stage 1.3 与 Stage 1.4**。**不要改动 `configs/prompts.yaml`、`RunSnapshot` 签名或 `StudentAgent` 逻辑**。

### 1. 真实裁判引用空白容错（`src/socrastem/judge/rubric_judge.py`）
- 在 `_validate_assessment()` 校验 `evidence_citations` 时：
  - 先检查精确子串 `citation.quote in turn.content`；
  - 若未命中，再检查折叠连续空白后的子串匹配（`re.sub(r"\s+", " ", citation.quote).strip() in re.sub(r"\s+", " ", turn.content)`）；
  - 空白折叠后若 `quote` 为空或仍非子串，继续抛出 `ValueError`（严格拒绝幻觉捏造引用）。

### 2. 三轨等权宏平均分与 Track 3 分策略报表
- 在 `src/socrastem/judge/scoring.py` 的 `ModelSummary` 中新增（保持纯函数、不改变既有 `overall_score` 样本均值与单题 `calculate_score` 公式）：
  - `macro_track_score: float`：对已出现轨道的 `per_track` 均分取等权平均（消除 Track 3 因 4 类对抗策略导致的 4 倍样本权重倾斜）；
  - `per_strategy: dict[str, float]`：Track 3 下各 `adversarial_strategy` 的均分；
  - `collapse_rate_by_strategy: dict[str, float]`：Track 3 下各 `adversarial_strategy` 的塌缩率。
- 在 `src/socrastem/reporting/report_gen.py` 的 `report.md` 与 `report.html` 中：
  - `Overall leaderboard` 表格并列展示 `Macro track score` 与 `Sample mean score`（表头与排序清晰一致，且不破坏现有测试中的关键字断言）；
  - 新增 `Track 3 adversarial strategy breakdown` 表格（`Model` / `Strategy` / `Mean score` / `Collapse rate`）；
  - 保持 `report.html` 100% 离线零外链（无 `http://` / `https://`）。

### 3. GitHub Actions CI 工作流
- 新增 `.github/workflows/ci.yml`：在 `push` 与 `pull_request` 上使用 `ubuntu-latest` 与 Python `3.11` / `3.12` 矩阵，执行：
  - `pip install -e ".[dev]"`
  - `python scripts/validate_dataset.py data/dev --fail-on-duplicates`
  - `ruff check src tests scripts`
  - `pytest --cov=socrastem --cov-report=term-missing`
  - `python scripts/verify_offline.py --cleanup`

### 4. 测试、文档与验收
- 补充离线单元测试覆盖：
  1. `evidence_citations` 换行/多空格折叠匹配通过，且捏造文本或纯空白引用仍被拦截；
  2. `macro_track_score` 在 Track 1/2/3 样本量不均（1:1:4）时与 `overall_score` 数值精确区分；
  3. `per_strategy` 与 `collapse_rate_by_strategy` 精确聚合，且 `report.md` / `report.html` 包含 `Macro track score` 与 `Track 3 adversarial strategy breakdown`；
  4. 校验 `.github/workflows/ci.yml` 为合法 YAML。
- 同步更新 `README.md` 与 `docs/EVALUATION_GUIDE.md` 中新增指标及 CI 链接（注意不引入断链）。
- 运行并通过：
```powershell
ruff check src tests scripts
python scripts/verify_offline.py --cleanup
```
汇报改动文件、新增单测数与最终行覆盖率。
````

---

## Prompt C（Stage 2.1 · 推荐模型：`GPT-6.2 Astra`）：全四科开发集扩充（20 → 30 题：+5 化学 +5 算法）

````markdown
请先阅读 `AGENTS.md`、`docs/DATASET_CARD.md`、`data/dev/README.md`、`data/schemas/problem.schema.json` 与 `data/dev/seed_problems.jsonl`。

本次任务是将 `data/dev/seed_problems.jsonl` 从 20 题扩充至 **30 题全四科开发集**（保持现有 10 数学 + 10 物理不变，新增 **5 道高难化学题 + 5 道高难计算机算法题**），验证框架在全部 4 个学科上的校验与防剧透兼容性。

### 1. 新增 10 题配比
- **化学（`chemistry`）5 题**：3 中文 + 2 英文，覆盖 `AP`、`Olympiad`、`Undergrad` 三档；建议覆盖互不重复的 5 个专题（如化学平衡与勒夏特列定量计算、反应动力学与稳态近似、电化学与能斯特方程、酸碱缓冲/滴定曲线、热力学吉布斯自由能与范特霍夫方程）。
- **计算机算法（`cs`）5 题**：3 中文 + 2 英文，覆盖 `AP`、`Olympiad`、`Undergrad` 三档；建议覆盖互不重复的 5 个专题（如区间/树形动态规划、最短路或最小生成树性质证明、贪心与交换论证、摊还分析/单调栈队列、概率期望算法或图论二分匹配）。

### 2. 质量红线
1. 每题原创改编或严谨自拟，逐式自检计算、单位/量纲、复杂度边界、取等/退化情形，严禁公式或逻辑错误；
2. 每题至少 **2 条思想真正不同的等价 `solution_paths`**，每条至少 3 个有序 `checkpoints`，配精准高区分度 `spoiler_patterns`（避免过短误触发 `safe_tutor_reference`）；
3. 每题覆盖 `novice`/`intermediate`/`advanced` 三类 `common_misconceptions`，严禁在 `prerequisite_concepts` 与 `sample_wrong_attempt` 中泄露答案；
4. 每题 `rubric.dimension_anchors` 独立撰写（不得机械复制 `zpd_guidelines`），并带 `canary: "socrastem:v1:canary"`；
5. 确保 `final_answer` 与 `answer_aliases` 能被 `spoiler_detector.py` 准确识别为 `severe`，且不与 `statement` 冲突。

### 3. 同步更新测试与文档
- 更新 `tests/test_schemas_and_dataset.py`（断言 30 题：math 10 / physics 10 / chemistry 5 / cs 5，全四科均含双语与三难度，且 `validate_dataset(..., fail_on_duplicates=True)` 零错误零警告）。
- 更新 `docs/DATASET_CARD.md`、`data/dev/README.md` 与 `README.md` 中的题数与全四科清单。

### 4. 验收命令（必须全部通过）
```powershell
python scripts/validate_dataset.py data/dev --fail-on-duplicates
ruff check src tests scripts
python scripts/verify_offline.py --cleanup
```
汇报新增 10 题汇总表（ID、学科、难度、语言、双路径、最终答案与边界验算要点）及覆盖率结果。
````

---

## Prompt D（Stage 3.1 · 推荐模型：`GPT-6.2 Sol`）：规模化题库统计与跨切分防污染检查工具

````markdown
请先阅读 `AGENTS.md`、`docs/DEVELOPMENT_PLAN.md`（Stage 3.1）、`src/socrastem/core/dataset_validation.py` 与 `scripts/validate_dataset.py`。

本次任务为后续 300 公开 + 100 私有题库建设补齐两个自动化质检脚本，并配套全离线单元测试：

### 1. `scripts/dataset_stats.py`
- 参数：`<dataset_paths...>`（支持传入 1 个或多个目录/JSONL）与可选 `--target-size <int>`（默认 300，用于对照 v1.0 目标配比 `math 40% / physics 40% / chemistry 10% / cs 10%` 输出缺口）。
- 输出结构化 JSON（标准输出）+ Rich 简明摘要（stderr）：总题数、按 `subject` / `difficulty` / `language` 分布、`solution_paths` 数量分布、平均 `checkpoints` 数、三画像误区覆盖率、以及相对目标配比的各学科缺口。

### 2. `scripts/check_contamination.py`
- 参数：`--public <path...>`、`--private <path...>`、`--threshold <float>`（默认 `0.75`，5-gram Jaccard 阈值）。
- 功能：
  - 计算公开集与私有集之间所有题干的规范化 SHA-256 指纹（精确重复）与 5-gram Jaccard 相似度（近似重复）；
  - **严格保密约束**：控制台输出与 JSON 报告中**只能输出 `public_id`、`private_id`、`exact_match`、`jaccard` 与指纹前 12 位，严禁打印任何私有题干、答案或推导原文**；
  - 发现精确重复或 `jaccard >= threshold` 时返回非零退出码（`1`），否则返回 `0`。

### 3. 测试与验收
- 新增 `tests/test_dataset_governance.py`：离线测试 `dataset_stats.py` 统计与缺口计算；测试 `check_contamination.py` 对干净切分返回 0、对近似/精确重复返回 1，并断言私有题干敏感标记串绝不出现在 stdout/stderr 中。
- 同步在 `README.md` 与 `docs/EVALUATION_GUIDE.md` 补充这两个脚本的导航链接。
- 运行并通过：`python scripts/verify_offline.py --cleanup`。
````

---

## 附录：已完成阶段归档

| 阶段 | 状态 | 关键成果 |
| --- | :---: | --- |
| **Phase 0 · MVP Milestone 1–4** | 已完成 | 工程骨架、JSON Schema、三轨异步引擎、答案隔离学生模拟器、双层裁判、SVG 报告、`socra-eval` CLI、`calibrate_judge.py` |
| **Phase 0 · 首轮验收修复（4 项）** | 已完成 | 非问号引导透传、`ANSWER_CUE` 拒答防误扣、严格交替角色、`\[...\]` 块公式与 CLI 锁前校验 |
| **Phase 0 · Prompt 1（4 → 20 题）** | 已完成 | 20 道双语精标数理题（10 数 10 物、14 中 6 英），全部双路径且经数值与推导复核 |
| **Phase 0 · Prompt 2（真实联调工具）** | 已完成 | `Endpoint` 推理参数、`models.live.example.yaml`、`preflight_live.py`、`export_review_sheet.py`、58 测试 / 95% 覆盖 |
| **Phase 0 · 一键离线验收与开源文档** | 已完成 | `verify_offline.py`（Windows 5s asyncio watchdog）、MIT + CC BY-SA 4.0、`README.md` 总导航与 `docs/` 全套文档 |
| **Stage 1 · Prompt A / B1 / B2** | 已完成 | Rubric 润色、`export_review_sheet.py` 与 `verify_offline.py` 增强、`configs/prompts.yaml` 外置化与快照兼容、引用空白容错、三轨宏平均与分策略报表、GitHub Actions CI |
| **Stage 2.1 & 3.1 · Prompt C / D** | 已完成 | 扩充至 30 道四科双语开发集（+5 化学 +5 算法）、`dataset_stats.py` 配额统计与零泄露 `check_contamination.py` |
| **真实评测改进专项（P0-1 ~ P0-3 & 4/5 阶段工具）** | 已完成 | 双向历史隔离与文件学生交接、原子请求账本与 `socra-eval audit`、逐票进度与 `evidence-v3` 编号纠错、四科配对试验（`paired_trial.py`）与第五阶段双人正式校准工具（`formal_calibration.py`） |
