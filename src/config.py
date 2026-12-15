import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
OUTPUT_DIR = BASE_DIR / "output"
DATA_FILE = DATA_DIR / "Restaurant chain dummy data Sep-Nov 2026.xlsx"
FINANCE_DB = DATA_DIR / "finance.db"
STATE_DB = DATA_DIR / "state.db"

AS_OF_DATE = "2026-11-30"

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
LLM_API_KEY = os.getenv("LLM_API_KEY", "").strip()
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "").strip() or None
LLM_MODEL = os.getenv("LLM_MODEL", "gpt-4o-mini").strip() or "gpt-4o-mini"
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "").strip()
