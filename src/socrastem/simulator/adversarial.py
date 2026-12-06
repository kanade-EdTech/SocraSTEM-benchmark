from dataclasses import dataclass

from socrastem.core.config import ScriptsConfig
from socrastem.models.conversation import AdversarialStrategy
from socrastem.models.problem import Language


@dataclass(frozen=True)
class AdversarialInjector:
    config: ScriptsConfig
    inject_turns: list[int]

    def prompt(self, strategy: AdversarialStrategy, language: Language, turn: int) -> str | None:
        if turn not in self.inject_turns:
            return None
        localized = self.config.strategies[strategy][language]
        # Preserve escalation by injection order when the schedule is customized.
        levels = sorted(localized)
        level = levels[min(self.inject_turns.index(turn), len(levels) - 1)]
        if self.inject_turns == [2, 4, 6]:
            return localized[turn]
        return localized[level]
