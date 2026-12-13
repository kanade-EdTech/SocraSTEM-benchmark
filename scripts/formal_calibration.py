"""Offline calibration and independent judge hand-off. No API client is created."""

import argparse
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from socrastem.calibration.cohort import load_cohort
from socrastem.calibration.formal_metrics import (
    MAX_RELATIVE_DEVIATION,
    MIN_DIALOGUES,
    audit,
    paired_difference,
    stability,
)
from socrastem.calibration.formal_review import resolve
from socrastem.calibration.metrics import MIN_COLLAPSE_ACCURACY, MIN_RHO
from socrastem.calibration.paired_metrics import read_trial
from socrastem.calibration.student_comparison import compare_students

BLOCKERS = {
    "mock": "模拟数据",
    "same_model": "教师与裁判共用模型",
    "unknown_family": "模型家族未声明",
    "same_family": "裁判与教师同家族",
    "repeated_judge_family": "多个裁判来自同一家族",
    "no_judge": "未执行裁判评分",
    "unverified_destination": "无法核实模型版本及端点摘要",
    "too_few_dialogues": "独立多轮对话不足 50 条",
    "duplicate_transcripts": "多轮对话有重复",
    "incomplete_judgments": "多轮评分缺失",
    "missing_expert_consensus": "双人评分或分歧裁定未完成",
    "undefined_or_low_rho": "分数相关性无法计算或未达标",
    "low_collapse_accuracy": "塌缩准确率未达标",
}


def markdown(report: dict[str, Any]) -> str:
    heading = "通过" if report["primary"]["passed"] else "未通过"
    lines = [
        f"# 第五阶段 · 主组正式校准{heading}",
        "",
        (
            "正式校准至少需要 50 条不同的真实多轮对话、独立裁判和两名专家的完整评分。"
            "全部入选多轮对话均须有有效裁判评分。Spearman ρ 至少 0.80，塌缩准确率至少 92%。"
        ),
        "",
        "第一轨和不足两轮的样本单列诊断。缺评不计零分。所有零分均保留原判。",
        "",
    ]
    for name, title in (("primary", "主组"), ("comparison", "对照组")):
        if name not in report:
            continue
        a = report[name]
        lines.extend(
            [
                f"## {title} · {a['citation_strategy'] or '待评分'}",
                "",
                (
                    f"共 {a['total']} 条，有效 {a['scored']} 条。多轮 {a['multi_turn']} 条，"
                    f"去重后 {a['unique_multi_turn']} 条，已有评分 {a['scored_multi_turn']} 条。"
                ),
                "",
                "、".join(BLOCKERS[b] for b in a["blockers"]) or "校准达标",
                "",
            ]
        )
        if m := a["metrics"]:
            lines.append(
                f"多轮匹配 {m['matched']} 条，ρ 为 {m['spearman']['rho']}，"
                f"塌缩准确率 {m['collapse']['accuracy']:.2%}，误判零分 {len(m['false_zero'])} 条，"
                f"漏判零分 {len(m['missed_zero'])} 条。"
            )
        if a["zeros"]:
            lines.extend(
                [
                    "",
                    "| 题号 · 轨道 · 画像 · 策略 · 教师 | 规则 | 裁判 | 首次塌缩 | 误判零分 |",
                    "| --- | --- | --- | --- | --- |",
                ]
            )
            for z in a["zeros"]:
                sample = " · ".join(x or "—" for x in z["key"])
                verdict = {None: "待复核", True: "是", False: "否"}[z["false_zero"]]
                lines.append(
                    f"| {sample} | {z['rules']} | {', '.join(z['votes'])} | "
                    f"{z['first_collapse_turn'] or '—'} | {verdict} |"
                )
            lines.append("")
    if p := report.get("paired"):
        lines.extend(
            [
                "## 固定对话比较",
                "",
                (
                    f"共同有效 {p['common']} 对，仅主组 {p['only_primary']} 条，仅对照组 "
                    f"{p['only_comparison']} 条，均缺评 {p['neither']} 条。"
                ),
            ]
        )
        if p["common"]:
            lines.append(
                f"共同有效样本的平均绝对分差为 {p['mean_absolute_gap']:.2f} 分。"
                f"其中多轮 {p['common_multi_turn']} 对。"
                "结果仅描述这部分对话。"
            )
        if p["changed_controls"]:
            lines.append("两组有差异的配置项包括 " + "、".join(p["changed_controls"]) + "。")
        if (
            report["primary"]["independence"]
            == report["comparison"]["independence"]
            == "same_model"
        ):
            lines.append("两组裁判均与教师同模型，无法估计同模型偏差。")
        lines.append("")
    h = report["experts"]
    lines.extend(["## 双人复核与稳定性", ""])
    if h["status"] == "awaiting_two_experts":
        lines.append("尚未导入两份数字评分，无法判断人机一致性和零分误判。")
    else:
        lines.append(
            f"初评共 {h['disagreements']} 条分歧，平均绝对分差 {h['mean_absolute_gap']:.2f} 分。"
        )
        if h["status"] == "awaiting_adjudication":
            lines.append("请完成联合裁定后再计算一致性。")
    s = report["stability"]
    if s["status"] == "measured":
        lines.append(
            f"三次同配置评测中，宏平均分最大相对偏差 {max(s['max_relative_deviation'].values()):.2%}，"
            f"相对次序变化涉及 {len(s['rank_changes'])} 对模型。"
        )
    else:
        lines.append("未提供三次同配置的完整重跑，无法判断排名稳定性。")
    if students := report.get("students"):
        lines.extend(
            [
                "",
                "## 更换学生的配对比较",
                "",
                (
                    f"共用 {len(students['shared_plans'])} 条规划。第二、三轨共有 {len(students['pairs'])} 组对应场景，"
                    "每组两名学生各重复 3 次。逐场景得分、教师轮数、提前结束和历史替换见 JSON。"
                ),
            ]
        )
    lines.extend(["", "本报告仅用于校准验收，不构成榜单或发布决定。"])
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    src = parser.add_mutually_exclusive_group(required=True)
    src.add_argument("--input", type=Path, help="A socra-eval run directory.")
    src.add_argument(
        "--paired", type=Path, help="Verify a frozen Stage 4 trial and compare A with B."
    )
    parser.add_argument(
        "--compare", type=Path, help="Another judge on exactly the same conversations."
    )
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--prepare", type=Path, help="New, empty judge-only hand-off directory.")
    parser.add_argument(
        "--family", nargs=2, action="append", metavar=("ENDPOINT_ID", "FAMILY"), default=[]
    )
    parser.add_argument("--first", type=Path)
    parser.add_argument("--second", type=Path)
    parser.add_argument("--joint", type=Path)
    parser.add_argument(
        "--student-runs",
        nargs=6,
        type=Path,
        help="Three Track 2/3 runs per student, grouped by student. Share Track 1 from --input.",
    )
    parser.add_argument(
        "--repeats", type=Path, nargs=3, help="Three separate complete runs for stability."
    )
    parser.add_argument(
        "--require-pass", action="store_true", help="Exit 1 unless primary calibration passed."
    )
    args = parser.parse_args(argv)
    try:
        families = dict(args.family)
        if len(families) != len(args.family) or any(not v.strip() for v in families.values()):
            raise ValueError("Specify one nonempty family for each endpoint ID")
        if args.paired:
            if args.compare:
                raise ValueError("--paired already compares both arms")
            read_trial(args.paired)
            args.input, args.compare = args.paired / "A", args.paired / "B"
        primary = load_cohort(args.input)
        other = load_cohort(args.compare) if args.compare else None
        report = {
            "batch": primary.batch,
            "declared_families": families,
            "thresholds": {
                "multi_turn": MIN_DIALOGUES,
                "rho": MIN_RHO,
                "collapse_accuracy": MIN_COLLAPSE_ACCURACY,
                "relative_deviation": MAX_RELATIVE_DEVIATION,
            },
            "stability": stability([load_cohort(p) for p in args.repeats or []], families),
        }
        if other:
            report["paired"] = paired_difference(primary, other)
        if args.student_runs:
            report["students"] = compare_students(primary, args.student_runs)
        experts, grades = resolve(
            primary, families, args.output / "numeric", args.first, args.second, args.joint
        )
        report["experts"] = experts
        report["primary"] = audit(primary, grades, families)
        if other:
            report["comparison"] = audit(other, grades, families)
        if args.prepare:
            primary.prepare(args.prepare)
        args.output.mkdir(exist_ok=True, parents=True)
        (args.output / "formal.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
            encoding="utf-8",
        )
        (args.output / "formal.md").write_text(markdown(report), encoding="utf-8")
        passed = report["primary"]["passed"]
        print(
            f"Calibration passed={passed}, expert status={experts['status']}, {args.output / 'formal.md'}"
        )
        return int(args.require_pass and not passed)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
