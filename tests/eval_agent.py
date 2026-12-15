"""Phase 3 Live End-to-End Evaluation Script (requires LLM_API_KEY in .env)."""

from __future__ import annotations

import sys
import time
from pathlib import Path

from src.agent import ask_agent
from src.config import LLM_API_KEY, LLM_MODEL
from src.db import clear_chat_history

REPORT_PATH = Path(__file__).resolve().parent / "last_eval_report.txt"


def _contains_any(text: str, candidates: list[str]) -> bool:
    low = text.lower()
    return any(c.lower() in low for c in candidates)


def main() -> int:
    if not LLM_API_KEY or LLM_API_KEY == "your_llm_api_key_here":
        print("LLM_API_KEY is not configured in .env.")
        print("To run live agent evaluation:")
        print("  1. Copy .env.example to .env and set LLM_API_KEY (and optional LLM_BASE_URL, LLM_MODEL).")
        print("  2. Run: python -m tests.eval_agent")
        return 0

    cases = [
        {
            "name": "Baseline 1: Zomato October payout vs sales",
            "chat_id": "eval_b1",
            "turns": ["How much did Zomato pay us in October, and does it match our sales?"],
            "checks": [
                (["23,00,066.65", "2300066.65"], "Zomato Oct payout ₹23,00,066.65"),
                (["28,83,611", "2883611"], "Zomato Oct POS net sales ₹28,83,611"),
                (["whitefield"], "Whitefield gap/missing/short"),
                (["malleshwaram"], "Malleshwaram missing payout"),
            ],
        },
        {
            "name": "Baseline 2: Unpaid vendors",
            "chat_id": "eval_b2",
            "turns": ["Which vendors haven't we paid, and how much do we owe them?"],
            "checks": [
                (["41"], "41 unpaid vendors"),
                (["42,11,215.50", "4211215.50"], "Total payable ₹42,11,215.50"),
            ],
        },
        {
            "name": "Baseline 3: Best outlet last month",
            "chat_id": "eval_b3",
            "turns": ["Which outlet did best last month?"],
            "checks": [
                (["koramangala"], "Koramangala #1"),
                (["24,01,319", "2401319"], "Nov net sales ₹24,01,319"),
                (["november 2026", "nov-2026", "nov 2026"], "Explicit November 2026"),
            ],
        },
        {
            "name": "Bonus 1: Zomato Oct payout vs sales by outlet",
            "chat_id": "eval_bonus1",
            "turns": ["Compare Zomato payouts to sales for each outlet in October. Which gap is biggest?"],
            "checks": [
                (["whitefield"], "Whitefield #1 biggest gap"),
                (["malleshwaram"], "Malleshwaram #2"),
            ],
        },
        {
            "name": "Bonus 2: Overdue vendors & cash impact",
            "chat_id": "eval_bonus2",
            "turns": ["Which vendors are overdue, and what happens to cash if we pay them all this week?"],
            "checks": [
                (["31"], "31 overdue vendors"),
                (["18,60,082.70", "1860082.70"], "Overdue total ₹18,60,082.70"),
                (["1,91,65,031.95", "19165031.95"], "Closing cash ₹1,91,65,031.95"),
                (["1,73,04,949.25", "17304949.25"], "Remaining cash ₹1,73,04,949.25"),
                (["salary", "rent"], "Flags week-1 salary/rent"),
            ],
        },
        {
            "name": "Memory Follow-up: Zomato Oct -> breakdown by outlet + short receipt",
            "chat_id": "eval_mem",
            "turns": [
                "How much did Zomato pay us in October?",
                "Break that down by outlet and tell me which one had a short receipt.",
            ],
            "checks": [
                (["whitefield"], "Identifies Whitefield"),
                (["1,200", "1200"], "Identifies ₹1,200 short receipt"),
            ],
        },
    ]

    report_lines = [f"LIVE EVAL REPORT (model={LLM_MODEL})", "=" * 60]
    passed = 0

    for case in cases:
        clear_chat_history(case["chat_id"])
        t0 = time.time()
        resp = None
        total_turns = 0
        total_sql = 0
        for turn_msg in case["turns"]:
            resp = ask_agent(case["chat_id"], turn_msg)
            total_turns += resp.llm_turns
            total_sql += len(resp.sql_traces)
        elapsed = time.time() - t0

        assert resp is not None
        failed_checks = []
        for candidates, desc in case["checks"]:
            if not _contains_any(resp.answer, candidates):
                failed_checks.append(desc)

        ok = len(failed_checks) == 0
        if ok:
            passed += 1
        status = "PASS" if ok else f"FAIL ({', '.join(failed_checks)})"
        print(f"[{status}] {case['name']} ({elapsed:.1f}s | {total_turns} turns | {total_sql} SQL)")

        report_lines.append(f"\n## {case['name']} -> {status} ({elapsed:.1f}s | {total_turns} turns | {total_sql} SQL)")
        for tr in resp.sql_traces:
            report_lines.append(f"  SQL [{tr['purpose']}] ok={tr['ok']} rows={tr['row_count']}: {tr['query']}")
        report_lines.append(f"  Answer:\n{resp.answer}\n")
        clear_chat_history(case["chat_id"])

    summary = f"\nScorecard: {passed}/{len(cases)} PASSED"
    print(summary)
    report_lines.append(summary)
    REPORT_PATH.write_text("\n".join(report_lines), encoding="utf-8")
    print(f"Saved report: {REPORT_PATH}")
    return 0 if passed == len(cases) else 1


if __name__ == "__main__":
    sys.exit(main())
