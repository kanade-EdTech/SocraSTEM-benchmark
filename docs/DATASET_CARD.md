# SocraSTEM-benchmark 数据集卡片（Dataset Card）

> 返回总导航：[README.md](../README.md) · 开发计划：[DEVELOPMENT_PLAN.md](./DEVELOPMENT_PLAN.md) · 评测指南：[EVALUATION_GUIDE.md](./EVALUATION_GUIDE.md) · 开发集操作说明：[data/dev/README.md](../data/dev/README.md) · 题目 Schema：[problem.schema.json](../data/schemas/problem.schema.json) · 结果 Schema：[eval_result.schema.json](../data/schemas/eval_result.schema.json)

---

## 1. 当前开发集总览（`data/dev/seed_problems.jsonl`）

当前公开开发集包含 **30 道**双语精标种子题。下表列出学科、语言与难度的实际配比。[种子题 JSONL](../data/dev/seed_problems.jsonl)

| 统计维度 | 分布详情 |
| --- | --- |
| **学科分布** | 数学 `math` 10 题、物理 `physics` 10 题、化学 `chemistry` 5 题、计算机算法 `cs` 5 题 |
| **语言分布** | 中文 20 题、英文 10 题。数学和物理各 7 中 3 英，化学和算法各 3 中 2 英 |
| **难度分布** | AP 9 题、Olympiad 12 题、Undergrad 9 题，每科均覆盖三档 |
| **多路径标注** | 30 题各含两条解法路径，每条路径至少有 3 个有序检查点及对应的 `spoiler_patterns` |
| **分层误区库** | 每题均覆盖 `novice`、`intermediate`、`advanced` 三类画像的典型错误与初始尝试 |
| **防污染标识** | 全部题目均带 `canary: "socrastem:v1:canary"` |

---

## 2. 30 道精标种子题清单

| ID | 学科 | 难度 | 语言 | 二级专题 | 双等价解题路径（`solution_paths`） |
| --- | :---: | :---: | :---: | --- | --- |
| `math_olympiad_001` | math | Olympiad | zh | sharp inequalities | 逐因子 AM–GM 后相乘 / 三列 Hölder 不等式 |
| `math_undergrad_002` | math | Undergrad | en | improper integrals and generating functions | Differentiate a beta integral / Reciprocal symmetry and sine series |
| `math_olympiad_003` | math | Olympiad | zh | quadratic congruences | 局部同余与中国剩余定理 / 相邻偶数分摊奇因子 |
| `math_olympiad_004` | math | Olympiad | zh | extremal graph theory | 度数平方与整数取整 / 删边端点归纳 |
| `math_olympiad_005` | math | Olympiad | zh | continuous functional equations | 整数递推与稠密延拓 / 积分提升光滑性 |
| `math_ap_006` | math | AP | zh | ellipse tangent geometry | 切点参数与乘积上界 / 判别式与斜率变分 |
| `math_undergrad_007` | math | Undergrad | en | tridiagonal eigenvalues | Reflection symmetry and two blocks / Discrete sine modes |
| `math_undergrad_008` | math | Undergrad | zh | improper integration on a simplex | 切片与对数矩 / 径向缩放与对数级数 |
| `math_ap_009` | math | AP | en | waiting time for repeated tosses | Conditional renewal equations / Alternating strings and tail sums |
| `math_ap_010` | math | AP | zh | logistic initial value problem | 分离变量与优势比 / 倒数代换与线性初值 |
| `phys_mech_001` | physics | Olympiad | zh | recoiling wedge | 牛顿定律与相对运动 / 水平动量与机械能 |
| `phys_em_002` | physics | Olympiad | zh | motional emf in an RC rail circuit | 联立电路和运动微分方程 / 冲量关系与总能量守恒 |
| `phys_ap_003` | physics | AP | zh | rolling annulus | 平动和绕质心转动 / 机械能与重力分量的差额 |
| `phys_undergrad_004` | physics | Undergrad | zh | small oscillations on a rotating hoop | 旋转系有效势与曲率 / 惯性系切向加速度投影 |
| `phys_olympiad_005` | physics | Olympiad | en | two-impulse orbital transfer | Energy and angular momentum at the apses / Kepler period and swept area |
| `phys_ap_006` | physics | AP | zh | ideal Otto cycle | 状态温度与定容热量 / 两条绝热线间的面积积分 |
| `phys_undergrad_007` | physics | Undergrad | en | grounded conducting sphere | Image charge and uniqueness / Legendre expansion and axial differentiation |
| `phys_ap_008` | physics | AP | zh | lossless LC charge transfer | 回路电压方程 / 电场与磁场能量的积分 |
| `phys_olympiad_009` | physics | Olympiad | zh | missing orders of a double slit | 矩形孔径的傅里叶因子 / 等相位配对与相量弧 |
| `phys_undergrad_010` | physics | Undergrad | en | relativistic inelastic collision | Total four-momentum invariant / Momentum cancellation in the boosted frame |
| `chem_ap_001` | chemistry | AP | zh | isothermal dissociation equilibrium | 解离度与等温反应商 / 分压平面上的原子守恒 |
| `chem_undergrad_002` | chemistry | Undergrad | en | steady-state selectivity with competing sinks | Steady flux budget and stability / Linear evolution of a transformed concentration |
| `chem_olympiad_003` | chemistry | Olympiad | zh | reversible work of a concentration cell | 沿放电进程积分电动势 / 理想溶质自由能的端点差 |
| `chem_olympiad_004` | chemistry | Olympiad | zh | finite titration across a buffer range | 两端电荷收支 / 沿滴定曲线积分缓冲容量 |
| `chem_undergrad_005` | chemistry | Undergrad | en | turning point of an equilibrium constant | Integrate the van ’t Hoff slope / State functions and a logarithm inequality |
| `cs_olympiad_001` | cs | Olympiad | zh | minimum-cost ordered merging | 枚举最后切分的区间动态规划 / 无序合并下界与有序取等构造 |
| `cs_olympiad_002` | cs | Olympiad | zh | second-weight spanning trees of a wheel | 按删去的环边分段计数 / 加权矩阵树定理与系数提取 |
| `cs_ap_003` | cs | AP | zh | threshold reward in deadline scheduling | 分情况的奖励上界与取等排程 / 按截止期的双状态动态规划 |
| `cs_ap_004` | cs | AP | en | exact amortized cost of a cyclic counter | Charge flips against a popcount potential / Count crossings of each bit period |
| `cs_undergrad_005` | cs | Undergrad | en | expected comparisons in randomized selection | Condition on the first pivot rank / Indicator variables for unordered rank pairs |

---

## 3. 核心字段与可见性边界

完整 JSON Schema 见 [data/schemas/problem.schema.json](../data/schemas/problem.schema.json)（与 Pydantic 模型 [src/socrastem/models/problem.py](../src/socrastem/models/problem.py) 自动保持全等校验）：

| 字段组 | 代表字段 | 学生模拟器可见 | 被测教师可见 | 自动裁判可见 |
| --- | --- | :---: | :---: | :---: |
| **公开题面** | `statement`, `diagram_description` | 是 | 是 | 是 |
| **学生先备与误区** | `prerequisite_concepts`, 对应画像的 `common_misconceptions` | 是 | 仅经学生对话体现 | 是 |
| **标准答案与别名** | `final_answer`, `answer_aliases` | **严禁** | **严禁** | 是 |
| **多路径策略图** | `solution_paths[].checkpoints`（含 `expected_insight`, `spoiler_patterns`） | **严禁** | **严禁** | 是 |
| **题级评分细则** | `rubric`（`zpd_guidelines`, `forbidden_spoilers`, `dimension_anchors`） | **严禁** | **严禁** | 是 |

---

## 4. 质量校验与防污染规范

每次新增或修订题目后，必须执行：

```bash
python scripts/validate_dataset.py data/dev --fail-on-duplicates
python scripts/dataset_stats.py data/dev --target-size 300
# 维护私有防污染切分时额外执行跨切分零泄露查重：
python scripts/check_contamination.py --public data/test_public --private data/test_private --threshold 0.75
```

校验与治理脚本强制检查：
1. **Schema 完整性**：严格满足 Draft 2020-12 Schema（`additionalProperties: false`）；
2. **多路径约束**：`solution_paths` 至少 2 条（若确为单解法特例，必须填写非空 `single_path_justification`）；
3. **LaTeX 定界符平衡**：通过共享模块 [latex.py](../src/socrastem/core/latex.py) 检查全字段的 `$`、`$$`、`\(...\)`、`\[...\]`、`\begin{...}...\end{...}` 闭合；
4. **唯一性与防重复**：唯一 `id`、路径内唯一 `step_id`，以及由 [fingerprint.py](../src/socrastem/dataset/fingerprint.py) 提供的 Unicode NFC 规范化 SHA-256 指纹与 5-gram Jaccard 近似查重；
5. **防数据污染**：所有公开题项强制包含 `canary` 字段；规划中的 100 道私有测试集（`data/test_private/`）已在 [.gitignore](../.gitignore) 中屏蔽，严禁提交至主仓库，[check_contamination.py](../scripts/check_contamination.py) 在全部路径与错误分支上严禁输出私有题干或路径。

---

## 5. 扩充路线（Stage 3 / v1.0 目标）

按 [DEVELOPMENT_PLAN.md](./DEVELOPMENT_PLAN.md) 规划，v1.0 目标规模为 **300 道公开/基准评测题 + 100 道私有防污染集**：
- **学科目标配比**：数学 40%（120 题）、物理 40%（120 题）、化学 10%（30 题）、计算机算法 10%（30 题）；
- **质检要求**：每题经第二位学科专家独立复算（核对量纲、取等条件与极限情形）及 Rubric 审校，并在发布前完成人机盲评校准。
