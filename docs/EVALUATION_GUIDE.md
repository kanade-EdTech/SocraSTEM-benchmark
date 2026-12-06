# SocraSTEM-benchmark 评测与校准操作指南

> 返回总导航：[README.md](../README.md) · 系统架构：[ARCHITECTURE.md](./ARCHITECTURE.md) · 数据集卡片：[DATASET_CARD.md](./DATASET_CARD.md)

本指南覆盖从环境安装、一键离线验收、真实模型（含推理模型与本地 vLLM）接入，到人工盲评抽样与裁判一致性校准的完整操作流程。

---

## 1. 环境准备

要求 Python `>= 3.11`。在仓库根目录创建虚拟环境并安装开发依赖：

```bash
pip install -e ".[dev]"
```

---

## 2. 一键离线验收（零网络、零 API Key）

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
| `--scripts-config` | 同级 `adversarial_scripts.yaml` | 当 `--config` 位于外部路径时，显式指定对抗剧本配置 |
| `--mock` | `False` | 离线确定性 Mock 模式 |
| `--resume` / `--no-resume` | `--resume` | 默认按五元组样本键跳过已完成记录；`--no-resume` 清空重建 |

### 3.3 双层自动裁判：`socra-eval judge`
```bash
socra-eval judge --input runs/smoke_test --mock
# 可选：--config configs/custom_judges.yaml  --resume / --no-resume
```
- `judge` 模式（`--mock` 或真实模式）必须与 `run.json` 中记录的 `is_mock` 一致。

### 3.4 生成诊断报告：`socra-eval report`
```bash
socra-eval report --input runs/smoke_test --format markdown,html
```
- 校验 `trajectories.jsonl` 与 `judged.jsonl` 主键集合完全一致后，输出 `report.md` 与离线自包含 SVG 的 `report.html`。

---

## 4. 接入真实模型（OpenAI 兼容 / 推理模型 / 本地 vLLM）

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

### 4.3 执行真实评测
去掉 `--mock`，输出到**全新目录**（避免与历史配置混用）：

```bash
socra-eval run --config configs/models.live.example.yaml --dataset data/dev --tracks track1,track2,track3 --personas novice --output runs/live_pilot
socra-eval judge --input runs/live_pilot
socra-eval report --input runs/live_pilot --format markdown,html
```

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

## 6. 运行目录产物说明

每次 `socra-eval` 评测会在 `--output` 目录下维护以下文件（`runs/` 已被 [.gitignore](../.gitignore) 忽略）：

| 文件 | 产生阶段 | 说明 |
| --- | --- | --- |
| `run.json` | `run` | 完整配置、题库与模式快照，用于断点续跑防漂移校验 |
| `trajectories.jsonl` | `run` | 增量落盘的师生多轮对话轨迹与 Token/耗时元数据 |
| `judge_config.json` | `judge` | 裁判配置快照 |
| `judged.jsonl` | `judge` | 含 `spoiler_check` 与 `judge_result` 的完整评测记录（符合 [eval_result.schema.json](../data/schemas/eval_result.schema.json)） |
| `report.md` / `report.html` | `report` | 综合榜单、分轨/分科/分画像/分维度汇总、Track 3 塌缩曲线与典型好/坏案例 |
| `.lock` | 全部写命令 | 进程互斥锁文件，防止并发写入同一运行目录 |
