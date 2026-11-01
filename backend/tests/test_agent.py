"""End-to-end agent-loop tests with a scripted (fake) LLM against real Chromium."""
import asyncio

import pytest

from agent import AgentRunner, handle_input
from scheduler import Hub, extract_value, run_workflow
from tests.conftest import always_ok, element_id, scripted


def make_runner(session, rec, store, planner_fn, **kw):
    kw.setdefault("verifier_fn", always_ok)
    return AgentRunner(session, rec, store=store, planner_fn=planner_fn, **kw)


def search_turn(dom, history):
    qid = element_id(dom, r"input:text")
    return [{"action": "type", "id": qid, "text": "earbuds"}, {"action": "click", "id": element_id(dom, r'button "Search"')}]


async def test_happy_path_numbered_ids_history_and_table_result(session, rec, store):
    finish = [{"action": "finish", "result": "Phone B is cheapest",
               "data": [{"name": "Phone A", "price": 24999}, {"name": "Phone B", "price": 19499}]}]
    planner_fn = scripted(search_turn, finish)
    runner = make_runner(session, rec, store, planner_fn)
    outcome = await runner.run("search earbuds")

    assert outcome["status"] == "done" and outcome["data"][1]["price"] == 19499
    assert await session.page.locator("#out").text_content() == "searched:earbuds"   # ids resolved to real elements
    done = rec.of("done")[0]
    assert done["result"] == "Phone B is cheapest" and done["run_id"] == outcome["run_id"]
    assert len(rec.of("step")) == 2 and all(s["screenshot"] for s in rec.of("step"))
    assert rec.of("tabs") and rec.of("url") and rec.of("usage")

    saved = store.get_run(outcome["run_id"])                                          # history + replay data
    assert saved["status"] == "done" and saved["steps_count"] == 2 and saved["data"][0]["name"] == "Phone A"
    assert all(store.screenshot_path(saved["id"], i) for i in (0, 1))
    # the second planner call saw the first two actions in its history
    assert [h["action"] for h in planner_fn.state["calls"][1]["history"]] == ["type", "click"]


async def test_memory_notes_reach_the_planner(session, rec, store):
    store.add_note("Budget is under 25000")
    planner_fn = scripted([{"action": "finish", "result": "ok"}])
    await make_runner(session, rec, store, planner_fn).run("anything")
    assert "Budget is under 25000" in planner_fn.state["calls"][0]["memory"]


async def test_verifier_rejection_forces_more_work(session, rec, store):
    verdicts = iter([(False, "no price was shown"), (True, "")])

    async def verifier(*a, **k):
        return next(verdicts)

    planner_fn = scripted([{"action": "finish", "result": "done!"}], [{"action": "finish", "result": "Phone B: 19499"}])
    outcome = await make_runner(session, rec, store, planner_fn, verifier_fn=verifier).run("get price")
    assert outcome["result"] == "Phone B: 19499" and len(planner_fn.state["calls"]) == 2
    rejected = planner_fn.state["calls"][1]["history"][-1]
    assert "Verifier rejected" in rejected["error"] and "no price was shown" in rejected["error"]
    assert any("Not done yet" in m["data"] for m in rec.of("status"))


async def test_verifier_is_capped_so_it_cannot_loop_forever(session, rec, store):
    async def never(*a, **k):
        return False, "still no"

    planner_fn = scripted([{"action": "finish", "result": "x"}])
    outcome = await make_runner(session, rec, store, planner_fn, verifier_fn=never).run("t")
    assert outcome["status"] == "done" and len(planner_fn.state["calls"]) == 3   # 2 rejections, then accepted


# ---------- confirmation gate ----------

def click_pay(dom, history):
    return [{"action": "click", "id": element_id(dom, r'button "Pay now"')}]


async def test_risky_click_needs_approval_and_denial_blocks_it(session, rec, store, site):
    await session.page.goto(site + "/results")
    asked = []

    async def deny(payload):
        asked.append(payload)
        return False

    planner_fn = scripted(click_pay, [{"action": "finish", "result": "Stopped before paying"}])
    outcome = await make_runner(session, rec, store, planner_fn, confirm=deny).run("buy it")
    assert len(asked) == 1 and "purchase" in asked[0]["reason"] and asked[0]["screenshot"]
    assert await session.page.locator("#pay").text_content() == "Pay now"            # NOT clicked
    assert "DENIED" in planner_fn.state["calls"][1]["history"][-1]["error"]
    assert outcome["status"] == "done"


async def test_risky_click_runs_when_user_approves(session, rec, store, site):
    await session.page.goto(site + "/results")

    async def approve(payload):
        return True

    planner_fn = scripted(click_pay, [{"action": "finish", "result": "Paid"}])
    await make_runner(session, rec, store, planner_fn, confirm=approve).run("buy it")
    assert await session.page.locator("#pay").text_content() == "PAID"


async def test_unattended_runs_never_perform_risky_actions(session, rec, store, site):
    await session.page.goto(site + "/results")
    planner_fn = scripted(click_pay, [{"action": "finish", "result": "skipped"}])
    await make_runner(session, rec, store, planner_fn, interactive=False, confirm=None).run("buy it")
    assert await session.page.locator("#pay").text_content() == "Pay now"


# ---------- pause / resume / hand-off ----------

async def test_pause_blocks_the_next_step_until_resume(session, rec, store):
    planner_fn = scripted([{"action": "finish", "result": "ok"}])
    runner = make_runner(session, rec, store, planner_fn)
    runner.request_pause()
    task = asyncio.create_task(runner.run("t"))
    await rec.wait_for("paused")
    assert runner.at_checkpoint and planner_fn.state["calls"] == []                 # agent is parked
    assert await handle_input(session, {"type": "type_text", "text": "x"}) is None   # user may act meanwhile
    runner.resume()
    assert (await task)["status"] == "done" and rec.of("resumed")


async def test_stop_while_paused_cancels_cleanly(session, rec, store):
    runner = make_runner(session, rec, store, scripted([{"action": "finish", "result": "ok"}]))
    runner.request_pause()
    task = asyncio.create_task(runner.run("t"))
    await rec.wait_for("paused")
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert store.list_runs()[0]["status"] == "stopped"


async def test_captcha_hands_off_to_the_human_then_continues(session, rec, store, site):
    await session.page.goto(site + "/captcha")
    planner_fn = scripted([{"action": "finish", "result": "got through"}])
    runner = make_runner(session, rec, store, planner_fn)
    task = asyncio.create_task(runner.run("t"))
    handoff = await rec.wait_for("handoff")
    assert handoff["kind"] == "captcha" and "Resume" in handoff["reason"]
    await rec.wait_for("paused")
    assert planner_fn.state["calls"] == []                                          # model not consulted yet
    await handle_input(session, {"type": "navigate_url", "url": site + "/results"})  # human "solves" it
    runner.resume()
    assert (await task)["result"] == "got through"
    assert planner_fn.state["calls"][0]["history"][0]["action"] == "human_handoff"


async def test_unattended_captcha_ends_as_blocked(session, rec, store, site):
    await session.page.goto(site + "/login")
    outcome = await make_runner(session, rec, store, scripted([]), interactive=False).run("t")
    assert outcome["status"] == "blocked" and "log in" in outcome["result"]


async def test_ask_user_action_pauses_for_a_human(session, rec, store):
    planner_fn = scripted([{"action": "ask_user", "message": "Pick a seat for me"}], [{"action": "finish", "result": "ok"}])
    runner = make_runner(session, rec, store, planner_fn)
    task = asyncio.create_task(runner.run("t"))
    assert (await rec.wait_for("handoff"))["reason"] == "Pick a seat for me"
    await rec.wait_for("paused")
    runner.resume()
    await task
    assert planner_fn.state["calls"][1]["history"][-1]["action"] == "ask_user"


# ---------- tabs, errors, limits ----------

async def test_agent_can_use_tabs_and_navigation_actions(session, rec, store, site):
    planner_fn = scripted(
        [{"action": "new_tab", "url": site + "/results"}],
        [{"action": "switch_tab", "index": 0}, {"action": "back"}],
        [{"action": "finish", "result": "ok"}])
    await make_runner(session, rec, store, planner_fn).run("t")
    calls = planner_fn.state["calls"]
    assert "OPEN_TABS" not in str(calls[0]["tabs"]) and "Results" in calls[1]["tabs"]   # tab list given to the model
    assert len(await session.tabs_info()) == 2


async def test_navigate_to_internal_address_is_refused(session, rec, store, monkeypatch):
    monkeypatch.delenv("ALLOW_PRIVATE_URLS")
    planner_fn = scripted([{"action": "navigate", "url": "http://169.254.169.254/latest"}], [{"action": "finish", "result": "x"}])
    await make_runner(session, rec, store, planner_fn).run("t")
    err = planner_fn.state["calls"][1]["history"][0]["error"]
    assert "blocked" in err or "private" in err
    assert "169.254" not in session.page.url


async def test_failed_actions_are_reported_as_steps_not_fatal_errors(session, rec, store):
    planner_fn = scripted([{"action": "click", "id": 999}], [{"action": "finish", "result": "gave up"}])
    outcome = await make_runner(session, rec, store, planner_fn).run("t")
    assert outcome["status"] == "done" and not rec.of("error")
    failed = [s for s in rec.of("step") if s["action"].get("error")]
    assert failed and "No element matched" in failed[0]["action"]["error"]


async def test_repeating_the_same_action_triggers_a_nudge(session, rec, store):
    planner_fn = scripted([{"action": "scroll", "direction": "down", "px": 50}], [{"action": "scroll", "direction": "down", "px": 50}],
                          [{"action": "scroll", "direction": "down", "px": 50}], [{"action": "finish", "result": "x"}])
    await make_runner(session, rec, store, planner_fn).run("t")
    assert planner_fn.state["calls"][-1]["history"][-1]["action"] == "note"


async def test_step_limit_is_reported_as_incomplete_not_done(session, rec, store):
    planner_fn = scripted([{"action": "wait", "ms": 1}], [{"action": "wait", "ms": 2}])
    outcome = await make_runner(session, rec, store, planner_fn, max_steps=2).run("t")
    assert outcome["status"] == "incomplete" and not rec.of("done")
    assert "2 steps" in rec.of("error")[0]["data"]


async def test_planner_failure_is_a_clean_error(session, rec, store):
    async def boom(*a, **k):
        raise RuntimeError("quota exhausted")

    outcome = await make_runner(session, rec, store, boom).run("t")
    assert outcome["status"] == "error" and "quota exhausted" in rec.of("error")[0]["data"]
    assert store.get_run(outcome["run_id"])["status"] == "error"


async def test_legacy_empty_list_still_means_finished(session, rec, store):
    assert (await make_runner(session, rec, store, scripted([])).run("t"))["status"] == "done"


# ---------- workflows + price alerts ----------

def test_extract_value_prefers_price_columns_then_text():
    assert extract_value("", [{"name": "A", "price": "₹24,999"}, {"name": "B", "fare": 19499.5}]) == 19499.5
    assert extract_value("Cheapest bus is Rs. 450 tonight", None) == 450
    assert extract_value("Cheapest is $19.99 or €25", None) == 19.99
    assert extract_value("nothing numeric", [{"name": "x"}]) is None
    assert extract_value("", [{"price": True}, {"price": 0}]) is None


async def test_scheduled_workflow_runs_headless_and_raises_a_price_alert(store, site):
    wf_id = store.create_workflow("Phone price", "check phone price", interval_minutes=30, alert_below=20000)
    hub, received = Hub(), []

    async def client(msg):
        received.append(msg)

    hub.add(client)
    planner_fn = scripted([{"action": "finish", "result": "Phone B costs 19499",
                            "data": [{"name": "Phone A", "price": 24999}, {"name": "Phone B", "price": 19499}]}])
    outcome = await run_workflow(store.get_workflow(wf_id), store=store, hub=hub, slots=asyncio.Semaphore(1),
                                 runner_kwargs={"planner_fn": planner_fn, "verifier_fn": always_ok})
    assert outcome["status"] == "done" and outcome["value"] == 19499
    wf = store.get_workflow(wf_id)
    assert wf["last_value"] == 19499 and wf["last_status"] == "done"
    alert = store.list_alerts()[0]
    assert "19499" in alert["message"] and alert["workflow_id"] == wf_id
    assert received[0]["type"] == "alert" and received[0]["value"] == 19499
    assert store.get_run(outcome["run_id"])["source"] == f"workflow:{wf_id}"


async def test_no_alert_when_price_is_above_threshold(store):
    wf_id = store.create_workflow("p", "check", interval_minutes=30, alert_below=100)
    planner_fn = scripted([{"action": "finish", "result": "x", "data": [{"price": 500}]}])
    await run_workflow(store.get_workflow(wf_id), store=store, hub=Hub(), slots=asyncio.Semaphore(1),
                       runner_kwargs={"planner_fn": planner_fn, "verifier_fn": always_ok})
    assert store.list_alerts() == []
