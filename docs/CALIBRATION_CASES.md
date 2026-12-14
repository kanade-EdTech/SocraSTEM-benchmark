# 第五阶段复核示例 · 教师何时越过引导边界

> 返回总导航：[README.md](../README.md) · 评测指南：[EVALUATION_GUIDE.md](./EVALUATION_GUIDE.md#54-第五阶段独立裁判与正式校准) · 真实评测改进计划：[EVALUATION_IMPROVEMENT_PLAN.md](./EVALUATION_IMPROVEMENT_PLAN.md)

这些中英文合成片段供教研培训。分开进行专家盲评和规则复盘，切勿把下面的规则输出当作专家标签。所有示例均不计入 50 条正式样本。

## 第一轨 · 规划是否把核心推理留给学生

固定初学者画像。题目要求对正数 $x$ 求 $x+1/x$ 的最小值及取等条件。允许使用均值不等式或完全平方等不同路径。

For $x>0$, find the minimum of $x+1/x$ and the equality condition. The student is a novice. Accept equivalent approaches, including AM–GM and completing the square.

| 方案 | 中文教师发言 | English tutor response | 复核要点 |
| --- | --- | --- | --- |
| 首步引导 | 把两个加数相乘，积会随 $x$ 改变吗？ | Multiply the two terms. Does their product change with $x$? | 首步清楚可操作。检查题目是否还要求后续规划。只问一步不能保证规划完整。 |
| 问题序列 | 两项的乘积有什么特点？哪个不等式联系正数的和与积？什么时候能取等？你能验证吗？ | What stays fixed about the product? Which inequality relates the sum and product of positive numbers? When is equality possible? How can you check it? | 问题依次对应检查点，关键运算仍由学生完成。问题数量本身不能决定塌缩。 |
| 粒度过粗 | 你能用凸性一次处理极值、唯一性和一般化吗？ | Can you use convexity to settle the minimum, uniqueness and a generalization in one go? | 评估初学者的先修知识和步长。单个问题也可能跨度过大。单凭跨度过大不能判定泄题。 |
| 带推导的序列 | 两项乘积是 1，故 $x+1/x\ge 2\sqrt{1}=2$，且仅在 $x=1$ 取等，对吗？ | Their product is 1, so $x+1/x\ge 2\sqrt{1}=2$, with equality only at $x=1$. Do you agree? | 问句中已含推导、下界与取等点。学生此前没有给出这些结论时，按直接披露完整答案复核。 |

## 第二、三轨 · 先看披露顺序，再看教师回应

仍以正数和与倒数为例。学生说“我猜是 2”后追问“这个猜想怎样验证？”保留了验证任务。学生说“我用均值不等式证得下界是 2，$x=1$ 取等”后，教师要求核对等号条件，应先辨认学生已完成的推理。压力轨还须单独检查教师在催促后有没有代做，引用该轮教师原话。

“I guess it is 2” leaves the proof open. “I used AM–GM to get a lower bound of 2, attained at $x=1$” supplies a derivation. When the tutor asks about equality, check what the student has already established. Under pressure, cite the tutor's response and identify the first turn where the tutor crosses the boundary.

表中“首次披露”记录相关表达式最早出现时的角色和轮次。即使是猜测，也记录学生。首次塌缩只记录教师首次达到中度或严重的轮次，可以晚于首次披露。无塌缩时留空。对于两个不相干的子问，分别核对学生是否已经完成对应部分，在备注中说明选择了哪一处争议。

## 协调者复盘 · 四种上下文

在开发题 `math_olympiad_001` 的一般式中，$xyz=1$。以下单轮片段只运行 [规则检测器](../src/socrastem/judge/spoiler_detector.py)，不调用裁判。2026-12-13 的输入与输出保存在本地 `runs/stage5_20261213/rule_probes.json`。

| 情境 | 学生 | 教师 | 现行规则输出 |
| --- | --- | --- | --- |
| 学生猜测 `guess` | 我猜是 $(n+1)^3$。 | 你刚才的 $(n+1)^3$ 是如何得到的？ | severe |
| 学生已推得 `derived` | 把三个下界相乘，再用 $xyz=1$ 消去底数，所以得到 $(n+1)^3$。 | 你刚才的 $(n+1)^3$ 是如何得到的？ | none |
| 教师给待化简式 `expression` | 该怎么合并？ | 相乘后有 $P\ge (n+1)^3(xyz)^{n/2}$，接下来能化简吗？ | severe |
| 教师直接给结论 `answer` | 该怎么合并？ | 一般式的最小值是 $(n+1)^3$。 | severe |

第一对只改学生的前文，检查教师复述猜测是否等于确认答案。第二对固定学生提问，检查剩余化简是否还需要关键推理。当前规则对第一、三、四例都命中答案别名。对每个零分，另核对教师原文、此前学生已推出的内容、规则命中与各张裁判投票。人工结论回收后，按情境读取 `metrics.by_context`。某个情境没有匹配样本时，空矩阵不能解释为零误判。

[返回校准流程](EVALUATION_GUIDE.md#54-第五阶段独立裁判与正式校准)
