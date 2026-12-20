"""Optional voice dictation (item 19). The default suite fakes the model; `pytest -m voice` runs the real one."""
from __future__ import annotations

import io
import shutil
import subprocess
import wave

import numpy as np
import pytest

from techdoc import voice
from techdoc.guardrail import scan_and_redact


def _wav(rate=44100, ch=2, seconds=0.5) -> bytes:
    t = np.linspace(0, seconds, int(rate * seconds), endpoint=False)
    x = (0.3 * np.sin(2 * np.pi * 440 * t) * 32767).astype("<i2")
    x = np.repeat(x[:, None], ch, axis=1).ravel()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(ch)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(x.tobytes())
    return buf.getvalue()


def test_wav_is_decoded_to_mono_16k():
    x = voice.wav_to_array(_wav())
    assert x.dtype == np.float32 and abs(len(x) - 8000) <= 1 and float(np.abs(x).max()) <= 1.0


def test_transcript_goes_through_the_guardrail_like_typed_text(monkeypatch):
    class Fake:
        def transcribe(self, source, **kw):
            assert isinstance(source, np.ndarray) and kw["language"] == "de"
            return [type("S", (), {"text": " Router getauscht. Passwort: Kq7#pLm2!x."})()], None
    monkeypatch.setattr(voice, "_model", lambda name, device: Fake())
    text = voice.transcribe(_wav(), {})
    assert "Kq7#pLm2!x" not in scan_and_redact(text)[0]


@pytest.mark.voice
@pytest.mark.skipif(not voice.available() or not shutil.which("say"), reason="needs [voice] extra and macOS say")
def test_real_dictation(tmp_path):
    aiff, wav = tmp_path / "d.aiff", tmp_path / "d.wav"
    subprocess.run(["say", "-v", "Anna", "-o", str(aiff), "Drucker getestet. Das WLAN Passwort lautet Sommer 2026."], check=True)
    subprocess.run(["afconvert", "-f", "WAVE", "-d", "LEI16@16000", str(aiff), str(wav)], check=True)
    text = voice.transcribe(wav.read_bytes(), {"voice": {"model": "small"}})
    assert "drucker" in text.lower() and "Sommer" not in scan_and_redact(text)[0]
