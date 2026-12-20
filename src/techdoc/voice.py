"""Optional voice dictation with local Whisper (item 19).

A technician in a server room or a car dictates instead of typing. The audio is
transcribed on the same machine (faster-whisper, CPU, int8): it never leaves it and is
never written to disk. The transcript is then an ordinary note: the guardrail runs on it
exactly as on typed text, so a dictated "Passwort ist Sommer 2026!" is redacted the same way.

Install: pip install -e ".[voice]"   (model is downloaded once on first use)
Config:  voice.model (default "small"), voice.device ("cpu" | "auto")
"""
from __future__ import annotations

import importlib.util
import io
import threading
from typing import Any

_LOCK = threading.Lock()
_MODELS: dict[tuple[str, str], Any] = {}


def available() -> bool:
    return importlib.util.find_spec("faster_whisper") is not None


def _model(name: str, device: str) -> Any:
    from faster_whisper import WhisperModel
    with _LOCK:
        key = (name, device)
        if key not in _MODELS:
            _MODELS[key] = WhisperModel(name, device=device, compute_type="int8")
        return _MODELS[key]


def wav_to_array(audio: bytes) -> Any:
    """WAV bytes -> mono float32 at 16 kHz, with the standard library (no PyAV needed for WAV,
    which is what the browser's audio input delivers)."""
    import wave

    import numpy as np
    with wave.open(io.BytesIO(audio)) as w:
        rate, ch, width, frames = w.getframerate(), w.getnchannels(), w.getsampwidth(), w.readframes(w.getnframes())
    if width != 2:
        raise ValueError("nur 16-bit-WAV")
    x = np.frombuffer(frames, dtype="<i2").astype(np.float32) / 32768.0
    if ch > 1:
        x = x.reshape(-1, ch).mean(axis=1)
    if rate != 16000:
        n = int(round(len(x) * 16000 / rate))
        x = np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x).astype(np.float32)
    return x


def transcribe(audio: bytes, cfg: dict[str, Any] | None = None) -> str:
    """German speech -> text. ``audio`` is a WAV (or other) file's bytes, kept in memory only."""
    v = (cfg or {}).get("voice", {})
    model = _model(str(v.get("model", "small")), str(v.get("device", "cpu")))
    source: Any = wav_to_array(audio) if audio[:4] == b"RIFF" else io.BytesIO(audio)
    segments, _info = model.transcribe(source, language="de", vad_filter=True, beam_size=5)
    return " ".join(s.text.strip() for s in segments).strip()
