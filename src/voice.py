"""Phase 4: Voice note transcription (Groq Whisper primary + Gemini native audio fallback)."""

from __future__ import annotations

import mimetypes
from pathlib import Path

from src.config import GROQ_API_KEY, LLM_API_KEY, LLM_BASE_URL, LLM_MODEL


def _guess_mime_type(path: Path) -> str:
    ext = path.suffix.lower()
    if ext == ".ogg" or ext == ".oga":
        return "audio/ogg"
    if ext == ".mp3":
        return "audio/mpeg"
    if ext == ".wav":
        return "audio/wav"
    if ext == ".m4a":
        return "audio/mp4"
    guessed, _ = mimetypes.guess_type(str(path))
    return guessed or "audio/ogg"


def transcribe_audio(audio_path: str | Path) -> str:
    """Transcribe a voice note or audio file using Groq Whisper or Gemini native audio."""
    path = Path(audio_path)
    if not path.exists():
        raise FileNotFoundError(f"Audio file not found: {path}")

    # 1. Primary: Groq Whisper
    if GROQ_API_KEY:
        from groq import Groq

        client = Groq(api_key=GROQ_API_KEY)
        with path.open("rb") as f:
            resp = client.audio.transcriptions.create(
                file=(path.name, f),
                model="whisper-large-v3-turbo",
            )
        return (getattr(resp, "text", "") or "").strip()

    # 2. Fallback: Gemini native audio via google-genai (works with AQ. keys)
    is_gemini = LLM_API_KEY.startswith("AQ.") or (
        LLM_MODEL.startswith("gemini-") and (not LLM_BASE_URL or "generativelanguage.googleapis.com" in LLM_BASE_URL)
    )
    if LLM_API_KEY and is_gemini:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=LLM_API_KEY)
        audio_bytes = path.read_bytes()
        mime_type = _guess_mime_type(path)
        prompt = (
            "Transcribe this voice message accurately in English (Indian restaurant finance context: "
            "Zomato, Swiggy, Koramangala, Indiranagar, Whitefield, Malleshwaram, GST, INR). "
            "Return ONLY the verbatim transcript text with no extra commentary."
        )
        resp = client.models.generate_content(
            model=LLM_MODEL,
            contents=[
                types.Part.from_bytes(data=audio_bytes, mime_type=mime_type),
                prompt,
            ],
        )
        return (getattr(resp, "text", "") or "").strip()

    # 3. Fallback: OpenAI Whisper
    if LLM_API_KEY:
        from openai import OpenAI

        kwargs = {"api_key": LLM_API_KEY}
        if LLM_BASE_URL:
            kwargs["base_url"] = LLM_BASE_URL
        client = OpenAI(**kwargs)
        with path.open("rb") as f:
            resp = client.audio.transcriptions.create(
                file=f,
                model="whisper-1",
            )
        return (getattr(resp, "text", "") or "").strip()

    raise RuntimeError(
        "No transcription provider configured. Set GROQ_API_KEY or LLM_API_KEY in .env."
    )
