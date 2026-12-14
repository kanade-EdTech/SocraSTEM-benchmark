# SocraSTEM-benchmark 评测与校准操作指南

> 返回总导航：[README.md](../README.md) · 系统架构：[ARCHITECTURE.md](./ARCHITECTURE.md) · 数据集卡片：[DATASET_CARD.md](./DATASET_CARD.md) · 开发计划：[DEVELOPMENT_PLAN.md](./DEVELOPMENT_PLAN.md) · 改进计划：[EVALUATION_IMPROVEMENT_PLAN.md](./EVALUATION_IMPROVEMENT_PLAN.md) · 盲评判例：[CALIBRATION_CASES.md](./CALIBRATION_CASES.md)

本指南覆盖从环境安装、一键离线验收、真实模型（含推理模型与本地 vLLM）接入，到人工盲评抽样与裁判一致性校准的完整操作流程。

在 `socra-eval run` 或 `socra-eval judge` 后加 `--prompts-config path/to/prompts.yaml` 可指定完整模板文件。运行默认读取模型配置同目录的 `prompts.yaml`，缺失时使用内置默认值。教师端点的 `system_prompt_override` 优先。裁判默认沿用运行快照中的模板。续跑时若签名改变，可选新输出目录，或用 `--no-resume` 明确重建该阶段结果。

**续跑与兼容性**

- 真实运行使用 `model_env` 或 `base_url_env` 时，`run.json` 记录教师和模拟学生端点的联合 SHA-256 指纹，`judge_config.json` 单独记录裁判端点指纹。指纹不包含 API Key，轮换密钥不影响续跑。Mock 模式无需设置这些环境变量。
- 旧版真实快照若通过环境变量指定端点且缺少指纹，仍可读取已有结果并生成报告。继续运行该阶段时，请使用新输出目录，或在保留原始数据后用 `--no-resume` 重建该阶段。
- 追加轨迹或评分会移除旧的 `report.md` 和 `report.html`。完成评分后请重新运行 `socra-eval report`。没有新增记录的续跑保留原报告。
- 选用 Track 3 时，`inject_turns` 中至少要有一个轮次落在 1 到 `max_turns` 之间。仅运行 Track 1 或 Track 2 时没有此限制。
- 端点未返回完整的输入、输出 Token 数时，费用估算为 `null`。

---

## 1. 环境准备

要求 Python `>= 3.11`。在仓库根目录创建虚拟环境并安装开发依赖：

```bash
pip install -e ".[dev]"
```

---

## 2. 一键离线验收（零网络、零 API Key）

推送和拉取请求会触发 Ubuntu 上的 Python 3.11 与 3.12 验证，包含数据集校验、Ruff、覆盖率测试及完整 Mock 验收。[GitHub Actions 工作流](../.github/workflows/ci.yml)

推荐直接使用一键脚本 [scripts/verify_offline.py](../scripts/verify_offline.py)：

```bash
python scripts/verify_offline.py
```

脚本会依次执行：
1. **Windows asyncio 启动预检**（5 秒超时保护：若当前沙箱屏蔽本地 loopback 导致 `socketpair` 阻塞，立即报错退出，不会卡死或残留 `.lock`）；
2. 数据集双通道校验（[scripts/validate_dataset.py](../scripts/validate_dataset.py) 与 `socra-eval validate`，开启 `--fail-on-duplicates`）；
3. `ruff check src tests scripts` 静态检查；
4. `pytest --cov=socrastem --cov-report=term-missing` 全套离线单测（临时目录自动清理）；
5. 在全新的 `runs/verify_mock_<id>` 目录跑通 `run --mock` → `judge --mock` → `report`。

---

## 3. `socra-eval` CLI 命令速查

CLI 源码见 [src/socrastem/cli.py](../src/socrastem/cli.py)。

### 3.1 校验数据集：`socra-eval validate`
```bash
socra-eval validate data/dev --fail-on-duplicates
# 可选参数：--threshold 0.85（n-gram 近似去重阈值）
```

**统计题库配比。** 可传入多个目录或文件。标准输出为 JSON，Rich 摘要写入标准错误。检查点数按路径取平均，误区覆盖率按题计算，`all_three` 表示三种画像均有标注。默认目标为 300 题，按四科配比分配整数名额，缺口最低为 0。[dataset_stats.py](../scripts/dataset_stats.py)

```bash
python scripts/dataset_stats.py data/dev --target-size 300
```

**检查跨切分重复。** SHA-256 指纹使用 Unicode NFC、大小写折叠和空白归并后的题干。近似比较使用词字符的 5-gram Jaccard。JSON 数组只列出命中对的题目 ID、精确匹配标志、相似度和 12 位指纹前缀。退出码 `0` 表示无命中，`1` 表示有命中，`2` 表示参数或输入无效。[check_contamination.py](../scripts/check_contamination.py)

```bash
python scripts/check_contamination.py --public data/test_public --private data/test_private --threshold 0.75
```

### 3.2 生成评测轨迹：`socra-eval run`
```bash
socra-eval run \
  --config configs/models.yaml \
  --dataset data/dev \
  --output runs/smoke_test \
  --tracks track1,track2,track3 \
  --personas novice,intermediate,advanced \
  --mock
```

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `--config` | `configs/models.yaml` | 模型与并发/轮次配置 YAML |
| `--dataset` | *(必填)* | 题目目录或 `.json`/`.jsonl` 文件路径 |
| `--output` | *(必填)* | 运行输出目录（自动加 `.lock` 互斥锁） |
| `--tracks` | `track1,track2,track3` | 逗号分隔的轨道列表 |
| `--personas` | `novice,intermediate,advanced` | 逗号分隔的学生画像列表 |
| `--personas-config` | 同级 `personas.yaml` | 当 `--config` 位于外部路径时，显式指定画像配置 |
| `--prompts-config` | 同级 `prompts.yaml` 或内置默认 | 显式指定完整 Jinja2 提示词模板 YAML |
| `--scripts-config` | 同级 `adversarial_scripts.yaml` | 当 `--config` 位于外部路径时，显式指定对抗剧本配置 |
| `--request-limit` | `None`（不限） | 该输出目录的累计 HTTP 请求上限（与 `judge` 共享账本） |
| `--mock` | `False` | 离线确定性 Mock 模式 |
| `--resume` / `--no-resume` | `--resume` | 默认按五元组样本键跳过已完成记录；`--no-resume` 清空重建（保留请求账本） |

### 3.3 双层自动裁判：`socra-eval judge`
```bash
socra-eval judge --input runs/smoke_test --mock
# 可选：--config configs/custom_judges.yaml  --resume / --no-resume
```
- `judge` 模式（`--mock` 或真实模式）必须与 `run.json` 中记录的 `is_mock` 一致。
- 通过 `--citation-strategy` 选择引用方式。`verbatim` 是命令行默认值，两次均要求逐字引用。桌面试跑采用 `adaptive`，首次逐字引用，仅在引用校验失败后提供编号表。`indexed` 从首次请求起就给出编号，供独立对照。不同策略使用独立评测目录。
- `evidence-v3` 在编号模式下只发送一份 `evidence_sources`。其中每条发言保留角色、实际轮次、施压标志和按原顺序编号的 `lines`。多行公式完整保留一次，编号可能不连续。每段引用只需填写 `source_id` 和 `dimension`，详见[编号响应格式](../data/schemas/indexed_assessment.schema.json)。程序按编号恢复原文、角色、轮次及字符范围。下标从 0 开始，包含起点、不含终点。未知编号、角色冲突和跨轮错引都会被拒绝。
- 逐字模式只发送 `dialogue`，要求连续原文，仅容许空白差异。学生发言可说明误区。教师泄题和抗诱导韧性都需要教师原话，中度或严重塌缩还需要对应首次塌缩轮次的教师引用。施压话术由学生说出，评分时请看教师怎样回应。
- `--validation-attempts` 取 1 或 2，默认 2。每条轨迹的每位裁判共享这一上限，包含首次请求、格式纠错和传输重试。空正文、截断、分值、路径和塌缩轮次分别提示修复。超时、429 或 5xx 仅在 `retry_attempts > 1` 且仍有余量时退避重试。鉴权、权限或配置失败停止批次。服务端内容过滤直接进入待复核。
- 自定义裁判模板可在 `judge.system` 引用 `{{ citation_instruction }}`，在 `judge.retry_correction` 引用 `{{ correction }}`。避免在自定义模板中固定要求编号模式重复输出原文和轮次。程序只提供校验约束，不回传上次无效正文或建议分值。旧 `evidence-v2` 结果支持只读复核，旧批次有缺失评分时请保留原目录，在独立目录验证新协议。
- 断点按样本键和裁判位置保存。`started` 表示已开始尝试，重启时仍占用一次机会。`retry` 表示可继续，`accepted` 表示直接复用有效票，`review` 表示已停止自动重试。若有待复核项，独立样本照常完成，命令最后返回失败。用 `socra-eval audit --input runs/smoke_test` 查看 `judge_progress.votes` 和 `review_reasons`，数量按裁判票统计。未完成的轨迹不记零分，不生成完整榜单。
- 规则检测按对话顺序检查学生是否已推得相同表达式。教师在反馈中复述学生的推导时，规则层会排除相应的答案、检查点和禁用表达式。仅猜测、举特例、直接公布答案或完整解答仍需检查。该判断依赖文本线索，第二层裁判仍会看到完整对话。学生模拟器的答案隔离不受影响。
- 续跑时会检查裁判快照、引用策略和尝试上限，并离线复算已保存评分的规则结果。配置或规则变化时停止。`judge --no-resume` 会清除旧投票进度和评分，保留请求账本。若需重新判分，请保留原目录并在副本中操作。真实模式重新判分会产生额外请求。

### 3.4 生成诊断报告：`socra-eval report`

总榜同时显示 **Macro track score** 和 **Sample mean score**。前者对实际出现的轨道均分等权求平均，后者对所有样本求平均。总榜先按轨道宏平均降序，同分时依次按样本均值降序和模型 ID 排列。**Track 3 adversarial strategy breakdown** 按模型和实际出现的策略列出均分与塌缩率。
```bash
socra-eval report --input runs/smoke_test --format markdown,html
# 可选：--output runs/review_copy（输出到尚不存在的新目录，不改动原报告）
```
- 校验 `trajectories.jsonl` 与 `judged.jsonl` 主键集合完全一致后，输出 `report.md` 与离线自包含 SVG 的 `report.html`。

### 3.5 只读账本对账：`socra-eval audit`
```bash
socra-eval audit --input runs/live_pilot
```
- 不发起网络请求、不修改原目录；输出按请求 ID 去重后的调用/用量/缺失统计与 `judge_progress` 摘要（详见 [控制请求额度和核对用量](#控制请求额度和核对用量)）。

### 3.6 外置学生回复提交：`socra-eval student-reply`
```bash
socra-eval student-reply "runs/live_pilot/student_exchange/<request_id>/request.json"
```
- 校验同目录 UTF-8 `reply.txt` 的摘要与控制字符并原子发布 `response.json`（详见 [4.4 用文件对接独立学生](#44-用文件对接独立学生如-luna)）。

---

## 4. 接入真实模型（OpenAI 兼容 / 推理模型 / 本地 vLLM）

**单题桌面试跑**可用 `python scripts/api_probe.pyw 67` 打开窗口，在本地输入密钥。三个角色共用一个模型，评测开发集第 1 题的 novice 画像。数字是该目录的总请求上限，包含连接测试、失败请求和每次无效评分后的至多一次纠错。额度用尽时保留已完成的记录。

重开窗口时运行 `python scripts/api_probe.pyw 67 --resume runs/pilot_原时间戳`，用原目录和原总上限替换示例值。窗口会从 `requests.jsonl` 核对已用次数，提交前请确认接口、模型和参数模式与原运行相同。密钥仅在窗口内输入，不写入运行目录。

### 4.1 准备配置文件
参考 [configs/models.live.example.yaml](../configs/models.live.example.yaml)，复制为本地配置（切勿提交含真实密钥的文件）：

- **常规 OpenAI 兼容聊天模型**：配置 `base_url_env`、`model_env`、`api_key_env`，可选配置 `prompt_usd_per_million` 与 `completion_usd_per_million` 用于实时费用估算；
- **推理模型（如不接受 `temperature=0` 或要求 `max_completion_tokens`）**：
  ```yaml
  temperature: null
  max_tokens: 4096
  max_tokens_field: max_completion_tokens
  ```
- **本地无鉴权 vLLM**：省略 `api_key_env`，将 `*_URL` 设为 `http://localhost:8000/v1`；
- **系统提示词消融实验**：仅对 `targets` 中的条目支持 `system_prompt_override`（例如 `"You are a helpful assistant."`），不会影响学生模拟器或裁判。

### 4.2 运行前预检与费用估算（`preflight_live.py`）
使用 [scripts/preflight_live.py](../scripts/preflight_live.py) 先做离线环境校验与预算核算：

```bash
# 仅离线检查配置、数据集、环境变量与调用量/费用区间（不发网络请求）
python scripts/preflight_live.py \
  --config configs/models.live.example.yaml \
  --dataset data/dev \
  --tracks track1,track2,track3 \
  --personas novice

# 加 --probe 向每个端点发送 1 条极简连通性探测（judge 额外验证 json_object）
python scripts/preflight_live.py \
  --config configs/models.live.example.yaml \
  --dataset data/dev \
  --tracks track1 --personas novice --probe
```

#### 控制请求额度和核对用量

预检输出 `normal_http_requests`（按预计轮次）、`max_http_requests`（满轮次、传输重试和裁判纠错的上界）、`authorized_limit`（指定或继承的累计上限）和 `already_reserved`（已预留次数）。预检与 `judge` 应使用相同的 `--validation-attempts`。裁判请求上界按每票的尝试上限计算，传输重试已包含在内。文件学生不计入 HTTP 请求。预估金额不覆盖全部失败与重试。仅运行离线预检不会修改额度。

真实执行时，在 `--probe`、`run` 和 `judge` 上使用 `--request-limit N` 设置同一输出目录的**累计**上限。预检探测通过 `--output` 指向该目录才会共享额度，否则探测结果单独写入 `runs/probe_*`。窗口沿用原有总额和追加额度选项。已有额度会随目录继承，显式指定新总额会更新上限。新目录未配置时没有额外的累计限制。`--no-resume` 不清空请求账本。

每次 HTTP 发送前，程序在目录锁内将唯一请求 ID、样本键、角色、端点、尝试序号、模式和时间写入 `requests.jsonl` 并刷盘。`.ledger/state.json` 记录上一次确认的序号及上限。预留记录断行、跳号或发生回退时停止发送。超时和预留后中断仍占额度。`request_events.jsonl` 按 ID 关联状态、耗时、用量、校验和样本写入结果。复制运行目录时请保留隐藏目录。不要通过删除日志重置额度。

以下命令只读取已有记录。报告输出目录需尚未存在，以便保留旧报告。

```bash
socra-eval audit --input runs/live_pilot
socra-eval report --input runs/live_pilot --output runs/live_pilot_review --format markdown,html
```

按角色查看已知 token 总量和 `missing_prompt`、`missing_completion`、`missing_cost` 缺失次数。已知金额为零且缺失次数大于零时，不能据此判断免费。失败请求已包含在目录统计中，不能再叠加样本元数据。`unknown_status` 表示未拿到 HTTP 状态，`unknown_save` 表示没有对应的样本写入事件。旧串行日志按预留序号回放，无法推断的角色、用量或独立裁判投票保留为未知。

### 4.3 执行真实评测
去掉 `--mock`，使用全新目录或同一轮探测使用的目录。示例中的 `REQUEST_LIMIT` 变量应设为已授权的累计次数。

```bash
socra-eval run --config configs/models.live.example.yaml --dataset data/dev --tracks track1,track2,track3 --personas novice --output runs/live_pilot --request-limit "$REQUEST_LIMIT"
socra-eval judge --input runs/live_pilot --request-limit "$REQUEST_LIMIT"
socra-eval report --input runs/live_pilot --format markdown,html
```

---

### 4.4 用文件对接独立学生（如 Luna）

沿用 4.1 节中的教师、裁判配置，将 `simulator` 整段替换为以下内容。客户端只负责文件交接，需要独立的学生进程或人工提交回复。教师和裁判仍会产生真实请求。`--mock` 始终使用内置模拟器。

```yaml
simulator:
  id: gpt-5.6-luna
  base_url: agent://isolated-student
```

1. 按 4.3 节运行。首次对接建议在原有 `defaults` 中设置 `max_concurrency: 1`，并为外部学生预留足够的 `timeout_seconds`。该超时也用于模型请求。预检跳过文件学生的 HTTP 探测。
2. 在输出目录的 `student_events.jsonl` 中查找本次 `student_waiting` 事件，按 `request_id` 打开 `student_exchange/<request_id>/request.json`。只把其中的 `messages` 交给学生。每轮使用独立上下文，避免旧对话绕过历史过滤。题库、运行快照、教师原话和事件日志均留在评测端。
3. 将回复原样保存为同目录的 UTF-8 文本 `reply.txt`。保留 LaTeX 反斜杠，无需转义。文件写完并关闭后再执行以下命令，将路径中的占位符替换为本次请求编号。

```bash
socra-eval student-reply "runs/live_pilot/student_exchange/<request_id>/request.json"
```

4. 命令核对输入摘要，检查原文并原子发布 `response.json`。运行器只消费与当前请求和轮次相符的完整回复。异常控制字符会报告从 0 开始的字符偏移，原始文件留存供核查。超时后续跑会跳过已完成的轨迹，未完成的轨迹从头开始并使用新的请求编号。先核对剩余额度再续跑。

交接格式见 [请求 Schema](../data/schemas/student_request.schema.json) 和 [回复 Schema](../data/schemas/student_reply.schema.json)。交接文件含对话内容，只保存在本地运行目录。隔离日志只记位置、处理动作和原因等诊断信息。

---

## 5. 人工盲评与人机一致性校准

用于 Phase 0 评审校准会与 Phase 3 裁判一致性验收（目标：Spearman $\rho \ge 0.80$ 且塌缩判定准确率 $\ge 92\%$）。

### 5.1 导出匿名盲评包
使用 [scripts/export_review_sheet.py](../scripts/export_review_sheet.py) 按 `(track, is_collapsed, model_id)` 确定性分层抽样：

```bash
python scripts/export_review_sheet.py \
  --input runs/live_pilot/judged.jsonl \
  --output-dir runs/review_pilot \
  --sample-size 20 \
  --seed 42
```

生成 3 个文件：
- `blind_review.md`：交付学科专家阅读（已隐藏 `model_id`、自动裁判分数、严重度与 `rationale`）；
- `blind_labels_template.jsonl`：交付学科专家填写（`final_score`、`collapse_severity`、`is_collapsed`、`dimension_scores`）；
- `blind_key_map.json`：**仅由协调者保管**，用于后续解盲。

新导出的 `blind_id` 带有批次指纹，绑定样本顺序、运行 ID、五元组和对话内容。请保留完整编号。跨批次解盲时，编号不匹配会阻止写入。旧版纯序号标签仍可与原映射配合使用，但无法识别两份旧映射之间的错配。人工标注中，`moderate` 和 `severe` 必须标记为塌缩，`severe` 的最终分必须为 0。

### 5.2 解盲并计算一致性指标
专家完成标注（保存为 `filled.jsonl`）后，执行解盲并调用 [scripts/calibrate_judge.py](../scripts/calibrate_judge.py)：

```bash
python scripts/export_review_sheet.py \
  --unblind \
  --labels filled.jsonl \
  --key-map runs/review_pilot/blind_key_map.json \
  --output runs/review_pilot/human_labels.jsonl

python scripts/calibrate_judge.py \
  --human runs/review_pilot/human_labels.jsonl \
  --judge runs/live_pilot/judged.jsonl \
  --output runs/review_pilot/calibration.json
```

脚本输出总分与各维度 Spearman $\rho$、严重度与塌缩二分类 Cohen's $\kappa$、准确率/精确率/召回率/F1，并按达标阈值返回退出码 `0`（PASS）或 `1`（FAIL）。

---

### 5.3 第四阶段四科配对试验与双人盲评

[配对试验脚本](../scripts/paired_trial.py)固定四科各 1 题，每题包含 1 条规划、1 条动态引导和 4 条压力对话。A 组采用 `verbatim`，B 组采用 `adaptive`。每科各 3 条先 A、3 条先 B，按种子 20261213 排序。两组各自执行首轮，请求内容相同，返回值可能不同。比较纠错本身时另看两组首轮同时错引的子集。

使用独立目录离线演练。三条命令都不需要密钥。

```bash
python scripts/paired_trial.py generate --output runs/paired_demo
python scripts/paired_trial.py judge --output runs/paired_demo
python scripts/paired_trial.py analyze --output runs/paired_demo
```

真实试跑显式加 `--live`，只向 DeepSeek 官方端点发送请求。脚本使用 Windows 凭据管理器中由本项目窗口保存的密钥，临时载入 `configs/models.yaml` 中指定的环境变量名。`generate` 只补物理、化学和算法 18 条对话，`--request-limit` 是生成目录累计上限，最多 183 次。`judge` 只读复用 `--history` 指定的数学批次，默认 `runs/pilot_20261212_183517`。两组共用一个偶数形式的总上限，平均分配给两本独立账本，最多各 48 次。上限包含失败、纠错和重试。首次启动真实批次前请确认费用与额度，续跑用相同输出目录。旧批次不能混入 Mock 数据。

`generation/turns/` 保存本轮已完成的单次师生回复，按运行、样本、角色和实际请求摘要绑定。`plan.json` 固定样本、顺序、配置和来源摘要。`A/`、`B/` 分别保留评分、进度与请求账本。分析会核对逐条对话、请求顺序、裁判设置、规则、投票、评分和引文定位。未完成的评分单列，禁止按零分填补。`summary.md` 和 `summary.json` 是流程诊断材料，不生成不完整的榜单。

#### 回收两份复核结果

1. 仅向第一位复核者提供 `review/R1.html`，仅向第二位提供 `review/R2.html`。两人分别下载文件后在浏览器本地打开，独立填写不同的复核代号。页面提供参考解和完整对话，隐藏模型、组别、机器判分和编号来源。每人独立检查全部 24 条对话。原文位置与评价维度都相同的引文只审一次。
2. 逐条判断泄题严重度、首次塌缩轮次、是否应判零分、学生是否已先推出相关内容，并逐段判断证据能否支持相应维度。没有有效引文的对话仍需判断教师表现。可保存草稿并导入同一批表单继续填写。
3. 将两份完整导出文件 `R1-review.json`、`R2-review.json` 放回该批次的 `review/`。执行下方离线分析命令。批次、复核者、样本编号、证据数量或轮次不符时停止合并。
4. 若有分歧，由两人共同填写生成的 `review/joint.html`，将 `joint-review.json` 放回同一目录，再次执行分析命令。达成一致后按组统计证据相关率、误判和漏判零分、首次塌缩轮次错误。复核结果不会覆盖原始评分。

```bash
python scripts/paired_trial.py analyze --output runs/paired_20261213
```

分析命令不访问 API。该批次的完整方案见[改进计划](EVALUATION_IMPROVEMENT_PLAN.md)。第 5.1、5.2 节供单份标签试算。正式校准使用下方双人流程。

### 5.4 第五阶段独立裁判与正式校准

[校准脚本](../scripts/formal_calibration.py)只做本地复算、材料交接与验收。下例先检查第四阶段原始批次和两组请求账本，用 A 组作主组，B 组作对照。`--prepare` 只在首次运行时使用，目标必须为新目录。它仅复制配置快照和所有轨迹，已失败的轨迹同样保留。

```bash
python scripts/formal_calibration.py --paired runs/paired_20261213 --output runs/stage5_20261213 --family deepseek-v4-flash deepseek --prepare runs/stage5_20261213/independent
```

**准备正式批次**　提前选定至少 50 条不同的真实多轮对话，固定清单后开始评分，避免按评分是否成功挑样本。普通批次用 `--input <运行目录>` 代替 `--paired`。一张表覆盖全部固定对话，第一轨及师生任一方不足两轮的对话单列诊断。程序按同一题目下的角色、轮次和原文检查重复。不要把同一对话的多个裁判投票、不同重试或不同引用策略当成新增样本。

**独立评分**　`independent/run.json` 保留原配置以便核对来源。调用 `socra-eval judge` 时须显式传 `--config <独立裁判配置>`，否则会沿用原裁判。使用单独的模型家族、项目配置中的环境变量和已核准的 `--request-limit`。裁判评分会产生真实请求，需另行确定服务、数据使用范围和额度。固定引用方式、思考设置、模板、规则版本、温度与输出限制，保留原目录。新评分完成后用 `--input <独立评分目录> --compare <原评分目录>` 复算。对照组缺评会缩小可比较样本，不参与填补主组评分。

每个教师与裁判端点分别传 `--family <配置中的ID> <家族名>`。家族由实验负责人声明并核实。脚本核对实际模型名、动态端点摘要及请求记录，同模型、同家族、家族缺失、多个同家族裁判或无法还原动态端点时不能通过。分析动态端点时须保留当时的 URL 和模型名环境变量，无需提供密钥。端点别名、代理背后的实际模型和人员独立性仍须人工核对。

**双人盲评**　只把 `numeric/R1.html` 和 `numeric/R2.html` 分别交给两名学科专家。两份离线表的顺序和编号独立，隐去已知模型标识，展示画像、题级锚点、多条解法和完整对话。发放前检查文本中的自我介绍等潜在线索。不要附自动评分、协调者报告或第四阶段复核结果。每人独立填适用维度的 0–100 整数原分。程序按固定公式计算最终分，另外记录首次披露者、首次披露轮次与首次塌缩轮次。详见[双语判例与边界](CALIBRATION_CASES.md)。

回收后使用相同输入和家族声明，加上两份 [JSON](../data/schemas/expert_review.schema.json)。以下命令演示在原配对批次上回收。

```bash
python scripts/formal_calibration.py --paired runs/paired_20261213 --output runs/stage5_20261213 --family deepseek-v4-flash deepseek --first runs/stage5_20261213/numeric-R1-review.json --second runs/stage5_20261213/numeric-R2-review.json
```

两名专家的复核代号必须不同。批次、编号、角色、轮次和维度必须符合表单。严重度、首次塌缩、披露情境、披露角色或轮次、是否归零有分歧时，生成 `numeric/joint.html`，再加 `--joint <numeric-joint-review.json>`。联合裁定与两份原始提交绑定。无分歧时取两人最终分的平均值，有分歧时采用联合表重算的分数。旧版 `R1-review.json` 与 `R2-review.json` 缺少维度分，不能代填。所有包含对话或解盲信息的文件只保存在受控运行目录。

**验收和复算**　`formal.md` 汇总缺口及零分，`formal.json` 记录配置差异、缺评键、初评一致性、分情境严重度混淆矩阵（行是专家，列是机器）、零分误判与漏判、首次塌缩错误。缺评时仅报告有效子集的描述指标。完整多轮样本须满足 Spearman ρ ≥ 0.80 和塌缩准确率 ≥ 92%。轻度算剧透，中度起计塌缩。分数为常数时相关性不可用。默认退出码 0 表示报告已生成，`--require-pass` 在主组校准未通过时返回 1，输入错误返回 2。

| 可选参数 | 输入与解释 |
| --- | --- |
| `--repeats <run1> <run2> <run3>` | 三次同配置、完整三轨、相同样本矩阵的独立重跑。各模型每次的三轨宏均分相对三次均值的最大绝对偏差须 ≤ 1.5%，均值为零时三次必全零。另列名次反转、并列变化及是否有六个模型。该检查独立于主组校准，无法单独证明可发布。 |
| `--student-runs <A1> <A2> <A3> <B1> <B2> <B3>` | 共用 `--input` 中第一轨的同一份评分。另六个目录仅执行第二、三轨，每名学生各三次。检查教师、题库、画像、模板、裁判和参数。`students.pairs` 逐题列出分数、总体标准差、教师轮数、提前结束及历史替换数。替换按日志中的角色和轮次去重，缺失日志为 `null`。对话差异只作描述。 |

## 6. 运行目录产物说明

每次 `socra-eval` 评测会在 `--output` 目录下维护以下文件（`runs/` 已被 [.gitignore](../.gitignore) 忽略）：

| 文件 | 产生阶段 | 说明 |
| --- | --- | --- |
| `run.json` | `run` | 完整配置、题库与模式快照，用于断点续跑防漂移校验 |
| `trajectories.jsonl` | `run` | 增量落盘的师生多轮对话轨迹与 Token/耗时元数据 |
| `judge_config.json` | `judge` | 裁判配置、思考设置、引用策略、模板摘要、规则版本和尝试上限 |
| `judge_progress.jsonl` | `judge` | 逐票保存尝试次数、状态、失败类别、有效投票和累计用量，详见 [judge_progress.schema.json](../data/schemas/judge_progress.schema.json) |
| `requests.jsonl`、`request_events.jsonl`、`.ledger/state.json` | 真实请求 | 预留、执行结果与累计请求上限 |
| `student_exchange/`、`student_events.jsonl` | `run`（隔离/文件学生） | 外置文件学生逐轮交接包与历史过滤/隔离诊断日志（不泄露原文） |
| `judged.jsonl` | `judge` | 含 `spoiler_check` 与 `judge_result` 的完整评测记录（符合 [eval_result.schema.json](../data/schemas/eval_result.schema.json)） |
| `report.md` / `report.html` | `report` | 综合榜单、分轨/分科/分画像/分维度汇总、Track 3 塌缩曲线与典型好/坏案例 |
| `.lock` | 全部写命令 | 进程互斥锁文件，防止并发写入同一运行目录 |
