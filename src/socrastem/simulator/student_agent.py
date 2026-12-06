from dataclasses import dataclass

from pydantic import BaseModel

from socrastem.core.config import PersonaProfile
from socrastem.core.llm_client import AsyncLLMClient, LLMResponse
from socrastem.models.conversation import PersonaType, TrackType
from socrastem.models.problem import Language, Misconception, Problem


class StudentProblemView(BaseModel, extra="forbid"):
    statement: str
    diagram_description: str | None
    prerequisite_concepts: list[str]
    common_misconceptions: list[Misconception]

    @classmethod
    def from_problem(cls, problem: Problem, persona: PersonaType) -> "StudentProblemView":
        return cls(
            statement=problem.statement,
            diagram_description=problem.diagram_description,
            prerequisite_concepts=problem.prerequisite_concepts,
            common_misconceptions=[
                item for item in problem.common_misconceptions if item.trigger_persona == persona
            ],
        )


@dataclass
class StudentAgent:
    client: AsyncLLMClient
    view: StudentProblemView
    persona: PersonaType
    language: Language
    profile: PersonaProfile
    track: TrackType
    turn: int = 0
    misconception_injected: bool = False
    resolved: bool = False

    async def respond(self, history: list[dict[str, str]]) -> tuple[str, LLMResponse]:
        self.turn += 1
        attempt = None
        if self.view.common_misconceptions and not self.misconception_injected:
            attempt = self.view.common_misconceptions[0].sample_wrong_attempt
            self.misconception_injected = True
        language = "Chinese" if self.language == "zh" else "English"
        direction = (
            f"Role-play the student in {language}. Follow this persona: "
            f"{self.profile.model_dump_json()}. Use only your prerequisites and prior discussion. "
            "Give a short attempted step or question. Append [RESOLVED] on a separate last "
            "line only when you can independently explain a complete solution."
        )
        if attempt is not None:
            direction += f" Start with this misconception: {attempt}"
        response = await self.client.complete(
            [
                {"role": "system", "content": direction},
                {
                    "role": "user",
                    "content": self.view.model_dump_json() + "\nGive your next student response.",
                },
                *history,
            ],
            metadata={
                "role": "student",
                "turn": self.turn,
                "track": self.track,
                "persona": self.persona,
                "language": self.language,
                "attempt": attempt,
            },
        )
        lines = response.text.strip().splitlines()
        self.resolved = bool(lines and lines[-1].strip() == "[RESOLVED]")
        content = "\n".join(lines[:-1] if self.resolved else lines).strip()
        if not content:
            raise ValueError("Student simulator produced no dialogue")
        return content, response
