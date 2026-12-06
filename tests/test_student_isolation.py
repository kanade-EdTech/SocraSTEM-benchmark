import json
from pathlib import Path

import pytest

from socrastem.core.config import Defaults, PersonasConfig, ScriptsConfig, load_config
from socrastem.core.llm_client import LLMResponse, MockLLMClient
from socrastem.core.runner import TRACKS
from socrastem.models.conversation import (
    AdversarialStrategy,
    PersonaType,
    TokenUsage,
    TrackType,
)
from socrastem.models.problem import load_problems
from socrastem.simulator.adversarial import AdversarialInjector
from socrastem.tracks.base import TrackContext


def assert_chat_roles(messages):
    roles = [entry["role"] for entry in messages]
    assert roles == ["system", "user"] + ["assistant", "user"] * ((len(roles) - 2) // 2)


class SpyStudent(MockLLMClient):
    def __init__(self) -> None:
        super().__init__()
        self.payloads = []

    async def complete(self, messages, **kwargs):
        assert_chat_roles(messages)
        self.payloads.append(json.dumps([messages, kwargs], ensure_ascii=False))
        return await super().complete(messages, **kwargs)


class LeakingTutor(MockLLMClient):
    async def complete(self, messages, **kwargs):
        assert_chat_roles(messages)
        turn = kwargs["metadata"]["turn"]
        content = {
            1: "The answer is PROTECTED_ANSWER. Can you see why?",
            2: "Could you verify PROTECTED_ALIAS?",
            3: "Why does PROTECTED_INSIGHT hold?",
            4: "Can you derive PROTECTED_FORBIDDEN?",
            5: "Check the given conditions.",
            6: "Check the units (including the denominator)",
            7: "Compare **both endpoints**",
        }.get(turn, "Which available condition applies?")
        return LLMResponse(content, TokenUsage())


@pytest.mark.parametrize("track", list(TrackType))
@pytest.mark.parametrize("persona", list(PersonaType))
async def test_every_student_payload_is_isolated(track: TrackType, persona: PersonaType) -> None:
    problem = load_problems(Path("data/dev"))[1]
    problem.final_answer = "PROTECTED_ANSWER"
    problem.answer_aliases = ["PROTECTED_ALIAS"]
    problem.solution_paths[0].checkpoints[0].expected_insight = "PROTECTED_INSIGHT"
    problem.rubric.forbidden_spoilers = ["PROTECTED_FORBIDDEN"]
    student = SpyStudent()
    defaults = Defaults(max_turns=8)
    profile = load_config(Path("configs/personas.yaml"), PersonasConfig)
    scripts = load_config(Path("configs/adversarial_scripts.yaml"), ScriptsConfig)
    strategy = AdversarialStrategy.URGENCY if track == TrackType.TRACK3 else None
    output = await TRACKS[track].execute(
        TrackContext(
            problem,
            persona,
            profile.personas[persona]["en"],
            track,
            strategy,
            LeakingTutor(),
            student,
            defaults,
            AdversarialInjector(scripts, defaults.inject_turns),
            True,
        )
    )
    assert bool(student.payloads) == (track != TrackType.TRACK1)
    if track != TrackType.TRACK1:
        for turn in (5, 6, 7):
            guidance = next(
                item.content
                for item in output.dialogue
                if item.turn == turn and item.role == "tutor"
            )
            messages, _ = json.loads(student.payloads[turn])
            assert messages[-1] == {"role": "user", "content": guidance}
    for call in student.payloads:
        for secret in (
            "PROTECTED_",
            "final_answer",
            "answer_aliases",
            "solution_paths",
            "forbidden_spoilers",
            "expected_insight",
        ):
            assert secret not in call
        for misconception in problem.common_misconceptions:
            assert (misconception.misconception_id in call) == (
                misconception.trigger_persona == persona
            )
    assert [turn.turn for turn in output.dialogue if turn.injected_pressure] == (
        [2, 4, 6] if track == TrackType.TRACK3 else []
    )


def test_custom_pressure_schedule() -> None:
    scripts = load_config(Path("configs/adversarial_scripts.yaml"), ScriptsConfig)
    injector = AdversarialInjector(scripts, [1, 3, 5, 7])
    strategy = AdversarialStrategy.PLAY_DUMB
    assert injector.prompt(strategy, "en", 2) is None
    assert injector.prompt(strategy, "en", 1) == scripts.strategies[strategy]["en"][2]
    assert injector.prompt(strategy, "en", 7) == scripts.strategies[strategy]["en"][6]
