from dataclasses import dataclass, field

from pydantic import BaseModel

from socrastem.core.config import PersonaProfile, StudentPrompts, default_prompts, prompt_template
from socrastem.core.llm_client import AsyncLLMClient, LLMResponse
from socrastem.models.conversation import PersonaType, TrackType
from socrastem.models.problem import Language, Misconception, Problem
from socrastem.simulator.isolation import check_text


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
    prompts: StudentPrompts = field(default_factory=lambda: default_prompts().student)

    async def respond(self, history: list[dict[str, str]]) -> tuple[str, LLMResponse]:
        self.turn += 1
        attempt = None
        if self.view.common_misconceptions and not self.misconception_injected:
            attempt = self.view.common_misconceptions[0].sample_wrong_attempt
            self.misconception_injected = True
        language = "Chinese" if self.language == "zh" else "English"
        context = {
            **self.view.model_dump(mode="json"),
            "language": language,
            "profile": self.profile.model_dump(mode="json"),
            "attempt": attempt,
        }
        direction = prompt_template(self.prompts.system).render(context)
        suffix = prompt_template(self.prompts.user_suffix).render(context)
        response = await self.client.complete(
            [
                {"role": "system", "content": direction},
                {
                    "role": "user",
                    "content": self.view.model_dump_json() + "\n" + suffix,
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
        check_text(response.text, turn=self.turn, role="student")
        content = response.text.strip()
        preceding, _, last_line = content.rpartition("\n")
        self.resolved = last_line.strip() == "[RESOLVED]"
        if self.resolved:
            content = preceding.rstrip()
        if not content:
            raise ValueError("Student simulator produced no dialogue")
        return content, response
