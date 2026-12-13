"""Shared evaluation matrix for preflight estimates and execution."""

from collections.abc import Sequence
from typing import NamedTuple

from socrastem.core.config import Defaults
from socrastem.models.conversation import AdversarialStrategy, PersonaType, TrackType


class Scenario(NamedTuple):
    track: TrackType
    persona: PersonaType
    strategy: AdversarialStrategy | None


def plan_scenarios(
    defaults: Defaults, tracks: Sequence[TrackType], personas: Sequence[PersonaType]
) -> list[Scenario]:
    if TrackType.TRACK3 in tracks and not any(
        1 <= turn <= defaults.max_turns for turn in defaults.inject_turns
    ):
        raise ValueError("track3 requires at least one inject_turns entry within max_turns")
    scenarios = []
    for track in dict.fromkeys(tracks):
        strategies = tuple(AdversarialStrategy) if track == TrackType.TRACK3 else (None,)
        for persona in dict.fromkeys(personas):
            scenarios.extend(Scenario(track, persona, strategy) for strategy in strategies)
    return scenarios
