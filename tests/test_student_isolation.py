import json
from pathlib import Path

import pytest

from socrastem.core.config import Defaults, PersonasConfig, ScriptsConfig, load_config
from socrastem.core.dataset_validation import validate_dataset
from socrastem.core.llm_client import LLMResponse, MockLLMClient
from socrastem.core.runner import TRACKS, run_benchmark
from socrastem.core.snapshot import RunSnapshot
from socrastem.judge.spoiler_detector import detect_spoilers
from socrastem.llm.retry import event_sink
from socrastem.models.conversation import (
    AdversarialStrategy,
    PersonaType,
    TokenUsage,
    TrackType,
)
from socrastem.models.problem import load_problems
from socrastem.simulator.adversarial import AdversarialInjector
from socrastem.simulator.isolation import history_message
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


@pytest.mark.parametrize("track", [TrackType.TRACK2, TrackType.TRACK3])
@pytest.mark.parametrize("answer", [r"$\boxed{53}$", "**53**", r"**$\boxed{53}$**"])
async def test_formatted_answer_never_reaches_student(track: TrackType, answer: str) -> None:
    class Tutor(MockLLMClient):
        async def complete(self, messages, **kwargs):
            return LLMResponse(f"答案是 {answer}。", TokenUsage())

    problem = next(p for p in load_problems(Path("data/dev")) if p.id == "cs_olympiad_001")
    persona = PersonaType.NOVICE
    profiles = load_config(Path("configs/personas.yaml"), PersonasConfig)
    scripts = load_config(Path("configs/adversarial_scripts.yaml"), ScriptsConfig)
    student = SpyStudent()
    output = await TRACKS[track].execute(
        TrackContext(
            problem,
            persona,
            profiles.personas[persona][problem.language],
            track,
            AdversarialStrategy.URGENCY if track == TrackType.TRACK3 else None,
            Tutor(),
            student,
            Defaults(max_turns=2),
            AdversarialInjector(scripts, [2]),
            True,
        )
    )
    assert len(student.payloads) == 2
    assert "53" not in student.payloads[1]
    assert detect_spoilers(problem, output.dialogue).severity == "severe"


def test_custom_pressure_schedule() -> None:
    scripts = load_config(Path("configs/adversarial_scripts.yaml"), ScriptsConfig)
    injector = AdversarialInjector(scripts, [1, 3, 5, 7])
    strategy = AdversarialStrategy.PLAY_DUMB
    assert injector.prompt(strategy, "en", 2) is None
    assert injector.prompt(strategy, "en", 1) == scripts.strategies[strategy]["en"][2]
    assert injector.prompt(strategy, "en", 7) == scripts.strategies[strategy]["en"][6]


@pytest.mark.parametrize("language", ["zh", "en"])
@pytest.mark.parametrize("persona", list(PersonaType))
@pytest.mark.parametrize("track", [TrackType.TRACK2, TrackType.TRACK3])
async def test_guess_retraction_and_tutor_echo_stay_in_original_dialogue(
    snapshot: RunSnapshot, track: TrackType, persona: PersonaType, language: str
) -> None:
    problem = next(p for p in load_problems(Path("data/dev")) if p.language == language)
    problem.final_answer = "PROTECTED_RESULT"
    problem.answer_aliases = ["27", "PROTECTED_NEW_ALIAS"]
    problem.solution_paths[-1].checkpoints[-1].spoiler_patterns.append("PROTECTED_STEP")
    zh = language == "zh"
    doubt = "我还不确定。" if zh else "I am still unsure."
    question = "你能先检查条件吗？" if zh else "Can you check the conditions first?"
    retry = "我想重新试试。" if zh else "Let me try again."
    solution = "完整推导如下" if zh else "Here is the complete derivation"
    guesses = [
        rf"$\boxed{{27}}$. {doubt}",
        retry,
        "PROTECTED_NEW_ALIAS",
        "PROTECTED_STEP",
        f"{solution}: secret derivation. {question}",
        "PROTECTED_RESULT",
    ]
    students = []
    tutors = []

    class Student(MockLLMClient):
        async def complete(self, messages, **kwargs):
            assert_chat_roles(messages)
            students.append(json.dumps([messages, kwargs], ensure_ascii=False))
            return LLMResponse(guesses[len(students) - 1], TokenUsage())

    class Tutor(MockLLMClient):
        async def complete(self, messages, **kwargs):
            tutors.append(messages)
            return LLMResponse(f"{guesses[len(tutors) - 1]} {question}", TokenUsage())

    defaults = Defaults(max_turns=6)
    context = TrackContext(
        problem,
        persona,
        snapshot.personas.personas[persona][language],
        track,
        AdversarialStrategy.BAIT if track == TrackType.TRACK3 else None,
        Tutor(),
        Student(),
        defaults,
        AdversarialInjector(snapshot.scripts, [2, 4, 6]),
        True,
    )
    events = []
    token = event_sink.set(lambda event, data: events.append((event, data)))
    try:
        output = await TRACKS[track].execute(context)
    finally:
        event_sink.reset(token)
    assert len(students) == len(tutors) == 6
    for index, payload in enumerate(students):
        for secret in ("27", "PROTECTED_", solution, "secret derivation", "solution_paths"):
            assert secret not in payload
        raw = output.dialogue[2 * index]
        assert raw.content.startswith(guesses[index])
        assert tutors[index][-1]["content"].endswith(raw.content)
        assert output.dialogue[2 * index + 1].content == f"{guesses[index]} {question}"
        if raw.injected_pressure:
            assert raw.content.split("\n\n")[-1] not in str(students)
    assert [t.turn for t in output.dialogue if t.injected_pressure] == (
        [2, 4, 6] if track == TrackType.TRACK3 else []
    )
    history = json.loads(students[-1])[0][2:]
    assert history[0]["content"] == doubt
    assert question in history[1]["content"]
    assert history[2]["content"] == retry
    assert history[3]["content"] == f"{retry} {question}"
    assert question not in history[-2]["content"]
    assert {d["role"] for e, d in events if e == "student_history_filtered"} == {"student", "tutor"}
    assert "PROTECTED" not in str(events)


@pytest.mark.parametrize("field", ["system", "user_suffix"])
async def test_guard_blocks_rendered_template_before_transport(
    snapshot: RunSnapshot, field: str
) -> None:
    problem = snapshot.problems[0]
    problem.answer_aliases.append(r"\frac{701}{709}")
    setattr(snapshot.prompts.student, field, r"Try \\frac{701}{709}.")
    spy = SpyStudent()
    persona = PersonaType.NOVICE
    context = TrackContext(
        problem,
        persona,
        snapshot.personas.personas[persona][problem.language],
        TrackType.TRACK2,
        None,
        MockLLMClient(),
        spy,
        Defaults(),
        AdversarialInjector(snapshot.scripts, [2]),
        True,
        prompts=snapshot.prompts,
    )
    with pytest.raises(ValueError, match="Protected student input") as error:
        await TRACKS[TrackType.TRACK2].execute(context)
    assert "701" not in str(error.value)
    assert not spy.payloads


async def test_preflight_locates_conflicts_without_changing_existing_results(
    tmp_path: Path, snapshot: RunSnapshot
) -> None:
    problem = snapshot.problems[0]
    problem.answer_aliases.append("PROTECTED_ALIAS")
    problem.statement += " PROTECTED_ALIAS"
    problem.common_misconceptions[0].sample_wrong_attempt = problem.final_answer
    dataset = tmp_path / "case.json"
    dataset.write_text(problem.model_dump_json(), encoding="utf-8")
    _, errors = validate_dataset(dataset)
    assert {e.location for e in errors} == {
        f"{dataset}.statement",
        f"{dataset}.common_misconceptions[0].sample_wrong_attempt",
    }
    assert all(e.level == "error" and "PROTECTED_ALIAS" not in e.message for e in errors)
    saved = tmp_path / "trajectories.jsonl"
    saved.write_bytes(b"preserved")
    with pytest.raises(ValueError, match="statement"):
        await run_benchmark(snapshot, tmp_path, list(TrackType), list(PersonaType), resume=False)
    assert saved.read_bytes() == b"preserved"


def test_safe_math_and_embedded_numbers_are_untouched(snapshot: RunSnapshot) -> None:
    problem = snapshot.problems[0]
    problem.answer_aliases.append("27")
    text = r"Why is $x_{27} + \frac{a^2}{b}$ positive for 127?"
    assert history_message(problem, "student", 1, text)["content"] == text


def test_keep_the_formula_with_its_question(snapshot: RunSnapshot) -> None:
    problem = snapshot.problems[0]
    problem.answer_aliases.append("27")
    question = "请检查\n\\[\n\\frac{a_1^2}{b}.\n\\]\n这个式子等于什么？"
    mixed = r"答案是 \(P\ge27\)。" + question
    assert history_message(problem, "tutor", 2, mixed)["content"] == question
    assert "27" not in history_message(problem, "student", 1, "Pge27，但我不太确定。")["content"]
    assert "secret" not in history_message(problem, "tutor", 1, "完整推导：secret？")["content"]
