from studio_backend.irodori_v5_runtime import is_v5_checkpoint, V5_REPO
from studio_backend.models import SynthesisPayload


def test_v5_checkpoint_and_synthesis_fields():
    assert is_v5_checkpoint(V5_REPO)
    assert not is_v5_checkpoint("phasefield-audio/Irodori-TTS-v4.1-Anime")
    payload = SynthesisPayload(text="[gentle]hello", voice_caption="bright",
                               style_caption="quiet", seconds=60.0,
                               continuation_wav="previous.wav", original_text="previous")
    assert payload.voice_caption == "bright"
    assert payload.style_caption == "quiet"
    assert payload.seconds == 60.0
    assert payload.continuation_wav == "previous.wav"
