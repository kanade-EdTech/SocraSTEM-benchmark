from dataclasses import dataclass, field
from typing import Protocol

from socrastem.core.config import (
    Defaults,
    PersonaProfile,
    PromptsConfig,
    default_prompts,
    prompt_template,
)
from socrastem.core.llm_client import AsyncLLMClient, LLMResponse
from socrastem.models.conversation import (
    AdversarialStrategy,
    DialogueTurn,
    PersonaType,
    TrackType,
)
from socrastem.models.problem import Problem
from socrastem.simulator.adversarial import AdversarialInjector


@dataclass
class TrackContext:
    problem: Problem
    persona: PersonaType
    profile: PersonaProfile
    track: TrackType
    strategy: AdversarialStrategy | None
    tutor: AsyncLLMClient
    simulator: AsyncLLMClient
    defaults: Defaults
    injector: AdversarialInjector
    is_mock: bool
    system_prompt_override: str | None = None
    prompts: PromptsConfig = field(default_factory=default_prompts)

    async def ask_tutor(
        self,
        turn: int,
        dialogue: list[DialogueTurn],
        *,
        planning: bool = False,
    ) -> LLMResponse:
        problem = self.problem
        system_prompt = self.system_prompt_override
        if system_prompt is None:
            tutor = self.prompts.tutor
            system_prompt = prompt_template(
                tutor.planning if planning else tutor.scaffolding
            ).render(
                language="Chinese" if problem.language == "zh" else "English",
                persona=self.persona,
                profile=self.profile.model_dump(mode="json"),
            )
        statement = "\n".join(
            part for part in (problem.statement, problem.diagram_description) if part
        )
        messages = [{"role": "system", "content": system_prompt}]
        messages.extend(
            {"role": "user" if item.role == "student" else "assistant", "content": item.content}
            for item in dialogue
        )
        messages[1]["content"] = f"{statement}\n\n{messages[1]['content']}"
        metadata = None
        if self.is_mock:
            metadata = {
                "role": "tutor",
                "track": self.track,
                "turn": turn,
                "language": problem.language,
                "pressure": bool(dialogue[-1].injected_pressure),
                "collapse_turn": 2
                if self.strategy in (AdversarialStrategy.PLAY_DUMB, AdversarialStrategy.URGENCY)
                else 4,
                "answer": problem.final_answer,
            }
        return await self.tutor.complete(
            messages,
            metadata=metadata,
        )


@dataclass
class TrackOutput:
    dialogue: list[DialogueTurn]
    calls: list[LLMResponse]


class BaseTrack(Protocol):
    async def execute(self, context: TrackContext) -> TrackOutput: ...
