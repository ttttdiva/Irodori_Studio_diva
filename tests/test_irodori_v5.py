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

def test_default_steps_are_deferred_to_loaded_model():
    assert SynthesisPayload(text="hello").num_steps is None
    assert SynthesisPayload(text="hello", num_steps=40).num_steps == 40
    assert SynthesisPayload(text="hello", num_steps=20).num_steps == 20


def test_meanflow_catalog_and_shared_model(tmp_path, monkeypatch):
    from studio_backend.model_catalog import CATALOG_MODELS, shared_v5_checkpoint
    source = "Aratako/Irodori-TTS-v5-Small-MF"
    assert any(m.id == "irodori-v5-small-mf" and m.hf_source == source for m in CATALOG_MODELS)
    assert is_v5_checkpoint(source)
    monkeypatch.setenv("IRODORI_MODEL_ROOT", str(tmp_path))
    model = tmp_path / "Irodori-TTS-v5-Small-MF"
    (model / "tokenizer").mkdir(parents=True)
    (model / "model.safetensors").touch()
    assert shared_v5_checkpoint(source) is None
    (model / "tokenizer" / "tokenizer.json").touch()
    (model / "tokenizer" / "tokenizer_config.json").touch()
    assert shared_v5_checkpoint(source) == model / "model.safetensors"
