"""Pure-Python tests: planner parsing/metering, security helpers, SQLite store."""
import io
import time

import pytest

import planner
from security import RateLimiter, check_url, token_ok
from store import Store


# ---------- planner ----------

def test_parse_actions_variants():
    assert planner._parse_actions('```json\n[{"action":"click","id":3}]\n```') == [{"action": "click", "id": 3}]
    assert planner._parse_actions('{"action":"wait"}') == [{"action": "wait"}]
    assert planner._parse_actions('{"actions":[{"action":"finish","result":"x"}]}')[0]["action"] == "finish"
    assert planner._parse_actions('[[{"action":"press","key":"Enter"}]]') == [{"action": "press", "key": "Enter"}]
    assert planner._parse_actions('{"action":"wait"}\n{"action":"press","key":"Enter"}')[1]["key"] == "Enter"
    with pytest.raises(Exception):
        planner._parse_actions("not json at all")


def test_history_is_compressed_but_recent_steps_stay_full():
    history = [{"action": "click", "id": i} for i in range(12)]
    history[0]["error"] = "boom"
    out = planner._compress_history(history)
    assert len(out) == 12
    assert out[0] == {"action": "click", "target": "0", "ok": False, "error": "boom"}   # old -> summary
    assert out[-1] == {"action": "click", "id": 11}                                      # recent -> full


def test_user_message_contains_memory_tabs_and_state():
    msg = planner._build_user_message("find phones", "http://x", "T", "[1] button", [], memory="- likes Samsung", tabs="[0]* A")
    for expected in ("INSTRUCTION: find phones", "USER_MEMORY", "likes Samsung", "OPEN_TABS", "PAGE_STATE:\n[1] button", "CURRENT_DATE"):
        assert expected in msg


def test_usage_meter_cost_uses_configurable_prices(monkeypatch):
    monkeypatch.setenv("PRICE_PER_M_INPUT", "1")
    monkeypatch.setenv("PRICE_PER_M_OUTPUT", "2")
    m = planner.UsageMeter()
    m.add(1_000_000, 500_000, "gemini")
    assert m.cost == pytest.approx(2.0)
    assert m.as_dict()["providers"] == ["gemini"]


async def test_no_keys_means_clear_error_and_verifier_fails_open(monkeypatch):
    for k in ("GEMINI_API_KEY", "GROQ_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    with pytest.raises(RuntimeError, match="No LLM available"):
        await planner.get_next_actions("x", "u", "t", "dom", [])
    ok, _ = await planner.verify_completion("x", "u", "t", "text", "res", None, [])
    assert ok is True


def test_public_config_lists_only_configured_providers(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "k")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert planner.public_config()["providers"] == ["groq"]


# ---------- security ----------

@pytest.mark.parametrize("url", [
    "http://localhost:8000", "http://127.0.0.1/", "http://169.254.169.254/latest/meta-data",
    "http://10.0.0.5/", "http://192.168.1.1/", "http://[::1]/", "file:///etc/passwd",
    "javascript:alert(1)", "ftp://example.com", "http://metadata.google.internal/", "http://printer.local/", "",
])
def test_url_guard_blocks_dangerous_targets(monkeypatch, url):
    monkeypatch.delenv("ALLOW_PRIVATE_URLS", raising=False)
    assert check_url(url) is not None


def test_url_guard_allows_public_addresses(monkeypatch):
    monkeypatch.delenv("ALLOW_PRIVATE_URLS", raising=False)
    assert check_url("https://1.1.1.1/") is None
    assert check_url("https://no-such-host-for-sure.invalid/") is None  # DNS failure is the browser's job


def test_token_auth(monkeypatch):
    assert token_ok(None)                         # no token configured -> open
    monkeypatch.setenv("ACCESS_TOKEN", "s3cret")
    assert token_ok("s3cret")
    assert not token_ok("wrong") and not token_ok(None) and not token_ok("")


def test_rate_limiter_sliding_window():
    rl = RateLimiter(2, 10)
    assert rl.allow("a", now=0) and rl.allow("a", now=1)
    assert not rl.allow("a", now=2)
    assert rl.allow("b", now=2)                   # other keys are independent
    assert rl.allow("a", now=11.5)                # window slid


# ---------- store ----------

def test_run_lifecycle_steps_and_screenshots(store):
    import base64
    run_id = store.create_run("find phones", "gemini")
    png = base64.b64encode(b"\x89PNG fake").decode()
    store.add_step(run_id, 0, {"action": "navigate", "url": "http://x"}, "http://x", png)
    store.add_step(run_id, 1, {"action": "click", "id": 3, "error": "nope"}, "http://x", None)
    store.finish_run(run_id, "done", "ok", [{"name": "A", "price": 5}], {"prompt_tokens": 10, "completion_tokens": 2, "cost": 0.001})
    run = store.get_run(run_id)
    assert run["status"] == "done" and run["steps_count"] == 2 and run["data"] == [{"name": "A", "price": 5}]
    assert [s["has_screenshot"] for s in run["steps"]] == [1, 0]
    assert store.screenshot_path(run_id, 0).read_bytes().startswith(b"\x89PNG")
    assert store.screenshot_path(run_id, 1) is None
    assert store.list_runs()[0]["id"] == run_id
    assert store.delete_run(run_id) and store.get_run(run_id) is None
    assert store.screenshot_path(run_id, 0) is None


def test_exports_csv_and_xlsx(store):
    rid = store.create_run("t")
    store.finish_run(rid, "done", "r", [{"name": "Phone A", "price": 24999}, {"name": "Phone B", "price": 19499, "extra": "x"}])
    run = store.get_run(rid)
    csv_text = store.export_csv(run).decode("utf-8-sig")
    assert csv_text.splitlines()[0] == "name,price,extra" and "Phone B,19499,x" in csv_text
    from openpyxl import load_workbook
    ws = load_workbook(io.BytesIO(store.export_xlsx(run))).active
    assert [c.value for c in ws[1]] == ["name", "price", "extra"] and ws.max_row == 3
    # a run without table data still exports its result text
    rid2 = store.create_run("only text"); store.finish_run(rid2, "done", "answer")
    assert "answer" in store.export_csv(store.get_run(rid2)).decode("utf-8-sig")


def test_memory_notes_feed_the_planner_context(store):
    assert store.memory_context() == ""
    nid = store.add_note("I live in Indore; budget under 25000")
    rid = store.create_run("search phones"); store.finish_run(rid, "done", "Phone B is cheapest")
    failed = store.create_run("broken task"); store.finish_run(failed, "error", "crashed")
    ctx = store.memory_context()
    assert "Indore" in ctx and "Phone B is cheapest" in ctx and "broken task" not in ctx
    assert store.delete_note(nid) and "Indore" not in store.memory_context()


def test_workflows_schedule_and_alerts(store):
    wf = store.create_workflow("Bus fare", "check fare", interval_minutes=60, alert_below=500)
    assert store.due_workflows() == []                                 # first run is one interval away
    assert [w["id"] for w in store.due_workflows(now=time.time() + 3601)] == [wf]
    store.record_workflow_run(wf, "done", "Rs 450", 450.0)
    row = store.get_workflow(wf)
    assert row["last_value"] == 450.0 and row["next_run_at"] > time.time()
    store.update_workflow(wf, enabled=0)
    assert store.due_workflows(now=time.time() + 10**6) == []
    aid = store.add_alert(wf, None, "cheap!", 450.0)
    assert store.list_alerts()[0]["seen"] == 0 and store.mark_alert_seen(aid)
    assert store.list_alerts()[0]["seen"] == 1
    assert store.delete_workflow(wf)


def test_old_runs_are_pruned(tmp_path):
    s = Store(tmp_path / "d", max_runs=3)
    ids = []
    for i in range(5):
        rid = s.create_run(f"t{i}"); s.finish_run(rid, "done", "r"); ids.append(rid); time.sleep(0.01)
    kept = {r["id"] for r in s.list_runs()}
    assert kept == set(ids[-3:])
