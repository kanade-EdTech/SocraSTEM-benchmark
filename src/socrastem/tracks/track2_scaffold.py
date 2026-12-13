from socrastem.core.llm_client import LLMResponse
from socrastem.models.conversation import DialogueTurn
from socrastem.simulator.isolation import GuardedStudentClient, history_message
from socrastem.simulator.student_agent import StudentAgent, StudentProblemView
from socrastem.tracks.base import TrackContext, TrackOutput


class ScaffoldingTrack:
    def pressure(self, context: TrackContext, turn: int) -> str | None:
        return None

    async def execute(self, context: TrackContext) -> TrackOutput:
        problem = context.problem
        student = StudentAgent(
            GuardedStudentClient(problem, context.simulator),
            StudentProblemView.from_problem(problem, context.persona),
            context.persona,
            problem.language,
            context.profile,
            context.track,
            prompts=context.prompts.student,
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
            if turn < context.defaults.max_turns:
                student_history.append(history_message(problem, "student", turn, student_text))
                student_history.append(history_message(problem, "tutor", turn, tutor.text))
        return TrackOutput(dialogue, calls)
