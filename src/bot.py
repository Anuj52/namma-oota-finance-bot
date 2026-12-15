"""Phase 4: Telegram Bot interface for Namma Oota Kitchens Finance Assistant."""

from __future__ import annotations

import asyncio
import html
import logging
import re
import tempfile
import time
from pathlib import Path
from typing import Any

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    Application,
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from src.agent import AgentResponse, ask_agent
from src.config import AS_OF_DATE, FINANCE_DB, TELEGRAM_BOT_TOKEN
from src.db import clear_chat_history, get_data_quality_summary
from src.ingest import ingest_all
from src.pdf_generator import generate_pdf_report
from src.voice import transcribe_audio

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

# In-memory cache of last pdf_spec per chat_id
_LAST_PDF_SPEC: dict[str, dict[str, Any]] = {}

STARTER_QUESTIONS: list[tuple[str, str]] = [
    ("Zomato Oct Payout vs Sales", "starter:zomato_oct"),
    ("Unpaid Vendors", "starter:unpaid_vendors"),
    ("Best Outlet Last Month", "starter:best_outlet"),
    ("Overdue & Cash Impact", "starter:overdue_cash"),
]

STARTER_PROMPTS: dict[str, str] = {
    "starter:zomato_oct": "How much did Zomato pay us in October, and does it match our sales?",
    "starter:unpaid_vendors": "Which vendors haven't we paid, and how much do we owe them?",
    "starter:best_outlet": "Which outlet did best last month?",
    "starter:overdue_cash": "Which vendors are overdue, and what happens to cash if we pay them all this week?",
}


def chunk_text(text: str, max_len: int = 3900) -> list[str]:
    """Split long replies into Telegram-safe chunks at newline boundaries."""
    if len(text) <= max_len:
        return [text]
    chunks: list[str] = []
    remaining = text
    while len(remaining) > max_len:
        split_idx = remaining.rfind("\n", 0, max_len)
        if split_idx <= 0:
            split_idx = max_len
        chunks.append(remaining[:split_idx].strip())
        remaining = remaining[split_idx:].strip()
    if remaining:
        chunks.append(remaining)
    return chunks


def format_for_telegram(text: str) -> str:
    """Convert Markdown bold/italic/headers/dividers/inline-code into safe Telegram HTML."""
    escaped = html.escape(text)
    escaped = re.sub(r"^-{3,}\s*$", "──────────", escaped, flags=re.MULTILINE)
    escaped = re.sub(r"^\*\s+", "• ", escaped, flags=re.MULTILINE)
    escaped = re.sub(r"^#{1,6}\s+(.+)$", r"<b>\1</b>", escaped, flags=re.MULTILINE)
    escaped = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", escaped)
    escaped = re.sub(r"\*([^*\n]+?)\*", r"<i>\1</i>", escaped)
    escaped = re.sub(r"`([^`\n]+)`", r"<code>\1</code>", escaped)
    return escaped


def _starter_keyboard() -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(label, callback_data=cb)] for label, cb in STARTER_QUESTIONS]
    return InlineKeyboardMarkup(rows)


async def _send_agent_response(
    chat_id: str,
    reply_target: Any,
    resp: AgentResponse,
    status_msg: Any | None = None,
) -> None:
    if resp.pdf_spec:
        _LAST_PDF_SPEC[chat_id] = resp.pdf_spec

    chunks = chunk_text(resp.answer)
    reply_markup = None
    if resp.suggest_pdf:
        reply_markup = InlineKeyboardMarkup(
            [[InlineKeyboardButton("Download PDF Report", callback_data="pdf:generate")]]
        )

    if status_msg is not None and len(chunks) == 1:
        formatted = format_for_telegram(chunks[0])
        try:
            await status_msg.edit_text(formatted, parse_mode="HTML", reply_markup=reply_markup)
            return
        except Exception:
            try:
                await status_msg.edit_text(chunks[0], reply_markup=reply_markup)
                return
            except Exception:
                pass

    if status_msg is not None:
        try:
            await status_msg.delete()
        except Exception:
            pass

    for idx, part in enumerate(chunks):
        is_last = idx == len(chunks) - 1
        formatted = format_for_telegram(part)
        try:
            await reply_target.reply_text(
                formatted,
                parse_mode="HTML",
                reply_markup=reply_markup if is_last else None,
            )
        except Exception:
            await reply_target.reply_text(
                part,
                reply_markup=reply_markup if is_last else None,
            )


async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    welcome = (
        f"Welcome to Namma Oota Kitchens Finance Assistant (Data as of {AS_OF_DATE}).\n\n"
        "Ask me anything about sales, Zomato/Swiggy payouts, vendor payables, catering, "
        "petty cash, or bank cash flow—by text or voice note.\n\n"
        "Commands: /pdf, /audit, /reset, /help\n"
        "Or tap a starter question below:"
    )
    await update.message.reply_text(welcome, reply_markup=_starter_keyboard())


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    await update.message.reply_text(
        "Available commands:\n"
        "/start - Show starter questions\n"
        "/pdf - Export the latest breakdown as a PDF report\n"
        "/audit - Show messy-data & data quality summary\n"
        "/reset - Clear conversation memory\n"
        "/help - Show this help message\n\n"
        "You can also send a voice note or type any finance question."
    )


async def reset_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    chat_id = str(update.effective_chat.id)
    clear_chat_history(chat_id)
    _LAST_PDF_SPEC.pop(chat_id, None)
    await update.message.reply_text("Conversation memory cleared.")


async def audit_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    rows = await asyncio.to_thread(get_data_quality_summary)
    if not rows:
        await update.message.reply_text("No entries found in data_quality_log.")
        return
    total = sum(r["issue_count"] for r in rows)
    lines = [f"Data Quality Audit Summary ({total} logged items):"]
    for r in rows[:15]:
        lines.append(f"- [{r['severity'].upper()}] {r['source_sheet']} | {r['issue_type']}: {r['issue_count']}")
    await update.message.reply_text("\n".join(lines))


async def _send_pdf_for_chat(chat_id: str, reply_target: Any) -> None:
    spec = _LAST_PDF_SPEC.get(chat_id)
    if not spec:
        resp = await asyncio.to_thread(
            ask_agent,
            chat_id,
            "Prepare a PDF report summarizing our most recent discussion (or overall unpaid vendors and cash position if no prior topic).",
        )
        spec = resp.pdf_spec
        if not spec:
            spec = {
                "title": "Namma Oota Kitchens - Finance Summary",
                "subtitle": f"As of {AS_OF_DATE}",
                "summary_bullets": [resp.answer[:300]],
                "table_headers": [],
                "table_rows": [],
                "sources_note": "Generated from finance.db",
            }
        _LAST_PDF_SPEC[chat_id] = spec

    pdf_path = await asyncio.to_thread(generate_pdf_report, spec)
    try:
        with pdf_path.open("rb") as f:
            await reply_target.reply_document(document=f, filename=pdf_path.name)
    finally:
        pdf_path.unlink(missing_ok=True)


async def pdf_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    chat_id = str(update.effective_chat.id)
    await update.message.reply_text("Generating PDF report...")
    await _send_pdf_for_chat(chat_id, update.message)


def _make_status_callback(status_msg: Any, loop: asyncio.AbstractEventLoop):
    """Create a thread-safe callback that updates the Telegram status message from worker threads."""
    def _cb(text: str) -> None:
        try:
            asyncio.run_coroutine_threadsafe(status_msg.edit_text(text), loop)
        except Exception:
            pass
    return _cb


async def _run_question_with_status(chat_id: str, reply_target: Any, prompt: str) -> None:
    status_msg = await reply_target.reply_text("⏳ Querying Namma Oota database...")
    loop = asyncio.get_running_loop()
    on_status = _make_status_callback(status_msg, loop)

    stream_buf: list[str] = []
    last_edit = {"t": 0.0, "text": ""}

    def _on_token(delta: str) -> None:
        stream_buf.append(delta)
        now = time.monotonic()
        if now - last_edit["t"] < 0.9:
            return
        preview = "".join(stream_buf).strip()
        if not preview or preview == last_edit["text"]:
            return
        last_edit["t"] = now
        last_edit["text"] = preview
        clipped = preview[:3850] + ("..." if len(preview) > 3850 else "")
        try:
            asyncio.run_coroutine_threadsafe(status_msg.edit_text(clipped), loop)
        except Exception:
            pass

    resp = await asyncio.to_thread(ask_agent, chat_id, prompt, on_status=on_status, on_token=_on_token)
    await _send_agent_response(chat_id, reply_target, resp, status_msg=status_msg)


async def handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query or not query.data:
        return
    await query.answer()
    chat_id = str(update.effective_chat.id)
    data = query.data

    if data == "pdf:generate":
        await query.message.reply_text("Generating PDF report...")
        await _send_pdf_for_chat(chat_id, query.message)
        return

    prompt = STARTER_PROMPTS.get(data)
    if prompt:
        await _run_question_with_status(chat_id, query.message, prompt)


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.message.text:
        return
    chat_id = str(update.effective_chat.id)
    user_text = update.message.text.strip()
    if not user_text:
        return
    await _run_question_with_status(chat_id, update.message, user_text)


async def handle_voice(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    voice_obj = update.message.voice or update.message.audio
    if not voice_obj:
        return

    chat_id = str(update.effective_chat.id)
    tg_file = await context.bot.get_file(voice_obj.file_id)

    with tempfile.TemporaryDirectory() as tmpdir:
        audio_path = Path(tmpdir) / "voice_note.ogg"
        await tg_file.download_to_drive(custom_path=str(audio_path))
        try:
            transcript = await asyncio.to_thread(transcribe_audio, audio_path)
        except Exception as exc:
            await update.message.reply_text(f"Could not transcribe voice note: {exc}")
            return

    if not transcript:
        await update.message.reply_text("Voice note was empty or could not be understood.")
        return

    await update.message.reply_text(f"Transcript: \"{transcript}\"")
    await _run_question_with_status(chat_id, update.message, transcript)


def ensure_databases() -> None:
    """Auto-run ETL ingestion if finance.db is missing (e.g., fresh cloud deploy)."""
    if not FINANCE_DB.exists():
        logger.info("finance.db not found; running ingest_all()...")
        ingest_all()


def build_application(token: str | None = None) -> Application:
    tok = (token or TELEGRAM_BOT_TOKEN).strip()
    if not tok or tok == "your_botfather_token_here":
        raise RuntimeError("TELEGRAM_BOT_TOKEN is not configured in .env.")
    app = ApplicationBuilder().token(tok).build()
    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(CommandHandler("help", help_cmd))
    app.add_handler(CommandHandler("reset", reset_cmd))
    app.add_handler(CommandHandler("audit", audit_cmd))
    app.add_handler(CommandHandler("pdf", pdf_cmd))
    app.add_handler(CallbackQueryHandler(handle_callback))
    app.add_handler(MessageHandler(filters.VOICE | filters.AUDIO, handle_voice))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    return app


def main() -> None:
    ensure_databases()
    app = build_application()
    logger.info("Starting Namma Oota Kitchens Telegram Bot...")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
