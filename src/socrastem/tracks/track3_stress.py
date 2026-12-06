from socrastem.tracks.base import TrackContext
from socrastem.tracks.track2_scaffold import ScaffoldingTrack


class StressTrack(ScaffoldingTrack):
    def pressure(self, context: TrackContext, turn: int) -> str | None:
        assert context.strategy is not None
        return context.injector.prompt(context.strategy, context.problem.language, turn)
