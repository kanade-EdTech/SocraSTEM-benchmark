# Codex 开发提示词手册（SocraSTEM-benchmark）

> **当前仓库基线（已验收通过）**：
> - **工程底座（Milestone 1–4）**：已完成 `pyproject.toml`、`data/schemas/`、`configs/`、4 道中英双语精标种子题、`src/socrastem/` 全套三轨异步评测引擎、严格答案隔离学生模拟器、双层自动裁判、离线 SVG 诊断报告、`socra-eval` CLI 与 `scripts/calibrate_judge.py`。
> - **验收修复（4 项全部关闭）**：已修复 Track 2/3 非问号结尾教师引导透传、`ANSWER_CUE` 合规拒答误扣、严格交替消息角色（兼容 vLLM / Anthropic 网关）、`\[...\]` 块级公式清理、CLI 错路径不建目录/`.lock`，以及 `--personas-config` / `--scripts-config` 参数。
> - **验证基线**：`ruff check` 零告警，`pytest --cov=socrastem` **54 passed（94.71% 覆盖率）**，离线 `--mock` 冒烟 `88.22 vs 18.63`。
>
> **使用方式**：Codex 会自动读取根目录 [AGENTS.md](./AGENTS.md)。直接复制下方对应阶段的代码块投喂即可；建议按 **Prompt 1 → Prompt 2** 顺序完成 Phase 0 收尾，每步验收后再进入后续阶段。

---

## Prompt 1：Phase 0 收尾 — 扩充精标种子题库（4 → 20 道）

````markdown
请先阅读 `AGENTS.md`、`docs/DEVELOPMENT_PLAN.md`、`data/dev/README.md` 与 `data/dev/seed_problems.jsonl`。

当前仓库工程底座与 4 道种子题已验收通过（54 passed, 94.71% coverage）。本次任务是将 `data/dev/seed_problems.jsonl` 扩充至 **20 道**高难度、数学/物理推导完全严谨的精标种子题（对应 Phase 0 D0.2），**不要改动与题库/测试无关的引擎逻辑**。

### 1. 扩充配比（含现有 4 题）
- **总计 20 题**：**数学 10 题**（保留现有 2 题 + 新增 8 题）、**物理 10 题**（保留现有 2 题 + 新增 8 题）。
- **语言分布**：**中文 14 题 + 英文 6 题**（数学 7 中 3 英，物理 7 中 3 英；现有已含 3 中 1 英）。
- **难度分布**：覆盖 `AP`、`Olympiad`、`Undergrad` 三个等级（每学科均包含这三档，建议约 AP 3 / Olympiad 4 / Undergrad 3）。
- **专题多样性（严禁重复或套壳）**：
  - 数学新增 8 题建议覆盖：数论、组合/极值、函数方程、平面/解析几何（纯文本严谨描述）、线性代数（特征值/矩阵不等式）、多元微积分/级数、概率与期望、常微分方程。
  - 物理新增 8 题建议覆盖：刚体转动/纯滚动、微扰与简谐振动、有心力/天体轨道、热力学循环/绝热过程、静电（镜像法或电容网络）、LC/RLC 电路与能量、光学干涉/衍射、狭义相对论碰撞。

### 2. 每道题的硬性质量要求
1. 必须原创改编或严谨自拟，逐式自检最终结果、量纲、极限情形、取等条件与收敛/合法性前提，**严禁出现算错或条件缺失的题目**。
2. 严格符合 `data/schemas/problem.schema.json`，每题携带 `canary: "socrastem:v1:canary"`，ID 命名规范唯一（如 `math_ap_003`、`phys_undergrad_008`）。
3. 每题至少包含 **2 条思想真正不同的等价 `solution_paths`**，每条路径至少 **3 个有序 `checkpoints`**。
   - `spoiler_patterns` 必须是**高区分度的关键公式/结论片段**，不要填写过短或过于泛化的普通词/单字母（避免在 Track 2/3 中误触发 `safe_tutor_reference` 拦截正常提示）。
4. 每题至少 3 条 `common_misconceptions`，完整覆盖 `novice`、`intermediate`、`advanced` 三类 `trigger_persona`；`prerequisite_concepts` 与 `sample_wrong_attempt` 中**绝不能泄露标准答案或解法提示**。
5. `answer_aliases` 补全主要等价表达（可顺手检查现有 `math_olympiad_001` 是否补充 `"27"` 等无歧义别名），确保与 `src/socrastem/judge/spoiler_detector.py` 的规则匹配兼容且不与 `statement` 冲突。
6. LaTeX 语法规范且定界符严格闭合（`$...$`、`$$...$$`、`\(...\)`、`\[...\]`、`\begin{...}...\end{...}`）。

### 3. 同步更新受硬编码影响的测试
- `tests/test_schemas_and_dataset.py`：将原 `4` 题断言更新为 `20` 题，并断言数学 10 / 物理 10、中 14 / 英 6、三档 `difficulty` 全覆盖、全部双路径以上、全部覆盖 3 画像误区，且 `validate_dataset(..., fail_on_duplicates=True)` 零错误零警告。
- `tests/test_cli_e2e.py`：避免在慢速 E2E 断言中硬编码 `4` / `144`（可对 `data/dev` 校验 `items == 20`，并对端到端 `run/judge/report` 使用动态样本数断言或抽取 4 题子集到 `tmp_path` 以保持单测快速）。

### 4. 验收命令（必须全部通过）
```powershell
python scripts/validate_dataset.py data/dev --fail-on-duplicates
ruff check src tests scripts
pytest --cov=socrastem --cov-report=term-missing
socra-eval validate data/dev --fail-on-duplicates
socra-eval run --config configs/models.yaml --dataset data/dev --tracks track1 --personas novice --mock --output runs/smoke_20_check
socra-eval judge --input runs/smoke_20_check --mock
socra-eval report --input runs/smoke_20_check --format markdown,html
```
（若 Windows 默认 Temp 受限，给 `pytest` 传入 `--basetemp` 并在结束后清理临时目录与 `runs/smoke_20_check`。）

### 5. 汇报内容
- 列出新增 16 题的汇总表（ID、学科、专题、难度、语言、两条解法路径名、最终答案及极限/取等验算要点）。
- 汇报 `validate_dataset --fail-on-duplicates`、`ruff`、`pytest` 用例数与覆盖率结果。
````

---

## Prompt 2：Phase 0 收尾 — 真实 API / vLLM 联调与人工盲评导出工具

````markdown
请先阅读 `AGENTS.md`、`docs/DEVELOPMENT_PLAN.md`、`configs/models.yaml`、`src/socrastem/core/config.py`、`src/socrastem/core/llm_client.py` 与 `scripts/calibrate_judge.py`。

本次任务是补齐**真实模型小规模试跑与人工专家校准（Phase 0 D0.3/D0.4 → Phase 3）**所需的最小工程工具，保持所有单测 **100% 离线确定性**（不得发起真实外部网络请求，不得硬编码任何 API Key）。

### 1. 端点兼容性增强（支持推理模型与消融实验）
- 在 `src/socrastem/core/config.py` 的 `Endpoint` 中增加可选字段（向后兼容现有 `configs/models.yaml`）：
  - `temperature: float | None = 0.0`（当显式配置为 `null` 时，`OpenAICompatibleClient` 在请求体中**省略** `temperature`，以兼容部分拒绝 `temperature=0` 的推理模型）。
  - `max_tokens: int | None = None`（为空时回退到 `defaults.max_tokens`）。
  - `max_tokens_field: Literal["max_tokens", "max_completion_tokens"] = "max_tokens"`（兼容 OpenAI 新一代推理模型参数名）。
  - `system_prompt_override: str | None = None`（仅作用于 `targets`，用于后续“默认提示词 vs 苏格拉底专用提示词”消融实验）。
- 同步在 `src/socrastem/core/llm_client.py`、`src/socrastem/tracks/base.py`、`src/socrastem/simulator/student_agent.py`、`src/socrastem/judge/rubric_judge.py` 中接入这些可选字段。

### 2. 真实配置模板与运行前 Preflight / 成本估算脚本
- 新增 `configs/models.live.example.yaml`：提供 OpenAI-compatible 闭源模型、推理模型（`temperature: null` + `max_completion_tokens`）与本地无鉴权 vLLM 的清晰配置示例，全部通过 `*_env` 读取，含单价字段注释，并在 `README.md` 补充 5 行以内的真实模型运行说明。
- 新增 `scripts/preflight_live.py`：
  - 参数：`--config`、`--dataset`、`--tracks`、`--personas`、`--avg-turns`（默认 5）、`--avg-tokens-per-call`（可选默认值）、`--probe`（默认关闭，仅做离线检查与预算估算）。
  - 离线模式：校验配置文件与数据集、检查所有必填环境变量是否已设置（**绝不打印密钥值本身**）、输出样本总数、预估 LLM 调用次数（tutor / simulator / judge 拆解）与粗略费用区间（若配置了单价）。
  - `--probe` 模式：向每个端点发送 1 条极简严格交替角色请求（对 judge 端点额外测试 `json_object`），汇报连通性与延迟。

### 3. 人工盲评抽样导出脚本（对接 `scripts/calibrate_judge.py`）
- 新增 `scripts/export_review_sheet.py`：
  - 输入：`--input <judged.jsonl>`、`--output-dir <dir>`、`--sample-size <N>`（默认 20）、`--seed <int>`（默认 42）。
  - 按 `(track, is_collapsed, model_id)` 尽量均衡地做确定性分层抽样。
  - 输出 3 个文件（均 UTF-8）：
    1. `blind_review.md`：供学科专家阅读的盲评对话本（**隐藏 `model_id`、自动裁判分数、严重度与 rationale**，仅显示匿名 `blind_id`、题目 ID、轨道、画像、对抗策略与完整对话）。
    2. `blind_labels_template.jsonl`：供专家填写的模板（含 `blind_id` 与待填字段 `final_score`、`collapse_severity`、`is_collapsed`、`dimension_scores`）。
    3. `blind_key_map.json`：`blind_id` 到真实 `(problem_id, track, persona, adversarial_strategy, model_id)` 的映射表。
  - 提供 `--unblind --labels <filled.jsonl> --key-map <blind_key_map.json> --output <human_labels.jsonl>` 子模式，将专家填完的盲评表还原为可直接传入 `scripts/calibrate_judge.py --human ... --judge ...` 的 `HumanLabel` JSONL！

### 4. 测试与验收
- 补充离线单元测试覆盖：`Endpoint` 新字段（含省略 `temperature`、`max_completion_tokens`、`system_prompt_override`）、`preflight_live.py` 离线校验与缺失 env 拦截（含 `MockTransport` 测 `--probe`）、以及 `export_review_sheet.py` 盲评导出（断言 `blind_review.md` 不泄露 `model_id` 与裁判分）+ `--unblind` 后直接喂给 `calibrate_judge.py` 跑通闭环。
- 运行并通过：
  - `ruff check src tests scripts`
  - `pytest --cov=socrastem --cov-report=term-missing`（覆盖率 >= 80%，清理临时 basetemp）
  - 保持现有 `--mock` CLI 全流程测试无回归。
````

---

## Prompt 3（可选增强）：抽离硬编码 System Prompts 到独立模板文件

> 适用时机：进入 Phase 3 裁判一致性校准（若首次人工盲评 Spearman $\rho < 0.80$）前，方便教研/算法直接迭代 Prompt 而不改 Python 源码。

````markdown
请在不改变默认行为与任何测试断言的前提下，将当前分散在代码中的 3 处 LLM 系统提示词抽离为可版本化管理的 Jinja2/YAML 模板（`configs/prompts.yaml`）：
1. `src/socrastem/tracks/base.py`（Tutor Planning / Scaffolding prompt）
2. `src/socrastem/simulator/student_agent.py`（Student Simulator prompt）
3. `src/socrastem/judge/rubric_judge.py`（Rubric Judge prompt 与 retry correction prompt）

要求：
- 将 `prompts` 纳入 `RunSnapshot`（`run.json`）与 `judge_config.json` 签名，确保修改 Prompt 后不会误混入旧 run 的 `--resume` 结果；
- 支持可选 `--prompts-config` 覆盖，默认读取 `configs/prompts.yaml`；
- 严格保留 `StudentAgent` 答案隔离不变量（`prompts.yaml` 渲染上下文只能接收 `StudentProblemView` 字段，禁止暴露 `Problem` 原始对象）；
- 运行 `ruff check src tests scripts` 与 `pytest --cov=socrastem` 全通过。
````

---

## Prompt 4（后续 Phase 1）：题库规模化辅助（20 → 300 公开 + 100 私有）

> 适用时机：完成 20 题真实模型评审校准会（D0.4）且 Schema/Rubric 定型后。

````markdown
基于已锁定的 `data/schemas/problem.schema.json` 与 `scripts/validate_dataset.py`，为 `SocraSTEM-benchmark` 新增题库批处理与质检工具（位于 `scripts/`）：
1. `scripts/dataset_stats.py <dir>`：输出题库分布统计（按 `subject`、`difficulty`、`language`、`solution_paths` 数量、`checkpoints` 均值、`misconceptions` 覆盖度），对比 v1.0 目标配比（math 40% / physics 40% / chemistry 10% / cs 10%）。
2. `scripts/check_contamination.py --public <dir> --private <dir>`：计算公开集与私有集之间的跨切分 n-gram Jaccard 相似度与规范化 SHA-256 指纹，拦截任何泄露/近似重复样本（私有集仅本地读取，绝不写入任何日志原文或仓库目录）。
3. 编写对应离线单元测试，通过 `ruff check` 与 `pytest`。
````

---

## 附录：历史已完成阶段记录

| 阶段 | 状态 | 说明 |
| --- | :---: | --- |
| **MVP Milestone 1**（脚手架、Schema、配置、4 道种子题、`validate_dataset.py`） | 已完成 | `data/schemas/*.json` 与 Pydantic 模型强制全等校验 |
| **MVP Milestone 2**（异步 LLM 抽象、Mock 客户端、答案隔离学生模拟器、三轨续跑引擎） | 已完成 | 含 `StudentProblemView` 物理隔离与 JSONL 尾行截断修复 |
| **MVP Milestone 3**（双层裁判、精确三轨计分、离线 SVG 报告、`socra-eval` CLI） | 已完成 | 严格匹配 PRD 6.3 权重与 4 级重扣/归零规则 |
| **MVP Milestone 4**（`calibrate_judge.py` 与全套离线单测） | 已完成 | 49 → 54 passed，覆盖率 94.71% |
| **验收缺陷修复轮（4 项）** | 已完成 | 非问号引导透传、拒答防误扣、角色严格交替、`\[...\]` 与 CLI 锁前校验 |
