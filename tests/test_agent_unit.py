"""Phase 3 Offline Unit Tests (no LLM API key required)."""

from __future__ import annotations

import json
from types import SimpleNamespace

from src.agent import ask_agent
from src.db import clear_chat_history, get_chat_history
from src.formatting import format_inr, summarize_sql_sources


class _MockCompletions:
    def __init__(self, handler):
        self._handler = handler

    def create(self, **kwargs):
        return self._handler(kwargs["messages"])


class _MockClient:
    def __init__(self, handler):
        self.chat = SimpleNamespace(completions=_MockCompletions(handler))


def _make_tool_call(tc_id: str, name: str, args: dict):
    return SimpleNamespace(
        id=tc_id,
        function=SimpleNamespace(name=name, arguments=json.dumps(args)),
    )


def _make_response(content: str | None = None, tool_calls: list | None = None):
    msg = SimpleNamespace(content=content, tool_calls=tool_calls or [])
    return SimpleNamespace(choices=[SimpleNamespace(message=msg)])


def test_format_inr() -> None:
    assert format_inr(19165031.95) == "₹1,91,65,031.95"
    assert format_inr(2300066.65) == "₹23,00,066.65"
    assert format_inr(-5600) == "-₹5,600.00"
    assert format_inr(0) == "₹0.00"
    assert format_inr(123.456) == "₹123.46"
    assert format_inr(None) == "N/A"


def test_agent_tool_loop_and_sql_self_correction() -> None:
    chat_id = "__unit_sql_self_correct__"
    clear_chat_history(chat_id)
    calls = {"n": 0}

    def handler(messages):
        calls["n"] += 1
        if calls["n"] == 1:
            return _make_response(
                tool_calls=[
                    _make_tool_call("tc1", "run_sql", {"query": "SELECT nonexistent_col FROM outlets", "purpose": "broken query"})
                ]
            )
        if calls["n"] == 2:
            # Verify SQL error was fed back
            last_tool = json.loads(messages[-1]["content"])
            assert last_tool["ok"] is False
            assert "no such column" in last_tool["error"].lower()
            return _make_response(
                tool_calls=[
                    _make_tool_call("tc2", "run_sql", {"query": "SELECT COUNT(*) AS cnt FROM outlets", "purpose": "count outlets"})
                ]
            )
        last_tool = json.loads(messages[-1]["content"])
        assert last_tool["ok"] is True
        assert last_tool["rows"][0]["cnt"] == 9
        return _make_response(content="There are 9 outlets/locations in the database.")

    resp = ask_agent(chat_id, "How many outlets?", client=_MockClient(handler), model="mock")
    assert "9" in resp.answer
    assert len(resp.sql_traces) == 2
    assert resp.sql_traces[0]["ok"] is False
    assert resp.sql_traces[1]["ok"] is True
    assert resp.sql_traces[1]["row_count"] == 1
    assert "outlets" in summarize_sql_sources(resp.sql_traces)
    clear_chat_history(chat_id)


def test_agent_checks_data_quality_tool() -> None:
    chat_id = "__unit_dq__"
    clear_chat_history(chat_id)
    calls = {"n": 0}

    def handler(messages):
        calls["n"] += 1
        if calls["n"] == 1:
            return _make_response(
                tool_calls=[
                    _make_tool_call("tc1", "check_data_quality", {"keywords": ["Zomato", "Short"]})
                ]
            )
        return _make_response(content="Checked Zomato data quality warnings.")

    resp = ask_agent(chat_id, "Any Zomato warnings?", client=_MockClient(handler), model="mock")
    assert len(resp.warnings_checked) > 0
    assert any("Aggregator" in w["source_sheet"] for w in resp.warnings_checked)
    clear_chat_history(chat_id)


def test_agent_conversational_memory() -> None:
    chat_id = "__unit_memory__"
    clear_chat_history(chat_id)
    seen_histories: list[list[dict]] = []

    def handler(messages):
        seen_histories.append(messages)
        user_msg = messages[-1]["content"]
        return _make_response(content=f"Reply to: {user_msg}")

    client = _MockClient(handler)
    r1 = ask_agent(chat_id, "First question", client=client, model="mock")
    assert "First question" in r1.answer

    r2 = ask_agent(chat_id, "Follow-up question", client=client, model="mock")
    assert "Follow-up question" in r2.answer

    # Turn 2 messages should contain system + turn 1 user + turn 1 assistant + turn 2 user
    turn2_roles = [m["role"] for m in seen_histories[1]]
    assert turn2_roles == ["system", "user", "assistant", "user"]
    assert seen_histories[1][1]["content"] == "First question"

    clear_chat_history(chat_id)
    assert get_chat_history(chat_id) == []


def test_prepare_pdf_report_tool() -> None:
    chat_id = "__unit_pdf__"
    clear_chat_history(chat_id)
    calls = {"n": 0}

    def handler(messages):
        calls["n"] += 1
        if calls["n"] == 1:
            return _make_response(
                tool_calls=[
                    _make_tool_call(
                        "tc1",
                        "prepare_pdf_report",
                        {
                            "title": "Vendor Overdue Report",
                            "subtitle": "As of 2026-11-30",
                            "summary_bullets": ["31 vendors overdue"],
                            "table_headers": ["Vendor", "Amount"],
                            "table_rows": [["V001", "₹10,000.00"]],
                            "sources_note": "Purchase invoices",
                        },
                    )
                ]
            )
        return _make_response(content="Prepared PDF report specification.")

    resp = ask_agent(chat_id, "Generate a PDF report", client=_MockClient(handler), model="mock")
    assert resp.suggest_pdf is True
    assert resp.pdf_spec is not None
    assert resp.pdf_spec["title"] == "Vendor Overdue Report"
    clear_chat_history(chat_id)


def test_gemini_native_tool_loop_and_no_sampling_params() -> None:
    chat_id = "__unit_gemini_native__"
    clear_chat_history(chat_id)
    calls = {"n": 0}
    captured_configs = []

    class _MockGeminiModels:
        def generate_content(self, model, contents, config):
            captured_configs.append(config)
            calls["n"] += 1
            if calls["n"] == 1:
                fc = SimpleNamespace(name="run_sql", args={"query": "SELECT COUNT(*) AS cnt FROM outlets", "purpose": "count outlets"})
                cand = SimpleNamespace(content=SimpleNamespace(role="model", parts=[]))
                return SimpleNamespace(function_calls=[fc], candidates=[cand], text=None)
            return SimpleNamespace(function_calls=[], candidates=[], text="Gemini native: 9 outlets.")

    gemini_client = SimpleNamespace(models=_MockGeminiModels())
    resp = ask_agent(chat_id, "How many outlets?", client=gemini_client, model="gemini-4-hydrogen")
    assert "9 outlets" in resp.answer
    assert len(resp.sql_traces) == 1
    assert resp.sql_traces[0]["ok"] is True
    assert resp.sql_traces[0]["row_count"] == 1
    for cfg in captured_configs:
        assert getattr(cfg, "temperature", None) is None
        assert getattr(cfg, "top_p", None) is None
        assert getattr(cfg, "top_k", None) is None
    clear_chat_history(chat_id)


def test_run_sql_batch_and_auto_warnings_and_views() -> None:
    chat_id = "__unit_batch__"
    clear_chat_history(chat_id)
    calls = {"n": 0}

    def handler(messages):
        calls["n"] += 1
        if calls["n"] == 1:
            return _make_response(
                tool_calls=[
                    _make_tool_call(
                        "tc1",
                        "run_sql_batch",
                        {
                            "queries": [
                                {"name": "sales_view", "query": "SELECT COUNT(*) AS cnt FROM v_monthly_outlet_sales"},
                                {"name": "agg_view", "query": "SELECT COUNT(*) AS cnt FROM v_aggregator_reconciliation"},
                                {"name": "vp_view", "query": "SELECT COUNT(*) AS cnt FROM v_vendor_payables_live"},
                                {"name": "bank_view", "query": "SELECT COUNT(*) AS cnt FROM v_bank_cashflow_summary"},
                            ]
                        },
                    )
                ]
            )
        last_tool = json.loads(messages[-1]["content"])
        assert last_tool["ok"] is True
        assert last_tool["ok_count"] == 4
        assert len(last_tool["auto_data_warnings"]) > 0
        return _make_response(content="All 4 views queried in one batch.")

    resp = ask_agent(chat_id, "Check views", client=_MockClient(handler), model="mock")
    assert "4 views" in resp.answer
    assert len(resp.sql_traces) == 4
    assert len(resp.warnings_checked) > 0
    clear_chat_history(chat_id)


def test_gemini_native_streaming_on_token() -> None:
    chat_id = "__unit_gemini_stream__"
    clear_chat_history(chat_id)
    tokens: list[str] = []

    class _MockStreamModels:
        def generate_content(self, model, contents, config):
            fc = SimpleNamespace(name="run_sql", args={"query": "SELECT COUNT(*) AS cnt FROM outlets", "purpose": "count"})
            cand = SimpleNamespace(content=SimpleNamespace(role="model", parts=[]))
            return SimpleNamespace(function_calls=[fc], candidates=[cand], text=None)

        def generate_content_stream(self, model, contents, config):
            yield SimpleNamespace(function_calls=[], candidates=[], text="There are ")
            yield SimpleNamespace(function_calls=[], candidates=[], text="9 outlets.")

    gemini_client = SimpleNamespace(models=_MockStreamModels())
    resp = ask_agent(
        chat_id,
        "How many outlets?",
        client=gemini_client,
        model="gemini-3.5-flash-lite",
        on_token=tokens.append,
    )
    assert resp.answer == "There are 9 outlets."
    assert tokens == ["There are ", "9 outlets."]
    clear_chat_history(chat_id)
