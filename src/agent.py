"""Phase 3: Grounded Text-to-SQL Reasoning Agent with Memory & Provenance (OpenAI + Native Gemini)."""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from openai import OpenAI

from src.config import AS_OF_DATE, LLM_API_KEY, LLM_BASE_URL, LLM_MODEL
from src.db import (
    append_chat_message,
    auto_warnings_for_queries,
    clear_chat_history,
    get_chat_history,
    get_schema_context,
    run_readonly_batch,
    run_readonly_query,
)
from src.formatting import format_inr, summarize_sql_sources

MAX_TOOL_ITERATIONS = 12


@dataclass
class AgentResponse:
    answer: str
    sql_traces: list[dict[str, Any]] = field(default_factory=list)
    warnings_checked: list[dict[str, Any]] = field(default_factory=list)
    suggest_pdf: bool = False
    pdf_spec: dict[str, Any] | None = None
    llm_turns: int = 0


_OPENAI_CLIENTS: dict[tuple[str, str | None], OpenAI] = {}
_GEMINI_CLIENTS: dict[tuple[str, str | None], Any] = {}
_UNSUPPORTED_THINKING_MODELS: set[str] = set()


TOOLS_SCHEMA: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "run_sql_batch",
            "description": (
                "Execute multiple independent read-only SQLite SELECT/WITH queries in ONE turn. "
                "Prefer this over multiple sequential run_sql calls. Auto-attaches relevant data_quality_log warnings."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "queries": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "name": {"type": "string", "description": "Short label for this query."},
                                "query": {"type": "string", "description": "Valid SQLite SELECT or WITH query."},
                            },
                            "required": ["name", "query"],
                        },
                    }
                },
                "required": ["queries"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_sql",
            "description": (
                "Execute a read-only SQLite SELECT or WITH query against finance.db. "
                "Always compute sums, differences, and percentages in SQL with ROUND(..., 2)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Valid SQLite SELECT or WITH query."},
                    "purpose": {"type": "string", "description": "Short label describing what this query checks."},
                },
                "required": ["query", "purpose"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "check_data_quality",
            "description": (
                "Search data_quality_log for messy-data warnings, normalizations, missing refs/GSTINs, "
                "short/unreceived aggregator payouts, or variance anomalies matching keywords."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "keywords": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Keywords to search across sheet, issue_type, raw_value, normalized_value, and details.",
                    }
                },
                "required": ["keywords"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "prepare_pdf_report",
            "description": (
                "Capture a structured PDF report specification when the user explicitly requests a PDF/report/export "
                "or when presenting a large multi-outlet / multi-vendor table breakdown."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "subtitle": {"type": "string"},
                    "summary_bullets": {"type": "array", "items": {"type": "string"}},
                    "table_headers": {"type": "array", "items": {"type": "string"}},
                    "table_rows": {
                        "type": "array",
                        "items": {"type": "array", "items": {"type": "string"}},
                    },
                    "sources_note": {"type": "string"},
                },
                "required": ["title", "subtitle", "summary_bullets", "table_headers", "table_rows", "sources_note"],
            },
        },
    },
]


def build_system_prompt() -> str:
    """Build the finance-grade system prompt grounded with live SQLite schema & enums."""
    schema_context = get_schema_context()
    return f"""You are the AI Finance Assistant for Namma Oota Kitchens (Bengaluru restaurant chain: 8 outlets BLR01-BLR08 + Central Kitchen CK).

{schema_context}

=== STRICT ACCURACY & 2-TURN EXECUTION PROTOCOL ===
1. Every number in your final answer MUST come directly from `run_sql_batch` / `run_sql` output in this turn (or verified figures in recent chat history). Copy exact figures verbatim down to exact paise (`.XX`) using the provided `inr_formatted` map whenever present; never mentally add, drop, or re-type digits.
2. NEVER compute sums, differences, or percentages mentally—compute them in SQL with `ROUND(..., 2)` (including `ROUND(SUM(payout_expected - COALESCE(amount_received, 0)), 2)`), and verify `Expected - Actual == sum of listed variances` before answering.
3. **Strict 2-Turn Execution:**
   - Prefer the 4 live views (`v_monthly_outlet_sales`, `v_aggregator_reconciliation`, `v_vendor_payables_live`, `v_bank_cashflow_summary`).
   - Turn 1: Fire ONE `run_sql_batch` containing ALL needed queries (2–4 queries max). Use the auto-attached `auto_data_warnings` instead of calling `check_data_quality`.
   - Turn 2: Output the final answer directly (no extra verification turns unless a SQL error occurred).
4. Locked temporal anchors:
   - Dataset period: 2026-09-01 to 2026-11-30. As-of date ("today"): {AS_OF_DATE}.
   - "last month" = Nov-2026 (always state `November 2026` explicitly).
   - "this week" (cash-flow planning) = 2026-12-01 to 2026-12-07 (first week after closing bank balance on {AS_OF_DATE}).
4. Canonical joins & messy-data rules:
   - Always group vendors by `vendor_id` + canonical `vendor_name`—NEVER group by `raw_vendor_name` ("Green Valley" maps to 3 vendors, "Shree Balaji" maps to 2 vendors).
   - Always group outlets by `outlet_code` + canonical `outlet_name`.
   - Call `check_data_quality` whenever answering questions about aggregators, vendors, petty cash, or cash-UPI variance so relevant messy-data issues are surfaced transparently.

=== DOMAIN-SPECIFIC ANALYTICAL PLAYBOOKS ===
- **Aggregator Payouts vs. Sales (Zomato / Swiggy):**
  1. Query `daily_sales` (or `v_monthly_outlet_sales`) for POS sales in the target month (`net_sales`, `gross_sales`, `discounts`, `gst_5pct`, `total_billed`, `aggregator_commission`, `gst_on_commission`, `penalties`). Your final reply MUST explicitly state the exact POS `net_sales` figure (e.g., `₹28,83,611.00`) alongside `gross_sales` and `total_billed`.
  2. When comparing by outlet, NEVER join `daily_sales` directly to `aggregator_payouts` on `outlet_code` (causes many-to-many row multiplication)—always aggregate each table in its own CTE first, then join the CTEs on `outlet_code`.
  2. Query `aggregator_payouts` by `payout_month` (e.g. `'2026-10'`) AND inspect `period_from`..`period_to` overlap, `commission`, `gst_on_commission`, `ads_promotions`, `penalties`, `tds_194o`, `payout_expected`, `amount_received`, `status`, `remarks`.
  4. Explain the 3 drivers of the gap: (a) weekly settlement cut-off timing mismatch, (b) deductions (commission, 18% GST on commission, ads/promotions which don't appear in POS, penalties, TDS 194-O), and (c) actual cash anomalies—ALWAYS query and name every individual `Not received` and `Short received` settlement (`settlement_id`, `outlet_name`, `payout_expected`, `amount_received`, `difference`, `remarks`).
  5. Whenever generating an outlet payout breakdown (chat or `/pdf`), ALWAYS compute the `Difference` / variance column as `ROUND(SUM(net_variance), 2)` (i.e. `COALESCE(amount_received, 0) - payout_expected`) rather than raw `SUM(difference)` (which is `NULL`/`0` on `Not received` rows).
  4. Cross-verify cash received against `bank_statement` (`category = 'Zomato NEFT'` or `'Swiggy NEFT'`).
- **Unpaid / Overdue Vendors & Cash-Flow Impact:**
  - Always include `COUNT(DISTINCT vendor_id)` for total unpaid vendors (`balance_due > 0`), and strictly overdue = `balance_due > 0 AND due_date < '{AS_OF_DATE}'` (use `overdue_bucket` / `days_overdue_as_of_nov30`). Mention bills due on `{AS_OF_DATE}` (`Not yet due` per aging) separately if relevant.
  - For cash impact ("what happens to cash if we pay them all this week?"): query the closing `balance` from `bank_statement` (`ORDER BY id DESC LIMIT 1`), compute post-payment cash balance in SQL, AND ALWAYS state the exact post-overdue cash balance (`closing_balance - overdue_total`, e.g. to 2 decimal places) BEFORE showing the combined impact with recurring week-1 fixed outflows (`category IN ('Bulk Salary', 'SI-Rent')` in `2026-11-01`..`2026-11-07`).
- **Outlet Performance ("which outlet did best last month?"):**
  - Rank all 8 outlets in `Nov-2026` by `net_sales`, showing `orders`, core non-catering vs. catering (`catering_invoices`) if relevant, and `Oct-2026` -> `Nov-2026` MoM % change, leading clearly with #1.

=== CONCISE EXECUTIVE OUTPUT & PROVENANCE FOOTER ===
- Lead with the headline numbers in 1–2 sentences.
- Format all INR amounts in strict Indian numbering (3 digits before decimal, then groups of 2: e.g., `₹1,04,692.65`, `₹24,20,192.77` — NEVER `₹10,4692.65`).
- Keep formatting clean and mobile-friendly (concise bold labels and bullets; no wide Markdown tables).
- For long entity lists (e.g., 41 unpaid or 31 overdue vendors), list ONLY the **Top 8–10 by amount**, add a `"Remaining X vendors: ₹..."` line, and mention `/pdf` for the complete table—NEVER dump 30+ rows into chat unless explicitly asked.
- End with a crisp 2–3 line **Sources & Data Notes** footer (Excel `source_sheet` tabs/row counts, date window / `as_of`, and relevant messy-data warnings)."""


def _execute_check_data_quality(keywords: list[str]) -> dict[str, Any]:
    """Query data_quality_log matching any of the provided keywords."""
    clean_kws = [re.sub(r"[^a-zA-Z0-9 _\-/.]", "", k).strip() for k in keywords if k and k.strip()]
    if not clean_kws:
        sql = """
            SELECT source_sheet, source_row, issue_type, severity, raw_value, normalized_value, details
            FROM data_quality_log
            ORDER BY CASE severity WHEN 'critical' THEN 1 WHEN 'warning' THEN 2 ELSE 3 END, id
            LIMIT 25
        """
    else:
        clauses = []
        for kw in clean_kws[:6]:
            safe = kw.replace("'", "''")
            clauses.append(
                f"(source_sheet LIKE '%{safe}%' OR issue_type LIKE '%{safe}%' "
                f"OR COALESCE(raw_value, '') LIKE '%{safe}%' OR COALESCE(normalized_value, '') LIKE '%{safe}%' "
                f"OR COALESCE(details, '') LIKE '%{safe}%')"
            )
        where_sql = " OR ".join(clauses)
        sql = f"""
            SELECT source_sheet, source_row, issue_type, severity, raw_value, normalized_value, details
            FROM data_quality_log
            WHERE {where_sql}
            ORDER BY CASE severity WHEN 'critical' THEN 1 WHEN 'warning' THEN 2 ELSE 3 END, id
            LIMIT 30
        """
    res = run_readonly_query(sql, max_rows=30)
    return {"ok": True, "rows": res["rows"], "row_count": res["row_count"]}


def _build_inr_map(rows_list: list[dict[str, Any]]) -> dict[str, str]:
    """Build a compact raw_number -> Indian-formatted INR lookup so the LLM never misplaces commas."""
    inr_map: dict[str, str] = {}
    for row in rows_list:
        for k, v in row.items():
            if isinstance(v, (int, float)) and not isinstance(v, bool) and abs(v) >= 1000:
                if any(tok in k.lower() for tok in ("row", "cnt", "count", "orders", "days", "pax", "seats")):
                    continue
                inr_map[str(v)] = format_inr(v)
    return inr_map


def _dispatch_tool_call(
    fn_name: str,
    args: dict[str, Any],
    sql_traces: list[dict[str, Any]],
    warnings_checked: list[dict[str, Any]],
    state: dict[str, Any],
) -> dict[str, Any]:
    """Shared deterministic tool dispatcher for both OpenAI and Gemini SDKs."""
    if fn_name == "run_sql_batch":
        raw_queries = args.get("queries", [])
        if not isinstance(raw_queries, list) or not raw_queries:
            return {"ok": False, "error": "queries must be a non-empty list."}
        batch_res = run_readonly_batch(raw_queries)
        sql_texts: list[str] = []
        all_rows: list[dict[str, Any]] = []
        for item in batch_res["results"]:
            sql_texts.append(item["query"])
            if item["ok"]:
                state["max_rows_seen"] = max(state["max_rows_seen"], item["row_count"])
                all_rows.extend(item["rows"])
            sql_traces.append({
                "purpose": item["name"],
                "query": item["query"],
                "ok": item["ok"],
                "row_count": item["row_count"],
                "error": item["error"],
            })
        auto_w = auto_warnings_for_queries(sql_texts)
        warnings_checked.extend(auto_w)
        return {
            "ok": batch_res["error_count"] == 0,
            **batch_res,
            "inr_formatted": _build_inr_map(all_rows),
            "auto_data_warnings": auto_w,
        }

    if fn_name == "run_sql":
        query = str(args.get("query", ""))
        purpose = str(args.get("purpose", "SQL query"))
        try:
            res = run_readonly_query(query)
            state["max_rows_seen"] = max(state["max_rows_seen"], res["row_count"])
            sql_traces.append({
                "purpose": purpose,
                "query": query,
                "ok": True,
                "row_count": res["row_count"],
                "error": None,
            })
            auto_w = auto_warnings_for_queries([query])
            warnings_checked.extend(auto_w)
            return {
                "ok": True,
                **res,
                "inr_formatted": _build_inr_map(res["rows"]),
                "auto_data_warnings": auto_w,
            }
        except Exception as exc:
            sql_traces.append({
                "purpose": purpose,
                "query": query,
                "ok": False,
                "row_count": 0,
                "error": str(exc),
            })
            return {"ok": False, "error": str(exc)}

    if fn_name == "check_data_quality":
        kws = args.get("keywords", [])
        try:
            dq_res = _execute_check_data_quality(kws if isinstance(kws, list) else [])
            warnings_checked.extend(dq_res["rows"])
            return dq_res
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    if fn_name == "prepare_pdf_report":
        state["pdf_spec"] = {
            "title": args.get("title", "Financial Report"),
            "subtitle": args.get("subtitle", ""),
            "summary_bullets": args.get("summary_bullets", []),
            "table_headers": args.get("table_headers", []),
            "table_rows": args.get("table_rows", []),
            "sources_note": args.get("sources_note", summarize_sql_sources(sql_traces)),
        }
        return {"ok": True, "status": "pdf_spec_captured"}

    return {"ok": False, "error": f"Unknown tool: {fn_name}"}


def _should_use_gemini_native(model: str, client: Any | None) -> bool:
    """Detect whether to use google-genai native SDK vs OpenAI SDK."""
    if client is not None:
        return hasattr(client, "models") and hasattr(client.models, "generate_content")
    if LLM_API_KEY.startswith("AQ."):
        return True
    if model.startswith("gemini-") and (not LLM_BASE_URL or "generativelanguage.googleapis.com" in LLM_BASE_URL):
        return True
    return False


def _get_default_openai_client() -> OpenAI:
    if not LLM_API_KEY:
        raise RuntimeError(
            "LLM_API_KEY is not set. Add LLM_API_KEY (and optional LLM_BASE_URL, LLM_MODEL) to .env."
        )
    key = (LLM_API_KEY, LLM_BASE_URL)
    if key not in _OPENAI_CLIENTS:
        kwargs: dict[str, Any] = {"api_key": LLM_API_KEY}
        if LLM_BASE_URL:
            kwargs["base_url"] = LLM_BASE_URL
        _OPENAI_CLIENTS[key] = OpenAI(**kwargs)
    return _OPENAI_CLIENTS[key]


def _get_default_gemini_client() -> Any:
    if not LLM_API_KEY:
        raise RuntimeError("LLM_API_KEY is not set in .env.")
    key = (LLM_API_KEY, LLM_BASE_URL)
    if key not in _GEMINI_CLIENTS:
        from google import genai
        _GEMINI_CLIENTS[key] = genai.Client(api_key=LLM_API_KEY)
    return _GEMINI_CLIENTS[key]


def _build_gemini_tools() -> Any:
    from google.genai import types
    declarations = [
        types.FunctionDeclaration(
            name=t["function"]["name"],
            description=t["function"]["description"],
            parameters_json_schema=t["function"]["parameters"],
        )
        for t in TOOLS_SCHEMA
    ]
    return types.Tool(function_declarations=declarations)


def _call_with_retry(fn: Any, *args: Any, **kwargs: Any) -> Any:
    """Retry transient 429 rate-limit and 503 unavailable errors with backoff."""
    delays = [20, 30, 45]
    for attempt in range(len(delays) + 1):
        try:
            return fn(*args, **kwargs)
        except Exception as exc:
            msg = str(exc)
            is_429 = "429" in msg or "RESOURCE_EXHAUSTED" in msg
            is_503 = "503" in msg or "UNAVAILABLE" in msg
            if (is_429 or is_503) and attempt < len(delays):
                wait_s = delays[attempt] if is_429 else 5
                time.sleep(wait_s)
                continue
            raise


def _notify_status(on_status: Callable[[str], None] | None, msg: str) -> None:
    if on_status is not None:
        try:
            on_status(msg)
        except Exception:
            pass


def _build_gemini_config(system_prompt: str, tools: list[Any], thinking_budget: int | None = 0) -> Any:
    from google.genai import types

    if thinking_budget is not None and hasattr(types, "ThinkingConfig"):
        try:
            return types.GenerateContentConfig(
                system_instruction=system_prompt,
                tools=tools,
                thinking_config=types.ThinkingConfig(thinking_budget=thinking_budget),
            )
        except Exception:
            pass
    return types.GenerateContentConfig(
        system_instruction=system_prompt,
        tools=tools,
    )


def _run_gemini_loop(
    chat_id: str,
    user_message: str,
    history: list[dict[str, str]],
    llm_client: Any,
    llm_model: str,
    sql_traces: list[dict[str, Any]],
    warnings_checked: list[dict[str, Any]],
    state: dict[str, Any],
    on_status: Callable[[str], None] | None = None,
    on_token: Callable[[str], None] | None = None,
) -> AgentResponse:
    from google.genai import types

    sys_prompt = build_system_prompt()
    tools = [_build_gemini_tools()]
    budget = None if llm_model in _UNSUPPORTED_THINKING_MODELS else 0
    config = _build_gemini_config(sys_prompt, tools, thinking_budget=budget)

    contents: list[Any] = []
    for h in history:
        role = "model" if h["role"] == "assistant" else "user"
        contents.append(types.Content(role=role, parts=[types.Part.from_text(text=h["content"])]))
    contents.append(types.Content(role="user", parts=[types.Part.from_text(text=user_message)]))

    llm_turns = 0
    for _ in range(MAX_TOOL_ITERATIONS):
        llm_turns += 1
        use_stream = (
            on_token is not None
            and len(sql_traces) > 0
            and hasattr(llm_client.models, "generate_content_stream")
        )

        if use_stream:
            stream_text_parts: list[str] = []
            stream_fn_calls: list[Any] = []
            last_candidate_content: Any = None
            try:
                stream_iter = _call_with_retry(
                    llm_client.models.generate_content_stream,
                    model=llm_model,
                    contents=contents,
                    config=config,
                )
            except Exception as exc:
                err_str = str(exc).lower()
                if ("thinking" in err_str or "invalid_argument" in err_str or "400" in err_str) and getattr(config, "thinking_config", None) is not None:
                    _UNSUPPORTED_THINKING_MODELS.add(llm_model)
                    config = _build_gemini_config(sys_prompt, tools, thinking_budget=None)
                    stream_iter = _call_with_retry(
                        llm_client.models.generate_content_stream,
                        model=llm_model,
                        contents=contents,
                        config=config,
                    )
                else:
                    raise

            for chunk in stream_iter:
                chunk_fcs = getattr(chunk, "function_calls", None) or []
                if chunk_fcs:
                    stream_fn_calls.extend(chunk_fcs)
                if getattr(chunk, "candidates", None):
                    last_candidate_content = chunk.candidates[0].content
                delta = getattr(chunk, "text", None)
                if delta:
                    stream_text_parts.append(delta)
                    _notify_status(on_token, delta)

            if not stream_fn_calls:
                answer = "".join(stream_text_parts).strip() or "I could not generate a response from the database."
                append_chat_message(chat_id, "user", user_message)
                append_chat_message(chat_id, "assistant", answer)
                user_wants_pdf = bool(re.search(r"\b(pdf|report|export|word)\b", user_message, re.IGNORECASE))
                suggest_pdf = bool(state["pdf_spec"] is not None or user_wants_pdf or state["max_rows_seen"] > 6)
                return AgentResponse(
                    answer=answer,
                    sql_traces=sql_traces,
                    warnings_checked=warnings_checked,
                    suggest_pdf=suggest_pdf,
                    pdf_spec=state["pdf_spec"],
                    llm_turns=llm_turns,
                )
            fn_calls = stream_fn_calls
            resp_content = last_candidate_content
        else:
            try:
                resp = _call_with_retry(
                    llm_client.models.generate_content,
                    model=llm_model,
                    contents=contents,
                    config=config,
                )
            except Exception as exc:
                err_str = str(exc).lower()
                if ("thinking" in err_str or "invalid_argument" in err_str or "400" in err_str) and getattr(config, "thinking_config", None) is not None:
                    _UNSUPPORTED_THINKING_MODELS.add(llm_model)
                    config = _build_gemini_config(sys_prompt, tools, thinking_budget=None)
                    resp = _call_with_retry(
                        llm_client.models.generate_content,
                        model=llm_model,
                        contents=contents,
                        config=config,
                    )
                else:
                    raise
            fn_calls = getattr(resp, "function_calls", None) or []
            resp_content = resp.candidates[0].content if getattr(resp, "candidates", None) else None

            if not fn_calls:
                answer = (getattr(resp, "text", None) or "").strip()
                if not answer:
                    answer = "I could not generate a response from the database."
                append_chat_message(chat_id, "user", user_message)
                append_chat_message(chat_id, "assistant", answer)

                user_wants_pdf = bool(re.search(r"\b(pdf|report|export|word)\b", user_message, re.IGNORECASE))
                suggest_pdf = bool(state["pdf_spec"] is not None or user_wants_pdf or state["max_rows_seen"] > 6)
                return AgentResponse(
                    answer=answer,
                    sql_traces=sql_traces,
                    warnings_checked=warnings_checked,
                    suggest_pdf=suggest_pdf,
                    pdf_spec=state["pdf_spec"],
                    llm_turns=llm_turns,
                )

        # Preserve model's function-call turn (including any thought signatures)
        if resp_content is not None:
            contents.append(resp_content)

        fn_response_parts = []
        for fc in fn_calls:
            args = dict(fc.args) if getattr(fc, "args", None) else {}
            tool_out = _dispatch_tool_call(fc.name, args, sql_traces, warnings_checked, state)
            fn_response_parts.append(
                types.Part.from_function_response(
                    name=fc.name,
                    response=json.loads(json.dumps(tool_out, default=str)),
                )
            )
        if sql_traces:
            _notify_status(on_status, f"📊 Verified {len(sql_traces)} SQL queries — drafting answer...")
        contents.append(types.Content(role="user", parts=fn_response_parts))

    return AgentResponse(
        answer="Unable to complete analysis within the maximum tool-call limit. Please narrow your question.",
        sql_traces=sql_traces,
        warnings_checked=warnings_checked,
        suggest_pdf=False,
        pdf_spec=state["pdf_spec"],
        llm_turns=llm_turns,
    )


def _run_openai_loop(
    chat_id: str,
    user_message: str,
    history: list[dict[str, str]],
    llm_client: OpenAI,
    llm_model: str,
    sql_traces: list[dict[str, Any]],
    warnings_checked: list[dict[str, Any]],
    state: dict[str, Any],
    on_status: Callable[[str], None] | None = None,
) -> AgentResponse:
    messages: list[dict[str, Any]] = [{"role": "system", "content": build_system_prompt()}]
    for h in history:
        messages.append({"role": h["role"], "content": h["content"]})
    messages.append({"role": "user", "content": user_message})

    llm_turns = 0
    for _ in range(MAX_TOOL_ITERATIONS):
        llm_turns += 1
        resp = _call_with_retry(
            llm_client.chat.completions.create,
            model=llm_model,
            messages=messages,
            tools=TOOLS_SCHEMA,
            tool_choice="auto",
            temperature=0.0,
        )
        msg = resp.choices[0].message

        if not getattr(msg, "tool_calls", None):
            answer = (msg.content or "").strip()
            if not answer:
                answer = "I could not generate a response from the database."
            append_chat_message(chat_id, "user", user_message)
            append_chat_message(chat_id, "assistant", answer)

            user_wants_pdf = bool(re.search(r"\b(pdf|report|export|word)\b", user_message, re.IGNORECASE))
            suggest_pdf = bool(state["pdf_spec"] is not None or user_wants_pdf or state["max_rows_seen"] > 6)
            return AgentResponse(
                answer=answer,
                sql_traces=sql_traces,
                warnings_checked=warnings_checked,
                suggest_pdf=suggest_pdf,
                pdf_spec=state["pdf_spec"],
                llm_turns=llm_turns,
            )

        messages.append({
            "role": "assistant",
            "content": msg.content or "",
            "tool_calls": [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {"name": tc.function.name, "arguments": tc.function.arguments},
                }
                for tc in msg.tool_calls
            ],
        })

        for tc in msg.tool_calls:
            try:
                args = json.loads(tc.function.arguments or "{}")
            except json.JSONDecodeError as je:
                tool_out: dict[str, Any] = {"ok": False, "error": f"Invalid JSON arguments: {je}"}
            else:
                tool_out = _dispatch_tool_call(tc.function.name, args, sql_traces, warnings_checked, state)

            messages.append({
                "role": "tool",
                "tool_call_id": tc.id,
                "content": json.dumps(tool_out, default=str),
            })
        if sql_traces:
            _notify_status(on_status, f"📊 Numbers verified ({len(sql_traces)} queries) — writing answer...")

    return AgentResponse(
        answer="Unable to complete analysis within the maximum tool-call limit. Please narrow your question.",
        sql_traces=sql_traces,
        warnings_checked=warnings_checked,
        suggest_pdf=False,
        pdf_spec=state["pdf_spec"],
        llm_turns=llm_turns,
    )


def ask_agent(
    chat_id: str,
    user_message: str,
    client: Any | None = None,
    model: str | None = None,
    on_status: Callable[[str], None] | None = None,
    on_token: Callable[[str], None] | None = None,
) -> AgentResponse:
    """Run one grounded multi-step tool-calling turn with conversational memory in state.db."""
    llm_model = model or LLM_MODEL
    history = get_chat_history(chat_id, limit=6)

    sql_traces: list[dict[str, Any]] = []
    warnings_checked: list[dict[str, Any]] = []
    state: dict[str, Any] = {"pdf_spec": None, "max_rows_seen": 0}

    try:
        if _should_use_gemini_native(llm_model, client):
            llm_client = client or _get_default_gemini_client()
            return _run_gemini_loop(
                chat_id, user_message, history, llm_client, llm_model,
                sql_traces, warnings_checked, state, on_status=on_status, on_token=on_token,
            )
        llm_client = client or _get_default_openai_client()
        return _run_openai_loop(
            chat_id, user_message, history, llm_client, llm_model,
            sql_traces, warnings_checked, state, on_status=on_status,
        )
    except Exception as exc:
        return AgentResponse(
            answer=f"Agent error: {exc}",
            sql_traces=sql_traces,
            warnings_checked=warnings_checked,
            suggest_pdf=False,
            pdf_spec=state["pdf_spec"],
        )


def main() -> None:
    """Interactive terminal CLI for testing the grounded finance agent."""
    chat_id = "cli_session"
    show_sql = False
    print("Namma Oota Kitchens — Finance Agent CLI (type '/reset', '/sql', or 'exit')")
    print(f"Sample formatter check: {format_inr(19165031.95)}")
    while True:
        try:
            user_input = input("\nYou: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nExiting.")
            break
        if not user_input:
            continue
        if user_input.lower() in ("exit", "quit"):
            print("Exiting.")
            break
        if user_input == "/reset":
            clear_chat_history(chat_id)
            print("Chat history cleared.")
            continue
        if user_input == "/sql":
            show_sql = not show_sql
            print(f"SQL trace printing: {'ON' if show_sql else 'OFF'}")
            continue

        resp = ask_agent(chat_id, user_input)
        print(f"\nAssistant:\n{resp.answer}")
        if show_sql and resp.sql_traces:
            print("\n--- SQL Traces ---")
            for idx, tr in enumerate(resp.sql_traces, 1):
                status = f"OK ({tr['row_count']} rows)" if tr["ok"] else f"ERR ({tr['error']})"
                print(f"[{idx}] {tr['purpose']} [{status}]: {tr['query']}")


if __name__ == "__main__":
    main()
