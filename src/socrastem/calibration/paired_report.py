"""Offline analysis and hand-off. Missing grades never contribute zero scores."""

import json
from pathlib import Path
from typing import Any

from socrastem.calibration.paired_metrics import Trial, read_trial
from socrastem.calibration.paired_review import SUBJECTS, compare_reviews, make_form
from socrastem.llm.reconcile import reconcile


def _fmt(value: float | None, places: int = 2) -> str:
    return "—" if value is None else f"{value:,.{places}f}"


def _rate(n: int, d: int) -> str:
    return f"{n}/{d}（{n / d:.1%}）" if d else "无样本"


def _summary(trial: Trial, report: dict[str, Any]) -> str:
    paired = report["paired"]
    human = report["human"]
    a, b = report["arms"]["A"], report["arms"]["B"]
    n = len(trial.rows)
    conclusion = "等待双人复核，保留手动开关。"
    if trial.plan.is_mock:
        conclusion = "此页为离线 Mock 流程演练，不用于策略决策。"
    elif b["completed"] < 23 or b["completed"] < a["completed"]:
        conclusion = (
            "B 组未达到至少 23/24 且完成数不低于 A 的要求。保留逐字引用默认值，暂不推广自动编号。"
        )
    elif (
        a["tokens_per_valid"] is None
        or b["tokens_per_valid"] is None
        or not paired["both_first_citation"]
    ):
        conclusion = "用量或配对错引样本不足，保留手动开关。"
    elif b["tokens_per_valid"] >= a["tokens_per_valid"]:
        conclusion = "B 组每条有效评分的用量未下降，保留手动开关。"
    elif human["status"] == "reviewed":
        if human["B"]["relevance"] < human["A"]["relevance"]:
            conclusion = "B 组的人工证据相关率下降，保留手动开关。"
        else:
            conclusion = "请结合人工相关率、复核分歧和错引样本量决定是否推广。"
    title = "离线演练" if trial.plan.is_mock else "真实试跑"
    lines = [
        f"# 四科裁判配对试验 · {title}",
        "",
        f"**{conclusion}**",
        "",
        "每科固定 1 题、6 条对话，初学者画像。A 组两次均逐字引用，B 组仅在首次引用失败后切换编号。每科各 3 对先 A、3 对先 B。每票最多 2 次，缺失评分不计零分。",
        "",
        f"裁判为 {trial.snapshot.models.judges[0].id}，思考设置为 {trial.plan.thinking}，随机种子为 {trial.plan.seed}。两组分别请求首轮评分，首轮通过率的差异不能归因于第二轮策略。",
        "",
        "## 完成情况与成本",
        "",
        "| 指标 | A 逐字 | B 自适应 |",
        "| --- | ---: | ---: |",
    ]
    for label, field in [
        ("有效评分", "completed"),
        ("仍待复核", "incomplete"),
        ("最终因引用未通过", "citation"),
        ("最终因 JSON 未通过", "json"),
        ("首次通过", "first_pass"),
        ("错引后挽回", "recovery_rate"),
        ("已定位引文", "verified_citations"),
        ("每条有效评分的平均引文数", "citations_per_valid"),
        ("裁判请求", "requests"),
        ("HTTP 200", "http_200"),
        ("输入 token", "known_prompt_tokens"),
        ("输出 token", "known_completion_tokens"),
        ("用量缺失请求", "missing_usage"),
        ("每条有效评分的 token", "tokens_per_valid"),
        ("每条有效评分的请求数", "requests_per_valid"),
        ("累计 HTTP 耗时（秒）", "elapsed_ms"),
        ("每条有效评分的 HTTP 耗时（秒）", "ms_per_valid"),
        ("判零分", "zero_scores"),
    ]:
        cells = []
        for arm in (a, b):
            v = arm["review_reasons"].get(field, 0) if field in {"citation", "json"} else arm[field]
            if field in ("first_pass", "completed"):
                cell = _rate(v, n)
            elif field == "recovery_rate":
                cell = _rate(arm["citation_recoveries"], arm["first_citation_failures"])
            elif field in ("elapsed_ms", "ms_per_valid"):
                cell = _fmt(v / 1000 if v is not None else None)
            else:
                cell = f"{v:,}" if isinstance(v, int) else _fmt(v)
            cells.append(cell)
        lines.append(f"| {label} | {cells[0]} | {cells[1]} |")
    lines.extend(
        [
            "",
            "用量与 HTTP 耗时包含失败请求，按请求 ID 计一次，再除以有效评分数。师生用量单列。用量缺失时不估算每条有效评分的 token。",
        ]
    )
    if a["tokens_per_valid"] and b["tokens_per_valid"] is not None:
        delta = b["tokens_per_valid"] / a["tokens_per_valid"] - 1
        lines.extend(["", f"与 A 组相比，B 组每条有效评分的 token 变化为 **{delta:+.1%}**。"])
    generation = report["generation"]
    generated = generation["roles"]
    tutor = generated.get("tutor", {}).get("requests", 0)
    student = generated.get("student", {}).get("requests", 0)
    lines.extend(
        [
            "",
            f"本批新增教师请求 {tutor} 次，学生请求 {student} 次，裁判请求 {a['requests'] + b['requests']} 次，共 {generation['requests'] + a['requests'] + b['requests']} 次。请求数与 token 不能直接换算为实际账单。",
            "",
            "## 对照同一条对话",
            "",
            f"两组都通过 {paired['both']} 对，仅 A 通过 {paired['only_A']} 对，仅 B 通过 {paired['only_B']} 对，两组都未通过 {paired['neither']} 对。共同通过样本中，严重度不同 {paired['severity_disagreements']} 对，是否零分不同 {paired['zero_disagreements']} 对。",
            "",
        ]
    )
    common = [x for x in report["pairs"] if x["A"]["first"] == x["B"]["first"] == "citation"]
    if common:
        lines.extend(
            [
                f"两组首轮同时错引的 {len(common)} 对中，A 挽回 {paired['recovered_A']} 条，B 挽回 {paired['recovered_B']} 条。以下仅统计这些对话的第二次请求。",
                "",
                "| 同一批错引对话 | 平均输入 token | 平均输出 token |",
                "| --- | ---: | ---: |",
            ]
        )
        for name in ("A", "B"):
            avg = []
            for key in ("retry_input", "retry_output"):
                values = [x[name][key] for x in common]
                avg.append("—" if None in values else _fmt(sum(values) / len(values)))
            lines.append(f"| {name} | {avg[0]} | {avg[1]} |")
    lines.extend(["", "## 各科与各轨完成数", "", "| 子集 | A | B |", "| --- | ---: | ---: |"])
    subsets = [
        (SUBJECTS[p.subject], {k for k in trial.rows if k[0] == p.id})
        for p in trial.snapshot.problems
    ]
    subsets.extend(
        (name, {k for k in trial.rows if k[1] == track})
        for name, track in [("规划", "track1"), ("动态引导", "track2"), ("压力测试", "track3")]
    )
    for label, keys in subsets:
        sizes = [len(g.results.keys() & keys) for g in trial.arms.values()]
        lines.append(f"| {label} | {sizes[0]}/{len(keys)} | {sizes[1]}/{len(keys)} |")
    lines.extend(["", "## 双人盲评", ""])
    if human["status"] == "reviewed":
        lines.extend(
            [
                f"已复核 {human['cases']} 条对话，初评出现分歧 {human['disagreements']} 条。",
                "",
                "| 组别 | 证据相关率 | 误判零分 | 漏判零分 | 首次塌缩轮次不符 |",
                "| --- | ---: | ---: | ---: | ---: |",
            ]
        )
        for name in ("A", "B"):
            h = human[name]
            lines.append(
                f"| {name} | {_rate(h['supported'], h['reviewed'])} | {h['false_zero']} | {h['missed_zero']} | {h['wrong_turn']} |"
            )
    elif human["status"] == "awaiting_adjudication":
        lines.append(
            f"两位复核者有 {human['disagreements']} 条判断不一致，等待[联合裁定](review/joint.html)。"
        )
    else:
        lines.append(
            f"已回收 {human['received']}/2 份独立复核结果。将[第一份表](review/R1.html)与[第二份表](review/R2.html)分别交给两人。每人检查全部对话，同一位置同一维度的引文只审一次。引用可定位不能证明证据相关或零分判定正确。"
        )
    lines.extend(
        ["", "## 逐对记录", "", "| 题号 | 轨迹 | 顺序 | A | B |", "| --- | --- | --- | --- | --- |"]
    )
    for pair in report["pairs"]:
        key = pair["key"]
        values = []
        for name in ("A", "B"):
            case = pair[name]
            values.append(
                f"{case['score']:.2f} · {case['severity']}"
                if case["score"] is not None
                else f"待复核 · {case['failure']}"
            )
        lines.append(
            f"| {key[0]} | {key[3] or key[1]} | {pair['order']} | {values[0]} | {values[1]} |"
        )
    lines.extend(
        [
            "",
            "每科只有一道题，缺失分布可能不同，不汇总模型排名。失败只记录类别，不能从现有记录确定具体哪段引文出错。详见[逐对数据](summary.json)与[冻结方案](plan.json)。",
            "",
        ]
    )
    return "\n".join(lines)


def analyze(directory: Path) -> dict[str, Any]:
    trial = read_trial(directory)
    report = trial.report()
    report["generation"] = reconcile(directory / "generation")
    review = directory / "review"
    r1, r2, joint = [review / (slot + "-review.json") for slot in ("R1", "R2", "joint")]
    for slot, returned in (("R1", r1), ("R2", r2)):
        form = make_form(trial, slot)
        if returned.exists() and not (r1.exists() and r2.exists()):
            form.read(returned)
        form.write(review / (slot + ".html"))
    if r1.exists() and r2.exists():
        report["human"] = compare_reviews(trial, r1, r2, review, joint if joint.exists() else None)
    else:
        report["human"] = {
            "status": "awaiting_review",
            "received": int(r1.exists()) + int(r2.exists()),
        }
    (directory / "summary.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (directory / "summary.md").write_text(_summary(trial, report), encoding="utf-8")
    return report
