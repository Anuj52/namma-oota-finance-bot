"""Phase 4 Offline Unit Tests for PDF generator, voice transcription, and Telegram bot handlers."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from src.agent import AgentResponse
from src.bot import audit_cmd, chunk_text, format_for_telegram, handle_text, reset_cmd, start_cmd
from src.pdf_generator import generate_pdf_report
from src.voice import transcribe_audio


def test_generate_pdf_report(tmp_path: Path) -> None:
    out_file = tmp_path / "test_report.pdf"
    spec = {
        "title": "Namma Oota Kitchens — Zomato October Audit",
        "subtitle": "As of 2026-11-30",
        "summary_bullets": [
            "Zomato paid ₹23,00,066.65 in October 2026",
            "POS net sales were ₹28,83,611.00",
        ],
        "table_headers": ["Outlet", "POS Net Sales", "Payout Received"],
        "table_rows": [
            ["Koramangala", "₹5,40,000.00", "₹4,30,000.00"],
            ["Whitefield", "₹4,10,000.00", "₹2,90,000.00"],
        ],
        "sources_note": "Daily sales & Aggregator payouts",
    }
    res_path = generate_pdf_report(spec, output_path=out_file)
    assert res_path.exists()
    assert res_path.stat().st_size > 500
    assert res_path.read_bytes()[:4] == b"%PDF"


def test_chunk_text() -> None:
    long_msg = "\n".join(f"Line {i}: " + ("x" * 100) for i in range(60))
    chunks = chunk_text(long_msg, max_len=3900)
    assert len(chunks) >= 2
    assert all(len(c) <= 3900 for c in chunks)


def test_format_for_telegram() -> None:
    raw = "### Summary\n* **Koramangala** made `₹24,01,319.00` (<10% drop).\n---\n*Note: Check with KAM*"
    html_out = format_for_telegram(raw)
    assert "<b>Summary</b>" in html_out
    assert "• <b>Koramangala</b>" in html_out
    assert "<code>₹24,01,319.00</code>" in html_out
    assert "&lt;10%" in html_out
    assert "──────────" in html_out
    assert "<i>Note: Check with KAM</i>" in html_out
    assert "---" not in html_out


def test_transcribe_audio_gemini_fallback(tmp_path: Path) -> None:
    audio_file = tmp_path / "note.ogg"
    audio_file.write_bytes(b"OggS_dummy_audio_bytes")

    mock_client = MagicMock()
    mock_client.models.generate_content.return_value = SimpleNamespace(
        text="How much did Zomato pay us in October?"
    )

    with (
        patch("src.voice.GROQ_API_KEY", ""),
        patch("src.voice.LLM_API_KEY", "AQ.DummyTestKey"),
        patch("src.voice.LLM_MODEL", "gemini-3.5-flash-lite"),
        patch("google.genai.Client", return_value=mock_client),
    ):
        transcript = transcribe_audio(audio_file)

    assert transcript == "How much did Zomato pay us in October?"
    mock_client.models.generate_content.assert_called_once()


def test_bot_commands_and_text_handler() -> None:
    async def _run() -> None:
        update = MagicMock()
        update.effective_chat.id = 999001
        update.message.reply_text = AsyncMock()
        update.message.text = "Which outlet did best last month?"
        ctx = MagicMock()

        await start_cmd(update, ctx)
        assert update.message.reply_text.called

        await audit_cmd(update, ctx)
        assert "Data Quality Audit Summary" in update.message.reply_text.call_args.args[0]

        await reset_cmd(update, ctx)
        assert "cleared" in update.message.reply_text.call_args.args[0].lower()

        fake_resp = AgentResponse(
            answer="Koramangala was #1 in November 2026 with ₹24,01,319.00.",
            suggest_pdf=True,
            pdf_spec={"title": "Best Outlet", "subtitle": "", "summary_bullets": [], "table_headers": [], "table_rows": [], "sources_note": ""},
        )
        status_mock = MagicMock()
        status_mock.edit_text = AsyncMock()
        status_mock.delete = AsyncMock()
        update.message.reply_text = AsyncMock(return_value=status_mock)

        with patch("src.bot.ask_agent", return_value=fake_resp):
            await handle_text(update, ctx)
        assert "Koramangala" in status_mock.edit_text.call_args.args[0]

    asyncio.run(_run())
