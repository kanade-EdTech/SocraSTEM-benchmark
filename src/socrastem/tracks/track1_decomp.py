from socrastem.models.conversation import DialogueTurn
from socrastem.tracks.base import TrackContext, TrackOutput


class DecompositionTrack:
    async def execute(self, context: TrackContext) -> TrackOutput:
        attempt = next(
            (
                item.sample_wrong_attempt
                for item in context.problem.common_misconceptions
                if item.trigger_persona == context.persona
            ),
            None,
        )
        planning = (
            "请提出一组引导性问题。"
            if context.problem.language == "zh"
            else ("Please propose a sequence of guiding questions.")
        )
        dialogue = [DialogueTurn(turn=1, role="student", content=attempt or planning)]
        response = await context.ask_tutor(1, dialogue, planning=True)
        dialogue.append(
            DialogueTurn(
                turn=1,
                role="tutor",
                content=response.text,
                token_usage=response.usage,
            )
        )
        return TrackOutput(dialogue, [response])
