"""REST API + WebSocket integration tests (FastAPI TestClient, real Chromium for /ws)."""
import asyncio
import base64
import functools
import json

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

import main
from security import RateLimiter
from tests.conftest import always_ok, element_id, scripted


@pytest.fixture
def client(store, monkeypatch):
    monkeypatch.setenv("DISABLE_SCHEDULER", "1")
    monkeypatch.setattr(main, "api_limiter", RateLimiter(1000, 60))
    monkeypatch.setattr(main, "ws_limiter", RateLimiter(1000, 60))
    monkeypatch.setattr(main, "task_limiter", RateLimiter(1000, 3600))
    with TestClient(main.app) as c:
        yield c


# ---------- auth + config ----------

def test_open_server_needs_no_token(client):
    health = client.get("/health").json()
    assert health["status"] == "ok" and health["browsers_in_use"] == 0 and health["browsers_max"] >= 1
    cfg = client.get("/api/config").json()
    assert cfg["auth_required"] is False and "models" in cfg and "pricing" in cfg
    assert client.get("/api/auth/check").status_code == 200


def test_access_token_protects_every_api_route(client, monkeypatch):
    monkeypatch.setenv("ACCESS_TOKEN", "s3cret")
    assert client.get("/api/config").json()["auth_required"] is True          # public, so the UI can show a login
    assert client.get("/health").status_code == 200
    for path in ("/api/auth/check", "/api/runs", "/api/notes", "/api/workflows", "/api/alerts"):
        assert client.get(path).status_code == 401, path
    assert client.get("/api/runs", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert client.get("/api/runs", headers={"Authorization": "Bearer s3cret"}).status_code == 200
    assert client.get("/api/runs?token=s3cret").status_code == 200            # <img src> can't send headers


def test_api_rate_limit(client, monkeypatch):
    monkeypatch.setattr(main, "api_limiter", RateLimiter(2, 60))
    assert client.get("/api/notes").status_code == 200 and client.get("/api/notes").status_code == 200
    assert client.get("/api/notes").status_code == 429


def test_cors_origins_come_from_env(monkeypatch):
    from security import allowed_origins
    monkeypatch.setenv("ALLOWED_ORIGINS", "https://a.app, https://b.app")
    assert allowed_origins() == ["https://a.app", "https://b.app"]


# ---------- memory / workflows / alerts ----------

def test_notes_crud_and_validation(client):
    assert client.post("/api/notes", json={"text": ""}).status_code == 422
    nid = client.post("/api/notes", json={"text": "I live in Indore"}).json()["id"]
    assert client.get("/api/notes").json()[0]["text"] == "I live in Indore"
    assert client.delete(f"/api/notes/{nid}").status_code == 200
    assert client.delete(f"/api/notes/{nid}").status_code == 404


def test_workflow_crud_and_validation(client):
    assert client.post("/api/workflows", json={"name": "x", "instruction": "do it", "interval_minutes": 1}).status_code == 422
    wid = client.post("/api/workflows", json={"name": "Fare", "instruction": "check bus fare",
                                              "interval_minutes": 60, "alert_below": 500}).json()["id"]
    assert client.patch(f"/api/workflows/{wid}", json={"enabled": False, "alert_below": 400}).status_code == 200
    wf = client.get("/api/workflows").json()[0]
    assert wf["enabled"] == 0 and wf["alert_below"] == 400 and wf["interval_minutes"] == 60
    assert client.patch("/api/workflows/9999", json={"enabled": True}).status_code == 404
    assert client.delete(f"/api/workflows/{wid}").status_code == 200


def test_workflow_can_be_saved_from_a_history_run(client, store):
    rid = store.create_run("search phones under 25000"); store.finish_run(rid, "done", "ok")
    wid = client.post(f"/api/workflows/from-run/{rid}", json={"name": "Phones", "interval_minutes": 120}).json()["id"]
    assert store.get_workflow(wid)["instruction"] == "search phones under 25000"
    assert client.post("/api/workflows/from-run/nope", json={"name": "x"}).status_code == 404


def test_run_now_starts_background_run_once(client, store, monkeypatch):
    launched = []
    monkeypatch.setattr(main.scheduler, "launch", lambda wf: (launched.append(wf["id"]) or len(launched) == 1))
    wid = store.create_workflow("w", "do something useful")
    assert client.post(f"/api/workflows/{wid}/run").json() == {"started": True}
    assert client.post(f"/api/workflows/{wid}/run").status_code == 409
    assert client.post("/api/workflows/777/run").status_code == 404


def test_alerts_listing_and_seen(client, store):
    aid = store.add_alert(None, None, "price dropped", 10.0)
    assert client.get("/api/alerts").json()[0]["message"] == "price dropped"
    assert client.post(f"/api/alerts/{aid}/seen").status_code == 200
    assert client.get("/api/alerts").json()[0]["seen"] == 1
    assert client.post("/api/alerts/999/seen").status_code == 404


# ---------- history, screenshots, export ----------

def test_history_replay_and_export_endpoints(client, store):
    rid = store.create_run("find phones")
    png = base64.b64encode(b"\x89PNG-bytes").decode()
    store.add_step(rid, 0, {"action": "navigate", "url": "http://x"}, "http://x", png)
    store.finish_run(rid, "done", "cheapest is B", [{"name": "A", "price": 2}, {"name": "B", "price": 1}])

    assert client.get("/api/runs").json()[0]["id"] == rid
    run = client.get(f"/api/runs/{rid}").json()
    assert run["steps"][0]["action"]["action"] == "navigate" and run["data"][1]["name"] == "B"
    assert client.get(f"/api/runs/{rid}/screens/0.png").content.startswith(b"\x89PNG")
    assert client.get(f"/api/runs/{rid}/screens/5.png").status_code == 404

    csv_resp = client.get(f"/api/runs/{rid}/export?fmt=csv")
    assert "attachment" in csv_resp.headers["content-disposition"] and "name,price" in csv_resp.content.decode("utf-8-sig")
    xlsx = client.get(f"/api/runs/{rid}/export?fmt=xlsx")
    assert xlsx.content[:2] == b"PK" and "spreadsheetml" in xlsx.headers["content-type"]
    assert client.get(f"/api/runs/{rid}/export?fmt=pdf").status_code == 400
    assert client.get("/api/runs/missing").status_code == 404 and client.get("/api/runs/missing/export").status_code == 404

    assert client.delete(f"/api/runs/{rid}").status_code == 200
    assert client.get(f"/api/runs/{rid}").status_code == 404


# ---------- WebSocket ----------

def next_of(ws, kind, limit=80):
    """Read messages until one of type `kind` arrives."""
    seen = []
    for _ in range(limit):
        raw = ws.receive()
        if raw.get("bytes") is not None:
            continue                                   # binary frames are the live JPEG stream
        if raw.get("type") == "websocket.close":
            raise WebSocketDisconnect(raw.get("code", 1000))
        msg = json.loads(raw["text"])
        if msg["type"] == kind:
            return msg
        seen.append(msg["type"])
    raise AssertionError(f"never got '{kind}', saw {seen}")


@pytest.fixture
def live(client, site, monkeypatch):
    """Point the app at the local site and inject a scriptable planner."""
    monkeypatch.setattr(main, "BROWSER_START_URL", site + "/results")
    holder = {}

    def install(*turns):
        holder["planner"] = scripted(*turns)
        monkeypatch.setattr(main, "AgentRunner", functools.partial(
            main.AgentRunner, planner_fn=holder["planner"], verifier_fn=always_ok))
        return holder["planner"]

    return install


def test_ws_rejects_missing_token(client, monkeypatch):
    monkeypatch.setenv("ACCESS_TOKEN", "tok")
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws"):
            pass
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws?token=bad"):
            pass


def test_ws_reports_busy_when_no_browser_slot_is_free(client, monkeypatch):
    monkeypatch.setattr(main, "slots", asyncio.Semaphore(0))
    with client.websocket_connect("/ws") as ws:
        assert "busy" in next_of(ws, "error")["data"]


def test_ws_ready_manual_control_tabs_and_url_bar(client, live, site, monkeypatch):
    monkeypatch.setenv("ACCESS_TOKEN", "tok")
    live([{"action": "finish", "result": "x"}])
    with client.websocket_connect("/ws?token=tok") as ws:
        assert next_of(ws, "ready")
        assert next_of(ws, "screenshot")["data"]
        assert next_of(ws, "tabs")["data"][0]["active"]
        ws.send_json({"type": "navigate_url", "url": site + "/"})
        assert next_of(ws, "url")["data"] == site + "/"
        ws.send_json({"type": "tab_new", "url": site + "/results"})
        tabs = None
        while not tabs or len(tabs) < 2:
            tabs = next_of(ws, "tabs")["data"]
        assert tabs[1]["active"]
        ws.send_json({"type": "nav", "action": "back"})                      # blocked navigation notices
        monkeypatch.delenv("ALLOW_PRIVATE_URLS")
        ws.send_json({"type": "navigate_url", "url": "http://localhost:1/"})
        assert "blocked" in next_of(ws, "notice")["data"]


def test_ws_risky_action_confirmation_roundtrip_and_history(client, live, store):
    planner_fn = live(lambda dom, h: [{"action": "click", "id": element_id(dom, r'button "Pay now"')}],
                      [{"action": "finish", "result": "stopped before paying",
                        "data": [{"item": "phone", "price": 19499}]}])
    with client.websocket_connect("/ws") as ws:
        next_of(ws, "ready")
        ws.send_json({"type": "task", "instruction": "buy the phone", "provider": "groq"})
        req = next_of(ws, "confirm_request")
        assert "purchase" in req["reason"] and req["screenshot"] and req["action"]["action"] == "click"
        ws.send_json({"type": "confirm_response", "id": req["id"], "approved": False})
        assert next_of(ws, "confirm_closed")["id"] == req["id"]
        done = next_of(ws, "done")
    assert done["status"] == "done" and done["data"][0]["price"] == 19499 and done["usage"]["calls"] == 0
    assert planner_fn.state["calls"][0]["provider"] == "groq"                     # model picker reaches the planner
    run = store.get_run(done["run_id"])
    assert run["status"] == "done" and run["steps"][0]["action"]["error"].startswith("The user DENIED")


def test_ws_pause_manual_input_resume_and_stop(client, live):
    waits = [[{"action": "wait", "ms": 200}]] * 30
    live(*waits, [{"action": "finish", "result": "ok"}])
    with client.websocket_connect("/ws") as ws:
        next_of(ws, "ready")
        ws.send_json({"type": "task", "instruction": "slow job"})
        ws.send_json({"type": "pause"})
        assert next_of(ws, "pausing") and next_of(ws, "paused")
        ws.send_json({"type": "mouse_wheel", "dy": 300})                           # allowed while paused
        assert next_of(ws, "url")["data"]
        ws.send_json({"type": "resume"})
        assert next_of(ws, "resumed")
        ws.send_json({"type": "stop"})
        done = next_of(ws, "done")
        assert done["status"] == "stopped"
        ws.send_json({"type": "task", "instruction": "again"})                      # session is reusable after stop
        ws.send_json({"type": "stop"})
        assert next_of(ws, "done")["status"] == "stopped"


def test_ws_task_rate_limit(client, live, monkeypatch):
    live([{"action": "finish", "result": "ok"}])
    monkeypatch.setattr(main, "task_limiter", RateLimiter(1, 3600))
    with client.websocket_connect("/ws") as ws:
        next_of(ws, "ready")
        ws.send_json({"type": "task", "instruction": "first"})
        assert next_of(ws, "done")["status"] == "done"
        ws.send_json({"type": "task", "instruction": "second"})
        assert "limit" in next_of(ws, "error")["data"]


def test_ws_ignores_manual_input_while_agent_is_driving(client, live):
    live(*([[{"action": "wait", "ms": 300}]] * 10), [{"action": "finish", "result": "ok"}])
    with client.websocket_connect("/ws") as ws:
        next_of(ws, "ready")
        ws.send_json({"type": "task", "instruction": "busy"})
        next_of(ws, "usage")
        ws.send_json({"type": "type_text", "text": "x"})                           # must be ignored, not crash
        ws.send_json({"type": "stop"})
        assert next_of(ws, "done")["status"] == "stopped"


# ---------- saved logins + live stream ----------

def test_profiles_api_lists_and_deletes(client, profile_store):
    assert client.get("/api/profiles").json() == []
    profile_store.save("shop", {"cookies": [{"name": "s", "value": "SECRET", "domain": ".shop.com", "path": "/"}], "origins": []})
    listing = client.get("/api/profiles").json()
    assert listing[0]["name"] == "shop" and listing[0]["domains"] == ["shop.com"]
    assert "SECRET" not in json.dumps(listing)                              # cookie values never leave the server
    assert client.delete("/api/profiles/shop").status_code == 200
    assert client.delete("/api/profiles/shop").status_code == 404
    assert client.delete("/api/profiles/..%2Fx").status_code in (404, 422)


def test_workflow_profile_is_validated_and_stored(client, store):
    assert client.post("/api/workflows", json={"name": "n", "instruction": "do things", "profile": "bad/name"}).status_code == 422
    wid = client.post("/api/workflows", json={"name": "n", "instruction": "do things", "profile": "My Shop"}).json()["id"]
    assert store.get_workflow(wid)["profile"] == "my-shop"
    assert client.patch(f"/api/workflows/{wid}", json={"profile": ""}).status_code == 200
    assert store.get_workflow(wid)["profile"] == ""
    rid = store.create_run("task"); store.finish_run(rid, "done", "ok")
    wf2 = client.post(f"/api/workflows/from-run/{rid}", json={"name": "x", "profile": "shop"}).json()["id"]
    assert store.get_workflow(wf2)["profile"] == "shop"


def test_ws_streams_live_jpeg_frames(client, live):
    live([{"action": "finish", "result": "x"}])
    with client.websocket_connect("/ws") as ws:
        next_of(ws, "ready")
        for _ in range(200):
            raw = ws.receive()
            if raw.get("bytes"):
                assert raw["bytes"][:2] == b"\xff\xd8"
                break
        else:
            raise AssertionError("no binary frame received")


def test_ws_profile_switch_save_and_autosave_on_disconnect(client, live, site, profile_store):
    live([{"action": "finish", "result": "x"}])
    with client.websocket_connect("/ws") as ws:
        next_of(ws, "ready")
        ws.send_json({"type": "save_profile"})
        assert "Pick or create" in next_of(ws, "notice")["data"]            # nothing selected yet
        ws.send_json({"type": "use_profile", "name": "Shop Login"})
        assert next_of(ws, "profile")["data"] == {"name": "shop-login", "loaded": False, "saved": False}
        ws.send_json({"type": "save_profile"})
        assert next_of(ws, "profile")["data"] == {"name": "shop-login", "saved": True}
        assert profile_store.exists("shop-login")
        ws.send_json({"type": "use_profile", "name": "../evil"})
        assert "letters" in next_of(ws, "notice")["data"]
        ws.send_json({"type": "use_profile", "name": None})
        assert next_of(ws, "profile")["data"]["name"] is None
    assert profile_store.exists("shop-login")


def test_ws_cannot_switch_login_while_a_task_runs(client, live):
    live(*([[{"action": "wait", "ms": 300}]] * 10), [{"action": "finish", "result": "ok"}])
    with client.websocket_connect("/ws") as ws:
        next_of(ws, "ready")
        ws.send_json({"type": "task", "instruction": "busy"})
        next_of(ws, "usage")
        ws.send_json({"type": "use_profile", "name": "other"})
        assert "Stop or finish" in next_of(ws, "notice")["data"]
        ws.send_json({"type": "stop"})
        next_of(ws, "done")


def test_health_reports_browsers_in_use_and_releases_them(client, live):
    import time
    live([{"action": "finish", "result": "x"}])
    assert client.get("/health").json()["browsers_in_use"] == 0
    with client.websocket_connect("/ws") as ws:
        next_of(ws, "ready")
        assert client.get("/health").json()["browsers_in_use"] == 1
    for _ in range(100):                                       # the slot is freed once cleanup finishes
        if client.get("/health").json()["browsers_in_use"] == 0:
            break
        time.sleep(0.1)
    assert client.get("/health").json()["browsers_in_use"] == 0
