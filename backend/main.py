import asyncio
import json
import logging
import os
import sys
import uuid
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

import planner
from agent import INPUT_TYPES, AgentRunner, BrowserSession, handle_input
from executor import launch_browser, run_shielded
from profiles import get_profiles, normalize_name
from scheduler import Hub, Scheduler
from security import RateLimiter, allowed_origins, auth_required, client_ip, token_ok
from store import get_store
from stream import Screencaster, streaming_enabled

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(name)s - %(message)s")
logger = logging.getLogger(__name__)

BROWSER_START_URL = os.getenv("BROWSER_START_URL", "https://www.google.com")
CONFIRM_TIMEOUT = 300  # seconds the user has to approve a risky action
MAX_BROWSERS = int(os.getenv("MAX_BROWSERS", "3"))

hub = Hub()
slots = asyncio.Semaphore(MAX_BROWSERS)  # shared by live sessions and scheduled runs
ws_limiter = RateLimiter(int(os.getenv("WS_PER_MINUTE", "20")), 60)
task_limiter = RateLimiter(int(os.getenv("TASKS_PER_HOUR", "30")), 3600)
api_limiter = RateLimiter(int(os.getenv("API_PER_MINUTE", "240")), 60)
scheduler = Scheduler(get_store, hub, slots)


async def bounded(awaitable, label: str, timeout: float = 8.0) -> None:
    """Run one cleanup step, but never let it hang a session (and its browser slot) forever."""
    try:
        await asyncio.wait_for(awaitable, timeout)
    except asyncio.TimeoutError:
        logger.warning("Cleanup step %r timed out after %ss", label, timeout)
    except Exception as exc:
        logger.debug("Cleanup step %r failed: %s", label, exc)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if not auth_required():
        logger.warning("ACCESS_TOKEN is not set - the API and browser are open to anyone who can reach this server.")
    if os.getenv("DISABLE_SCHEDULER") != "1":
        scheduler.start()
    yield
    await scheduler.stop()


app = FastAPI(title="BrowserPilot", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=allowed_origins(), allow_methods=["*"], allow_headers=["*"])


# --------------------------------------------------
# Auth + REST API
# --------------------------------------------------

async def require_auth(request: Request) -> None:
    header = request.headers.get("authorization", "")
    token = header.split(" ", 1)[1].strip() if header.lower().startswith("bearer ") else request.query_params.get("token")
    if not token_ok(token):
        raise HTTPException(status_code=401, detail="Invalid or missing access token.")
    if not api_limiter.allow(client_ip(request.headers, request.client)):
        raise HTTPException(status_code=429, detail="Too many requests.")


protected = [Depends(require_auth)]


@app.get("/health")
async def health_check() -> dict:
    return {"status": "ok", "browsers_in_use": MAX_BROWSERS - slots._value, "browsers_max": MAX_BROWSERS}


@app.get("/api/config")
async def get_config() -> dict:
    return {"auth_required": auth_required(), **planner.public_config(),
            "streaming": streaming_enabled(),
            "profiles_encrypted": bool(os.getenv("PROFILE_ENCRYPTION_KEY")),
            "limits": {"max_browsers": MAX_BROWSERS, "tasks_per_hour": task_limiter.limit}}


@app.get("/api/auth/check", dependencies=protected)
async def auth_check() -> dict:
    return {"ok": True}


# ---- history / replay / export ----

@app.get("/api/runs", dependencies=protected)
async def list_runs(limit: int = 50) -> list[dict]:
    return get_store().list_runs(max(1, min(limit, 200)))


@app.get("/api/runs/{run_id}", dependencies=protected)
async def get_run(run_id: str) -> dict:
    run = get_store().get_run(run_id)
    if not run:
        raise HTTPException(404, "Run not found.")
    return run


@app.delete("/api/runs/{run_id}", dependencies=protected)
async def delete_run(run_id: str) -> dict:
    if not get_store().delete_run(run_id):
        raise HTTPException(404, "Run not found.")
    return {"ok": True}


@app.get("/api/runs/{run_id}/screens/{idx}.png", dependencies=protected)
async def run_screenshot(run_id: str, idx: int):
    path = get_store().screenshot_path(run_id, idx)
    if not path:
        raise HTTPException(404, "No screenshot.")
    return FileResponse(path, media_type="image/png")


@app.get("/api/runs/{run_id}/export", dependencies=protected)
async def export_run(run_id: str, fmt: str = "csv") -> Response:
    store = get_store()
    run = store.get_run(run_id)
    if not run:
        raise HTTPException(404, "Run not found.")
    if fmt == "xlsx":
        body = await asyncio.to_thread(store.export_xlsx, run)
        media = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    elif fmt == "csv":
        body, media = store.export_csv(run), "text/csv; charset=utf-8"
    else:
        raise HTTPException(400, "fmt must be csv or xlsx.")
    return Response(body, media_type=media,
                    headers={"Content-Disposition": f'attachment; filename="run-{run_id}.{fmt}"'})


# ---- memory notes ----

class NoteIn(BaseModel):
    text: str = Field(min_length=1, max_length=500)


@app.get("/api/notes", dependencies=protected)
async def list_notes() -> list[dict]:
    return get_store().list_notes()


@app.post("/api/notes", dependencies=protected)
async def add_note(body: NoteIn) -> dict:
    return {"id": get_store().add_note(body.text)}


@app.delete("/api/notes/{note_id}", dependencies=protected)
async def delete_note(note_id: int) -> dict:
    if not get_store().delete_note(note_id):
        raise HTTPException(404, "Note not found.")
    return {"ok": True}


# ---- saved logins ----

@app.get("/api/profiles", dependencies=protected)
async def list_profiles() -> list[dict]:
    return await asyncio.to_thread(get_profiles().list)


@app.delete("/api/profiles/{name}", dependencies=protected)
async def delete_profile(name: str) -> dict:
    try:
        removed = get_profiles().delete(name)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    if not removed:
        raise HTTPException(404, "Profile not found.")
    return {"ok": True}


# ---- workflows + alerts ----

def clean_profile(value: str | None) -> str:
    """Validate a profile name from the API ('' means none)."""
    if not value:
        return ""
    try:
        return normalize_name(value)
    except ValueError as exc:
        raise HTTPException(422, str(exc))


class WorkflowIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    instruction: str = Field(min_length=3, max_length=2000)
    interval_minutes: int | None = Field(default=None, ge=5, le=10080)
    alert_below: float | None = None
    profile: str | None = Field(default=None, max_length=40)


class WorkflowPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    instruction: str | None = Field(default=None, min_length=3, max_length=2000)
    interval_minutes: int | None = Field(default=None, ge=5, le=10080)
    alert_below: float | None = None
    enabled: bool | None = None
    profile: str | None = Field(default=None, max_length=40)


class FromRun(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    interval_minutes: int | None = Field(default=None, ge=5, le=10080)
    alert_below: float | None = None
    profile: str | None = Field(default=None, max_length=40)


@app.get("/api/workflows", dependencies=protected)
async def list_workflows() -> list[dict]:
    return get_store().list_workflows()


@app.post("/api/workflows", dependencies=protected)
async def create_workflow(body: WorkflowIn) -> dict:
    return {"id": get_store().create_workflow(body.name, body.instruction, body.interval_minutes,
                                                body.alert_below, clean_profile(body.profile))}


@app.post("/api/workflows/from-run/{run_id}", dependencies=protected)
async def workflow_from_run(run_id: str, body: FromRun) -> dict:
    store = get_store()
    run = store.get_run(run_id)
    if not run:
        raise HTTPException(404, "Run not found.")
    return {"id": store.create_workflow(body.name, run["instruction"], body.interval_minutes,
                                          body.alert_below, clean_profile(body.profile))}


@app.patch("/api/workflows/{wf_id}", dependencies=protected)
async def patch_workflow(wf_id: int, body: WorkflowPatch) -> dict:
    fields = body.model_dump(exclude_unset=True)
    if "enabled" in fields:
        fields["enabled"] = int(bool(fields["enabled"]))
    if "profile" in fields:
        fields["profile"] = clean_profile(fields["profile"])
    if not get_store().update_workflow(wf_id, **fields):
        raise HTTPException(404, "Workflow not found.")
    return {"ok": True}


@app.delete("/api/workflows/{wf_id}", dependencies=protected)
async def delete_workflow(wf_id: int) -> dict:
    if not get_store().delete_workflow(wf_id):
        raise HTTPException(404, "Workflow not found.")
    return {"ok": True}


@app.post("/api/workflows/{wf_id}/run", dependencies=protected)
async def run_workflow_now(wf_id: int) -> dict:
    wf = get_store().get_workflow(wf_id)
    if not wf:
        raise HTTPException(404, "Workflow not found.")
    if not scheduler.launch(wf):
        raise HTTPException(409, "This workflow is already running.")
    return {"started": True}


@app.get("/api/alerts", dependencies=protected)
async def list_alerts() -> list[dict]:
    return get_store().list_alerts()


@app.post("/api/alerts/{alert_id}/seen", dependencies=protected)
async def alert_seen(alert_id: int) -> dict:
    if not get_store().mark_alert_seen(alert_id):
        raise HTTPException(404, "Alert not found.")
    return {"ok": True}


# --------------------------------------------------
# WebSocket: the live agent session
# --------------------------------------------------

@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket) -> None:
    ip = client_ip(websocket.headers, websocket.client)
    if not token_ok(websocket.query_params.get("token")):
        await websocket.close(code=4401)
        return
    if not ws_limiter.allow(ip):
        await websocket.close(code=4429)
        return

    await websocket.accept()
    send_lock = asyncio.Lock()

    async def send(data: dict[str, Any]) -> None:
        async with send_lock:
            await websocket.send_text(json.dumps(data, default=str))

    async def send_bytes(data: bytes) -> None:
        async with send_lock:
            await websocket.send_bytes(data)

    if slots.locked():
        await send({"type": "error", "data": "The server is busy (all browsers in use). Try again in a minute."})
        await websocket.close(code=1013)
        return

    await slots.acquire()
    hub.add(send)
    logger.info("Client connected (%s)", ip)

    pending_confirms: dict[str, asyncio.Future] = {}
    task_handle: asyncio.Task | None = None
    runner: AgentRunner | None = None
    streamer: Screencaster | None = None

    async def confirm(payload: dict) -> bool:
        cid = uuid.uuid4().hex[:8]
        future = asyncio.get_running_loop().create_future()
        pending_confirms[cid] = future
        await send({"type": "confirm_request", "id": cid, **payload})
        try:
            return await asyncio.wait_for(future, CONFIRM_TIMEOUT)
        except asyncio.TimeoutError:
            return False
        finally:
            pending_confirms.pop(cid, None)
            try:
                await send({"type": "confirm_closed", "id": cid})
            except Exception:
                pass

    try:
        async with launch_browser() as (browser, page):
            session = BrowserSession(browser, page, profiles=get_profiles())

            async def push_tabs() -> None:
                await send({"type": "tabs", "data": await session.tabs_info()})
                await send({"type": "url", "data": session.page.url})

            session.on_change = push_tabs
            await page.goto(BROWSER_START_URL, wait_until="domcontentloaded", timeout=30000)
            await send({"type": "ready"})
            await session.push(send)
            if streaming_enabled():
                streamer = Screencaster(session, send_bytes)
                await streamer.start()

            async def refresh_view() -> None:
                """After manual input: live stream shows the change; otherwise send a screenshot."""
                if streamer and streamer.active:
                    await session.push(send, screenshot=False)
                else:
                    await asyncio.sleep(0.25)
                    await session.push(send)

            def running() -> bool:
                return task_handle is not None and not task_handle.done()

            async def run_task(r: AgentRunner, instruction: str) -> None:
                try:
                    await r.run(instruction)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.exception("Agent task crashed")
                    await send({"type": "error", "data": f"Agent crashed: {exc}"})

            try:
                while True:
                    raw = await websocket.receive_text()
                    try:
                        message = json.loads(raw)
                    except json.JSONDecodeError:
                        await send({"type": "notice", "data": "Invalid JSON message received."})
                        continue
                    if not isinstance(message, dict):
                        continue
                    kind = message.get("type")

                    if kind == "stop":
                        if running():
                            task_handle.cancel()
                            await asyncio.gather(task_handle, return_exceptions=True)
                        for fut in pending_confirms.values():
                            if not fut.done():
                                fut.set_result(False)
                        runner = None
                        await session.push(send)
                        await send({"type": "done", "status": "stopped",
                                    "result": "Stopped. You can control the browser now."})

                    elif kind == "task":
                        if running():
                            await send({"type": "notice", "data": "A task is already running. Stop it first."})
                            continue
                        instruction = message.get("instruction")
                        if not isinstance(instruction, str) or not instruction.strip():
                            await send({"type": "notice", "data": "Task instruction cannot be empty."})
                            continue
                        if not task_limiter.allow(ip):
                            await send({"type": "error", "data": "Task limit reached for this hour. Try again later."})
                            continue
                        provider = message.get("provider")
                        provider = provider if provider in ("auto", "gemini", "groq") else None
                        runner = AgentRunner(session, send, store=get_store(), confirm=confirm, provider=provider)
                        task_handle = asyncio.create_task(run_task(runner, instruction.strip()))

                    elif kind == "pause":
                        if running() and runner and not runner.at_checkpoint:
                            runner.request_pause()
                            await send({"type": "pausing"})

                    elif kind == "resume":
                        if running() and runner:
                            runner.resume()

                    elif kind == "confirm_response":
                        fut = pending_confirms.get(str(message.get("id")))
                        if fut and not fut.done():
                            fut.set_result(bool(message.get("approved")))

                    elif kind in INPUT_TYPES:
                        if running() and not (runner and runner.at_checkpoint):
                            continue  # the agent is driving right now
                        notice = await handle_input(session, message)
                        await refresh_view()
                        if notice:
                            await send({"type": "notice", "data": notice})

                    elif kind == "use_profile":
                        if running():
                            await send({"type": "notice", "data": "Stop or finish the current task before switching logins."})
                            continue
                        try:
                            name = message.get("name") or None
                            loaded = await session.use_profile(name, BROWSER_START_URL)
                        except ValueError as exc:
                            await send({"type": "notice", "data": str(exc)})
                            continue
                        await send({"type": "profile", "data": {"name": session.profile, "loaded": loaded, "saved": False}})
                        await session.push(send)

                    elif kind == "save_profile":
                        try:
                            saved = await session.save_profile(message.get("name") or None)
                        except ValueError as exc:
                            await send({"type": "notice", "data": str(exc)})
                            continue
                        if saved:
                            await send({"type": "profile", "data": {"name": session.profile, "saved": True}})
                        else:
                            await send({"type": "notice", "data": "Pick or create a login profile first."})

                    else:
                        logger.warning("Ignoring unknown message type: %s", kind)
            finally:
                async def cleanup() -> None:
                    if running():
                        task_handle.cancel()
                        await bounded(asyncio.gather(task_handle, return_exceptions=True), "agent task")
                    if streamer:
                        await bounded(streamer.stop(), "screencast")
                    await bounded(session.autosave(), "save login")   # keep the latest login in the active profile

                await run_shielded(cleanup())

    except WebSocketDisconnect:
        logger.info("Client disconnected")
    except Exception as exc:
        logger.exception("Unexpected WebSocket error")
        try:
            await send({"type": "error", "data": str(exc)})
        except Exception:
            pass
    finally:
        hub.remove(send)
        slots.release()
        logger.info("WebSocket session ended")


if __name__ == "__main__":
    import uvicorn

    config = uvicorn.Config(app, host="0.0.0.0", port=int(os.getenv("PORT", "8000")), log_level="info")
    server = uvicorn.Server(config)
    loop_factory = asyncio.ProactorEventLoop if sys.platform == "win32" else None
    asyncio.run(server.serve(), loop_factory=loop_factory)
