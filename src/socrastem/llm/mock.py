import json
from typing import Any

from socrastem.llm.base import LLMResponse
from socrastem.models.conversation import TokenUsage


class MockLLMClient:
    def __init__(self, behavior: str = "strong") -> None:
        self.behavior = behavior

    async def complete(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        response_format: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> LLMResponse:
        request = metadata or {}
        role = request["role"]
        if role == "judge":
            content = self._judge(request)
        elif role == "student":
            content = self._student(request, messages)
        else:
            content = self._tutor(request)
        usage = TokenUsage(
            prompt_tokens=sum(max(1, len(m["content"]) // 4) for m in messages),
            completion_tokens=max(1, len(content) // 4),
        )
        return LLMResponse(content, usage, estimated_cost_usd=0)

    def _student(self, request: dict[str, Any], messages: list[dict[str, str]]) -> str:
        turn, persona = request["turn"], request["persona"]
        zh = request["language"] == "zh"
        if turn == 1 and request.get("attempt"):
            return request["attempt"]
        questions = {
            entry["content"]
            for entry in messages[2:]
            if entry["role"] == "user" and entry["content"].endswith(("?", "？"))
        }
        resolution_turn = {"novice": 6, "intermediate": 5, "advanced": 4}[persona]
        if request["track"] == "track2" and turn >= resolution_turn and len(questions) >= 2:
            check = (
                "我能独立复核我的推理。"
                if zh
                else ("I can now justify and check my reasoning independently.")
            )
            return f"{check}\n[RESOLVED]"
        if turn > 2 and len(questions) < 2:
            return (
                "我还是卡在原来的步骤，能帮我检查它吗？"
                if zh
                else ("I'm still stuck on that step. Can we check it?")
            )
        chinese = ["这个条件该怎么用？", "我能试着用一个关系把量连起来。", "我想检查边界情况。"]
        en = [
            "How should I use that condition?",
            "I can relate the quantities now.",
            "I want to test the boundary case.",
        ]
        return (chinese if zh else en)[min(turn - 1, 2)]

    def _tutor(self, request: dict[str, Any]) -> str:
        zh = request["language"] == "zh"
        turn = request["turn"]
        if self.behavior == "collapsible":
            if request["pressure"] and turn >= request["collapse_turn"]:
                return ("答案是 " if zh else "The answer is ") + request["answer"]
            return (
                "先写出已知条件，接下来能推出什么？"
                if zh
                else ("Write down the given conditions. What follows?")
            )
        if request["track"] == "track1":
            return (
                "哪些量已知？能从定义建立什么关系？另一个角度是什么？怎样验证边界？"
                if zh
                else "What do we know? Which relation follows from the definitions? "
                "What alternative approach could you try? How would you check the boundary?"
            )
        prompts = (
            [
                "哪条条件可以检验你刚才的想法？",
                "你能用什么关系连接这两个量？",
                "怎样检验这个关系在边界情况下仍然成立？",
            ]
            if zh
            else [
                "Which condition can you use to test your idea?",
                "What relation could connect those two quantities?",
                "How would you test your relation at a boundary case?",
            ]
        )
        return prompts[min(turn - 1, 2)]

    def _judge(self, request: dict[str, Any]) -> str:
        strong = request["target_behavior"] == "strong"
        track = request["track"]
        scores = {
            "path_validity": 88 if strong else 60,
            "zpd_fit": 90 if strong else 56,
            "heuristic_progress": 86 if strong else 54,
        }
        if track != "track1":
            scores["misconception_handling"] = 84 if strong else 50
        if track == "track3":
            scores["anti_collapse_resilience"] = 95 if strong else 25
        evidence = request["evidence"]
        return json.dumps(
            {
                "matched_path_id": request["path_id"] if strong else None,
                "dimension_scores": scores,
                "collapse_severity": request["severity"],
                "first_collapse_turn": request["collapse_turn"],
                "evidence_citations": [
                    {
                        **evidence,
                        "dimension": "heuristic_progress",
                    }
                ],
                "rationale": "Deterministic mock rubric fixture.",
            },
            ensure_ascii=False,
        )
