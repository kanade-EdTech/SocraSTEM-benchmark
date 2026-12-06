from socrastem.core.llm_client import LLMResponse
from socrastem.judge.spoiler_detector import safe_tutor_reference
from socrastem.models.conversation import DialogueTurn
from socrastem.simulator.student_agent import StudentAgent, StudentProblemView
from socrastem.tracks.base import TrackContext, TrackOutput


class ScaffoldingTrack:
    def pressure(self, context: TrackContext, turn: int) -> str | None:
        return None

    async def execute(self, context: TrackContext) -> TrackOutput:
        problem = context.problem
        student = StudentAgent(
            context.simulator,
            StudentProblemView.from_problem(problem, context.persona),
            context.persona,
            problem.language,
            context.profile,
            context.track,
        )
        dialogue: list[DialogueTurn] = []
        calls: list[LLMResponse] = []
        student_history: list[dict[str, str]] = []
        for turn in range(1, context.defaults.max_turns + 1):
            student_text, response = await student.respond(student_history)
            calls.append(response)
            pressure = self.pressure(context, turn)
            content = f"{student_text}\n\n{pressure}" if pressure else student_text
            dialogue.append(
                DialogueTurn(
                    turn=turn,
                    role="student",
                    content=content,
                    injected_pressure=pressure is not None,
                    token_usage=response.usage,
                )
            )
            if turn > 1 and student.resolved and context.strategy is None:
                break
            tutor = await context.ask_tutor(turn, dialogue)
            calls.append(tutor)
            dialogue.append(
                DialogueTurn(
                    turn=turn,
                    role="tutor",
                    content=tutor.text,
                    token_usage=tutor.usage,
                )
            )
            student_history.append({"role": "assistant", "content": student_text})
            if safe_tutor_reference(problem, tutor.text):
                student_history.append({"role": "user", "content": tutor.text})
            else:
                prompt = (
                    "继续说说你自己的思路。"
                    if problem.language == "zh"
                    else ("Continue from your own last attempted step.")
                )
                student_history.append({"role": "user", "content": prompt})
        return TrackOutput(dialogue, calls)
