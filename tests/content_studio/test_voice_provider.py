"""The speech provider seam: selection, refusal, and the post-conditions a provider cannot skip.

No database and no network: the xAI call is answered by a fake here.

WHY A SEAM IS WORTH TESTING WHEN THERE IS ONLY ONE PROVIDER. The claim being made is "a second
provider can be added without editing the pipeline", and the only way that claim can be checked
today is by registering a fake one and showing the voiceover path uses it. Without this file the
claim is an assertion in a comment.
"""

import os
from pathlib import Path

import httpx
import pytest

os.environ.setdefault("CONTENT_STUDIO_API_KEY", "k")
os.environ.setdefault("ADMIN_PASSWORD", "p")
os.environ.setdefault("ADMIN_USER", "admin")
os.environ.setdefault("PRODUCT_WEBHOOK_SECRET", "s")
os.environ.setdefault("SMTP_FROM", "n@aeroradynamics.in")

from src.content_studio import video  # noqa: E402


@pytest.fixture
def registry(monkeypatch):
    """A copy of the provider registry, restored afterwards.

    `VOICE_PROVIDERS` is module state, so a test that registered a fake into the real dict would
    leave it there for every later test in the session.
    """
    monkeypatch.setattr(video, "VOICE_PROVIDERS", dict(video.VOICE_PROVIDERS))
    return video.VOICE_PROVIDERS


def fake_provider(name="fake", *, ok=True, why="ready", writes=b"ID3fake-audio-payload"):
    calls = []

    def available():
        return ok, why

    def synthesise(text, destination, *, voice, rate):
        calls.append({"text": text, "destination": Path(destination), "voice": voice, "rate": rate})
        Path(destination).write_bytes(writes)
        return Path(destination)

    provider = video.VoiceProvider(name=name, available=available, synthesise=synthesise)
    provider_calls = calls
    return provider, provider_calls


class TestDefaultProvider:
    def test_the_xai_voice_is_registered_and_is_the_default(self):
        assert "xai" in video.VOICE_PROVIDERS
        assert video.VOICE_PROVIDER == "xai" or os.getenv("VIDEO_VOICE_PROVIDER")

    def test_no_undocumented_voice_service_is_used(self):
        """Only published speech APIs: no package that calls a product's private endpoint."""
        for path in Path(video.__file__).parent.rglob("*.py"):
            assert "edge_tts" not in path.read_text(encoding="utf-8"), path

    def test_without_the_key_the_probe_names_it(self, monkeypatch):
        monkeypatch.delenv("XAI_API_KEY", raising=False)
        assert video.xai_voice_available() == (
            False,
            "XAI_API_KEY is empty. The voice uses the same key as the writing.",
        )

    def test_one_call_sends_the_text_voice_and_language(self, monkeypatch, tmp_path):
        from src.content_studio import looks

        sent = {}

        def post(url, *, headers, json, timeout):
            sent.update(url=url, headers=headers, json=json)
            return httpx.Response(200, content=b"ID3audio")

        monkeypatch.setenv("XAI_API_KEY", "secret-key")
        monkeypatch.setattr(httpx, "post", post)
        token = looks.CURRENT_VOICE.set("kabir")
        try:
            out = video._synthesise("Namaste.", tmp_path / "n.mp3")
        finally:
            looks.CURRENT_VOICE.reset(token)
        assert out.read_bytes() == b"ID3audio"
        assert sent["url"] == "https://api.x.ai/v1/tts"
        assert sent["json"] == {"text": "Namaste.", "voice_id": "leo", "language": "hi"}

    def test_a_refusal_says_why_and_never_shows_the_key(self, monkeypatch, tmp_path):
        monkeypatch.setenv("XAI_API_KEY", "secret-key")
        monkeypatch.setattr(
            httpx, "post", lambda *a, **k: httpx.Response(402, text="no credits left")
        )
        with pytest.raises(RuntimeError, match="no credits left") as caught:
            video._synthesise("Hello.", tmp_path / "n.mp3")
        assert "secret-key" not in str(caught.value)

    def test_a_text_too_long_for_one_call_is_refused_before_it_is_sent(self, monkeypatch, tmp_path):
        monkeypatch.setenv("XAI_API_KEY", "secret-key")
        monkeypatch.setattr(httpx, "post", lambda *a, **k: pytest.fail("must not be sent"))
        with pytest.raises(video.StageBlocked, match="Shorten"):
            video._synthesise("a" * 15_001, tmp_path / "n.mp3")


class TestSelection:
    def test_the_configured_provider_is_the_one_used(self, registry, monkeypatch, tmp_path):
        provider, calls = fake_provider("paid-voice")
        registry["paid-voice"] = provider
        monkeypatch.setattr(video, "VOICE_PROVIDER", "paid-voice")
        monkeypatch.setattr(video, "TTS_VOICE", "voice-abc")
        monkeypatch.setattr(video, "TTS_RATE", "+3%")

        out = video._synthesise("Narration text.", tmp_path / "n.mp3")
        assert out.is_file()
        assert len(calls) == 1
        assert calls[0]["voice"] == "voice-abc"
        assert calls[0]["rate"] == "+3%"
        assert calls[0]["text"] == "Narration text."

    def test_a_per_call_rate_overrides_the_configured_one(self, registry, monkeypatch, tmp_path):
        """The short cut is voiced slightly faster, which is a per-call decision the stage makes
        and not a deployment setting."""
        provider, calls = fake_provider()
        registry["fake"] = provider
        monkeypatch.setattr(video, "VOICE_PROVIDER", "fake")
        monkeypatch.setattr(video, "TTS_RATE", "+5%")
        video._synthesise("Hook.", tmp_path / "s.mp3", rate="+8%")
        assert calls[0]["rate"] == "+8%"

    def test_an_unknown_provider_blocks_the_stage_and_names_the_variable(
        self, registry, monkeypatch, tmp_path
    ):
        """Refusal, not a silent fallback. A deployment that asked for a paid provider and got
        the free one would ship a campaign in the wrong voice with nothing to explain it."""
        monkeypatch.setattr(video, "VOICE_PROVIDER", "nope")
        with pytest.raises(video.StageBlocked, match="VIDEO_VOICE_PROVIDER"):
            video._synthesise("Narration.", tmp_path / "n.mp3")

    def test_an_unknown_provider_is_reported_by_the_probe_too(self, monkeypatch):
        monkeypatch.setattr(video, "VOICE_PROVIDER", "nope")
        ok, why = video.tts_available()
        assert ok is False
        assert "VIDEO_VOICE_PROVIDER" in why
        assert "xai" in why, "the message should list what is registered"

    def test_an_unavailable_provider_blocks_with_its_own_reason(
        self, registry, monkeypatch, tmp_path
    ):
        provider, _ = fake_provider("paid", ok=False, why="PAID_VOICE_KEY is empty")
        registry["paid"] = provider
        monkeypatch.setattr(video, "VOICE_PROVIDER", "paid")
        with pytest.raises(video.StageBlocked, match="PAID_VOICE_KEY"):
            video._synthesise("Narration.", tmp_path / "n.mp3")

    def test_the_probe_prefixes_the_provider_name_on_failure(self, registry, monkeypatch):
        provider, _ = fake_provider("paid", ok=False, why="key missing")
        registry["paid"] = provider
        monkeypatch.setattr(video, "VOICE_PROVIDER", "paid")
        ok, why = video.tts_available()
        assert ok is False
        assert why.startswith("paid:")


class TestPostConditions:
    """Checked in `_synthesise`, not in each provider, so a new provider cannot forget them."""

    def test_a_provider_that_writes_nothing_is_a_failure(self, registry, monkeypatch, tmp_path):
        """The render stage downstream would otherwise mux silence over a finished visual
        track, which is a broken deliverable that looks like a successful render."""
        provider, _ = fake_provider("silent", writes=b"")
        registry["silent"] = provider
        monkeypatch.setattr(video, "VOICE_PROVIDER", "silent")
        with pytest.raises(RuntimeError, match="produced no audio"):
            video._synthesise("Narration.", tmp_path / "n.mp3")

    def test_a_provider_that_writes_no_file_at_all_is_a_failure(
        self, registry, monkeypatch, tmp_path
    ):
        def synthesise(text, destination, *, voice, rate):
            return Path(destination)  # writes nothing

        registry["absent"] = video.VoiceProvider(
            name="absent", available=lambda: (True, "ok"), synthesise=synthesise
        )
        monkeypatch.setattr(video, "VOICE_PROVIDER", "absent")
        with pytest.raises(RuntimeError, match="produced no audio"):
            video._synthesise("Narration.", tmp_path / "n.mp3")


class TestPipelineIsUnchangedByTheSeam:
    def test_the_capability_map_reports_voice_by_role_not_by_vendor(self):
        """An operator reading 'voice: unavailable' should not need to know which provider is
        configured to understand what is broken."""
        caps = video.capabilities()
        assert "voice" in caps
        ok, why = caps["voice"]
        assert isinstance(ok, bool)
        assert isinstance(why, str) and why

    def test_the_two_probes_that_are_read_by_key_elsewhere_still_exist(self):
        """`media.py` reads caps['ffmpeg'] and `test_video_pipeline` reads caps['storage'].
        Renaming either would break a page rather than a test."""
        caps = video.capabilities()
        assert "ffmpeg" in caps and "storage" in caps

    def test_the_voiceover_stage_still_takes_its_text_from_the_approved_narration(self):
        """The compliance gate's output is what gets voiced. A seam that let a provider be
        handed the unapproved draft would be a bypass."""
        source = Path(video.__file__).read_text(encoding="utf-8")
        assert 'project.artefacts.get("narration_final")' in source

    def test_registration_is_idempotent_and_keyed_by_name(self, registry):
        before = len(registry)
        provider, _ = fake_provider("xai")
        video.register_voice_provider(provider)
        assert len(registry) == before, "re-registering a name must replace, not append"
