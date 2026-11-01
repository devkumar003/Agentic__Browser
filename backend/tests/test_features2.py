"""Saved logins, google-genai, iframe/shadow/canvas reading, vision, live stream."""
import asyncio
import json
import sqlite3

import pytest

import planner
from agent import AgentRunner, assess_risk, handle_input
from dom_utils import frame_for_id, get_numbered_snapshot, snapshot_meta
from executor import execute_action, launch_browser
from profiles import ProfileStore, normalize_name
from scheduler import Hub, run_workflow
from store import Store
from stream import Screencaster
from tests.conftest import always_ok, element_id, scripted


# ======================= google-genai =======================

class FakeGenai:
    def __init__(self, text='[{"action":"click","id":1}]', error=None):
        self.calls, self.text, self.error = [], text, error
        outer = self

        class Models:
            async def generate_content(self, **kw):
                outer.calls.append(kw)
                if outer.error:
                    raise outer.error
                from types import SimpleNamespace as NS
                return NS(text=outer.text, usage_metadata=NS(prompt_token_count=100, candidates_token_count=20))

        self.aio = type("Aio", (), {"models": Models()})()


async def test_gemini_call_uses_new_sdk_config_image_and_usage(monkeypatch):
    fake = FakeGenai()
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    monkeypatch.setattr(planner, "_gemini_client", lambda key: fake)
    meter = planner.UsageMeter()
    text = await planner._call_gemini("SYS", "USER", meter, image_b64="iVBORw0KGgo=")
    call = fake.calls[0]
    assert text.startswith("[{") and call["model"] == planner.gemini_model_name()
    cfg = call["config"]
    assert cfg.system_instruction == "SYS" and cfg.temperature == 0 and cfg.response_mime_type == "application/json"
    assert call["contents"][0] == "USER" and call["contents"][1].inline_data.mime_type == "image/png"
    assert (meter.prompt_tokens, meter.completion_tokens, meter.providers) == (100, 20, {"gemini"})


def test_real_sdk_objects_can_be_built_offline():
    from google import genai
    from google.genai import types
    assert genai.Client(api_key="x").aio.models.generate_content
    assert types.GenerateContentConfig(system_instruction="s", temperature=0, response_mime_type="application/json")


async def test_auto_mode_falls_back_to_groq_on_gemini_quota(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "g"); monkeypatch.setenv("GROQ_API_KEY", "q")
    monkeypatch.setattr(planner, "_gemini_quota_until", 0.0)
    monkeypatch.setattr(planner, "_gemini_client", lambda key: FakeGenai(error=RuntimeError("429 RESOURCE_EXHAUSTED quota")))
    used = []

    async def fake_groq(system, user, meter, image_b64=None):
        used.append(image_b64)
        return '[{"action":"wait"}]'

    monkeypatch.setattr(planner, "_call_groq", fake_groq)
    actions = await planner.get_next_actions("t", "u", "T", "dom", [], screenshot_b64="aGVsbG8=")
    assert actions == [{"action": "wait"}] and used == ["aGVsbG8="]
    assert planner._gemini_quota_until > 0        # Gemini is skipped for a while afterwards


async def test_groq_only_gets_images_when_a_vision_model_is_configured(monkeypatch):
    import groq
    seen = {}

    class FakeGroq:
        def __init__(self, api_key): pass
        class chat:
            class completions:
                @staticmethod
                async def create(**kw):
                    seen.update(kw)
                    from types import SimpleNamespace as NS
                    return NS(choices=[NS(message=NS(content="[]"))], usage=NS(prompt_tokens=5, completion_tokens=1))

    monkeypatch.setattr(groq, "AsyncGroq", FakeGroq)
    monkeypatch.setenv("GROQ_API_KEY", "q")
    monkeypatch.delenv("GROQ_VISION_MODEL", raising=False)
    await planner._call_groq("S", "U", None, image_b64="AAAA")
    assert seen["messages"][1]["content"] == "U" and seen["model"] == planner.groq_model_name()
    monkeypatch.setenv("GROQ_VISION_MODEL", "vision-x")
    await planner._call_groq("S", "U", None, image_b64="AAAA")
    assert seen["model"] == "vision-x" and seen["messages"][1]["content"][1]["image_url"]["url"].startswith("data:image/png;base64,")


# ======================= saved logins =======================

def test_profile_names_are_normalised_and_validated():
    assert normalize_name("  My Work  ") == "my-work"
    for bad in ("", "../etc", "a/b", "x" * 41, "-lead"):
        with pytest.raises(ValueError):
            normalize_name(bad)


def test_profiles_round_trip_list_and_delete(tmp_path):
    ps = ProfileStore(tmp_path, key="")
    state = {"cookies": [{"name": "sid", "value": "s3cr3t", "domain": ".shop.example.com", "path": "/"}], "origins": []}
    assert ps.load("work") is None and not ps.exists("work")
    ps.save("Work", state)
    assert ps.exists("work") and ps.load("WORK") == state
    info = ps.list()[0]
    assert info["name"] == "work" and info["cookies"] == 1 and info["domains"] == ["shop.example.com"]
    assert (tmp_path / "profiles" / "work.json").stat().st_mode & 0o777 == 0o600
    assert ps.delete("work") and not ps.delete("work") and ps.list() == []


def test_profiles_can_be_encrypted_at_rest(tmp_path):
    from cryptography.fernet import Fernet
    key = Fernet.generate_key().decode()
    ps = ProfileStore(tmp_path, key=key)
    ps.save("bank", {"cookies": [{"name": "sid", "value": "TOP-SECRET-VALUE", "domain": "b.com", "path": "/"}], "origins": []})
    raw = (tmp_path / "profiles" / "bank.enc").read_bytes()
    assert b"TOP-SECRET-VALUE" not in raw and not (tmp_path / "profiles" / "bank.json").exists()
    assert ps.load("bank")["cookies"][0]["value"] == "TOP-SECRET-VALUE"
    # losing the key is reported clearly, never silently ignored
    locked = ProfileStore(tmp_path, key="")
    with pytest.raises(RuntimeError, match="PROFILE_ENCRYPTION_KEY"):
        locked.load("bank")
    assert locked.list()[0]["locked"] is True
    # turning encryption on later converts an existing plaintext profile on its next save
    plain = ProfileStore(tmp_path, key="")
    plain.save("old", {"cookies": [], "origins": []})
    ProfileStore(tmp_path, key=key).save("old", {"cookies": [], "origins": []})
    assert (tmp_path / "profiles" / "old.enc").exists() and not (tmp_path / "profiles" / "old.json").exists()


async def test_login_survives_a_new_browser_session(site, profile_store):
    """Sign in once -> save -> a brand-new browser starts already signed in."""
    async with launch_browser() as (browser, page):
        from agent import BrowserSession
        s = BrowserSession(browser, page, profiles=profile_store)
        assert await s.use_profile("shop", site + "/whoami") is False            # new profile starts blank
        await s.page.context.add_cookies([{"name": "sid", "value": "abc123", "url": site}])
        await s.page.evaluate("localStorage.setItem('tok','xyz')")
        assert await s.save_profile() is True
    assert profile_store.exists("shop")

    async with launch_browser(storage_state=profile_store.load("shop")) as (browser, page):
        await page.goto(site + "/whoami")
        text = await page.locator("body").inner_text()
        assert "sid=abc123" in text and "ls:xyz" in text


async def test_switching_profiles_isolates_logins(session, site, profile_store):
    await session.use_profile("a", site + "/")
    await session.context.add_cookies([{"name": "who", "value": "alice", "url": site}])
    await session.use_profile("b", site + "/")                                   # autosaves "a" first
    assert not any(c["name"] == "who" for c in await session.context.cookies())
    assert await session.use_profile("a", site + "/whoami") is True
    assert "who=alice" in await session.page.locator("body").inner_text()
    assert await session.use_profile(None) is False and session.profile is None
    assert await session.autosave() is False                                       # nothing to save when anonymous


async def test_agent_autosaves_the_login_after_a_human_handoff(session, rec, store, site, profile_store):
    await session.use_profile("shop", site + "/login")                              # login page, profile active
    planner_fn = scripted([{"action": "finish", "result": "ok"}])
    runner = AgentRunner(session, rec, store=store, planner_fn=planner_fn, verifier_fn=always_ok)
    task = asyncio.create_task(runner.run("check my orders"))
    await rec.wait_for("paused")
    await session.context.add_cookies([{"name": "sid", "value": "logged-in", "url": site}])   # the human logs in
    await handle_input(session, {"type": "navigate_url", "url": site + "/results"})
    runner.resume()
    await task
    assert rec.of("profile")[0]["data"] == {"name": "shop", "saved": True}
    assert any(c["name"] == "sid" for c in profile_store.load("shop")["cookies"])


async def test_scheduled_workflow_uses_its_saved_login(store, site, profile_store):
    profile_store.save("shop", {"cookies": [{"name": "sid", "value": "from-profile", "domain": "127.0.0.1",
                                            "path": "/", "expires": -1, "httpOnly": False, "secure": False, "sameSite": "Lax"}],
                                "origins": []})
    wf = store.create_workflow("w", "check orders", interval_minutes=30, profile="shop")
    planner_fn = scripted([{"action": "navigate", "url": site + "/whoami"}], [{"action": "finish", "result": "done"}])
    await run_workflow(store.get_workflow(wf), store=store, hub=Hub(), slots=asyncio.Semaphore(1),
                       runner_kwargs={"planner_fn": planner_fn, "verifier_fn": always_ok})
    assert "sid=from-profile" in planner_fn.state["calls"][1]["dom"]               # model saw the signed-in page


def test_old_databases_are_upgraded_with_the_profile_column(tmp_path):
    d = tmp_path / "old"; d.mkdir()
    db = sqlite3.connect(d / "agent.db")
    db.executescript("""CREATE TABLE workflows (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, instruction TEXT NOT NULL,
      interval_minutes INTEGER, alert_below REAL, enabled INTEGER DEFAULT 1, next_run_at REAL, last_run_at REAL,
      last_status TEXT DEFAULT '', last_result TEXT DEFAULT '', last_value REAL, created_at REAL NOT NULL);
      INSERT INTO workflows (name, instruction, created_at) VALUES ('legacy', 'do it', 1);""")
    db.commit(); db.close()
    s = Store(d)
    assert s.list_workflows()[0]["profile"] == ""
    wid = s.create_workflow("new", "x y z", profile="shop")
    assert s.get_workflow(wid)["profile"] == "shop"


# ======================= shadow DOM, iframes, canvas =======================

async def test_shadow_dom_elements_are_numbered_and_usable(session, site):
    page = session.page
    await page.goto(site + "/shadow")
    dom = await get_numbered_snapshot(page)
    inp, btn = element_id(dom, "Shadow input"), element_id(dom, "Shadow go")
    assert await execute_action(page, {"action": "type", "selector": f'[data-agent-id="{inp}"]', "text": "hi"}) is None
    assert await execute_action(page, {"action": "click", "selector": f'[data-agent-id="{btn}"]'}) is None
    assert await page.title() == "SHADOW:hi"


async def test_iframes_same_and_cross_origin_get_global_ids(session, site):
    page = session.page
    await page.goto(site + "/iframes")
    await page.wait_for_timeout(500)
    dom = await get_numbered_snapshot(page)
    assert 'IFRAME "Same origin card"' in dom and 'IFRAME "Payment widget"' in dom
    ids = [int(l.split("]")[0][1:]) for l in dom.splitlines() if l.startswith("[")]
    assert ids == sorted(set(ids)) == list(range(1, len(ids) + 1))                  # unique and contiguous across frames
    main_btn = element_id(dom, "Main button")
    assert frame_for_id(page, main_btn) is None
    inner_note = element_id(dom, "Add note")           # same-origin iframe
    widget_save = element_id(dom, "Save details")      # cross-origin iframe
    assert frame_for_id(page, inner_note) is not frame_for_id(page, widget_save)
    for el_id, expected in ((inner_note, "INNER-NOTE"), (widget_save, "WIDGET-SAVED")):
        frame = frame_for_id(page, el_id)
        assert frame is not None
        assert await execute_action(page, {"action": "click", "selector": f'[data-agent-id="{el_id}"]'}, frame=frame) is None
        assert expected in await frame.locator("body").inner_text()
    # without the frame the same selector cannot be found - proves frame routing matters
    assert "No element matched" in await execute_action(page, {"action": "click", "selector": f'[data-agent-id="{widget_save}"]'})


async def test_agent_clicks_inside_iframes_labels_steps_and_gates_payments(session, rec, store, site):
    await session.page.goto(site + "/iframes")
    await session.page.wait_for_timeout(500)
    asked = []

    async def deny(payload):
        asked.append(payload["reason"])
        return False

    planner_fn = scripted(
        lambda dom, h: [{"action": "click", "id": element_id(dom, "Save details")}],
        lambda dom, h: [{"action": "click", "id": element_id(dom, "Pay now")}],          # first "Pay now" = same-origin iframe
        [{"action": "finish", "result": "x"}])
    await AgentRunner(session, rec, store=store, planner_fn=planner_fn, verifier_fn=always_ok, confirm=deny).run("t")
    steps = rec.of("step")
    assert steps[0]["action"]["label"] == "Save details"                                  # readable label for the UI
    assert asked and "purchase" in asked[0]                                                # risk gate works inside iframes
    inner = [f for f in session.page.frames if f.name == "" and f != session.page.main_frame][0]
    assert "INNER-PAID" not in await inner.locator("body").inner_text()                    # denied -> not clicked


async def test_typing_card_numbers_in_an_iframe_needs_approval(session, site):
    page = session.page
    await page.goto(site + "/iframes")
    dom = await get_numbered_snapshot(page)
    cc = element_id(dom, "Card number")
    action = {"action": "type", "selector": f'[data-agent-id="{cc}"]', "text": "4111"}
    assert "card" in (await assess_risk(page, action, frame_for_id(page, cc))).lower()


async def test_canvas_pages_trigger_vision_and_click_at_works(session, rec, store, site):
    page = session.page
    await page.goto(site + "/canvas")
    dom = await get_numbered_snapshot(page)
    assert snapshot_meta(page)["canvas"] and "large <canvas>" in dom and "(none visible)" in dom

    planner_fn = scripted([{"action": "click_at", "x": 0.5, "y": 0.5}], [{"action": "type_keys", "text": "z"}],
                          [{"action": "finish", "result": "clicked the green box"}])
    outcome = await AgentRunner(session, rec, store=store, planner_fn=planner_fn, verifier_fn=always_ok).run("t")
    shots = [c["screenshot_b64"] for c in planner_fn.state["calls"]]
    assert all(shots) and outcome["status"] == "done"                                     # screenshot attached on canvas pages
    assert (await page.title()) == "KEY:z"
    await page.mouse.click(10, 10)
    assert await page.title() == "MISS"
    assert await execute_action(page, {"action": "click_at", "x": 0.5, "y": 0.5}) is None
    assert await page.title() == "HIT"
    for bad in ({"x": 2, "y": 0}, {"x": "a", "y": 1}, {}):
        assert "click_at" in await execute_action(page, {"action": "click_at", **bad})
    assert "requires text" in await execute_action(page, {"action": "type_keys"})


async def test_screenshots_are_only_sent_when_useful(session, rec, store):
    planner_fn = scripted([{"action": "finish", "result": "x"}])
    await AgentRunner(session, rec, store=store, planner_fn=planner_fn, verifier_fn=always_ok).run("t")
    assert planner_fn.state["calls"][0]["screenshot_b64"] is None                          # normal page: text only (cheaper)


async def test_vision_can_be_switched_off(session, rec, store, site):
    await session.page.goto(site + "/canvas")
    planner_fn = scripted([{"action": "finish", "result": "x"}])
    await AgentRunner(session, rec, store=store, planner_fn=planner_fn, verifier_fn=always_ok, vision=False).run("t")
    assert planner_fn.state["calls"][0]["screenshot_b64"] is None


async def test_click_by_position_on_a_page_with_pay_buttons_needs_approval(session, site):
    await session.page.goto(site + "/results")
    assert "position" in await assess_risk(session.page, {"action": "click_at", "x": 0.5, "y": 0.5})
    await session.page.goto(site + "/")
    assert await assess_risk(session.page, {"action": "click_at", "x": 0.5, "y": 0.5}) is None


# ======================= live stream =======================

async def test_screencast_streams_jpeg_frames_and_follows_tab_changes(session, site):
    frames = []

    async def sink(data):
        frames.append(data)

    cast = Screencaster(session, sink, max_fps=50)
    assert await cast.start() is True
    for _ in range(100):
        if frames:
            break
        await asyncio.sleep(0.05)
    assert frames and frames[0][:2] == b"\xff\xd8" and cast.active                         # JPEG magic number
    before = len(frames)
    await session.new_tab(site + "/results")                                               # active page changes
    for _ in range(100):
        if len(frames) > before + 1:
            break
        await asyncio.sleep(0.05)
    assert len(frames) > before and cast._page is session.page
    await cast.stop()
    assert cast.active is False and session.on_active is None


async def test_stream_falls_back_gracefully_when_cdp_is_unavailable(session, monkeypatch):
    async def boom(page):
        raise RuntimeError("no cdp")

    monkeypatch.setattr(session.context, "new_cdp_session", boom)
    cast = Screencaster(session, lambda b: asyncio.sleep(0))
    assert await cast.start() is False and cast.active is False
