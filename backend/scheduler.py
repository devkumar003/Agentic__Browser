"""Saved workflows: unattended scheduled runs and price-drop alerts."""
import asyncio
import logging
import re
from typing import Awaitable, Callable

from agent import AgentRunner, BrowserSession
from executor import launch_browser
from profiles import get_profiles

logger = logging.getLogger(__name__)

CURRENCY_RE = re.compile(r"(?:₹|rs\.?|inr|\$|usd|€|£)\s?(\d[\d,]*(?:\.\d+)?)", re.I)
PRICE_KEY_RE = re.compile(r"(price|fare|cost|amount|total|mrp)", re.I)


def _to_number(value) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        cleaned = re.sub(r"[^\d.]", "", value.replace(",", ""))
        try:
            return float(cleaned) if cleaned else None
        except ValueError:
            return None
    return None


def extract_value(result: str, data) -> float | None:
    """Lowest price-like number in the run's data (or, failing that, its text)."""
    values: list[float] = []
    for row in data or []:
        if isinstance(row, dict):
            for key, val in row.items():
                if PRICE_KEY_RE.search(str(key)):
                    n = _to_number(val)
                    if n and n > 0:
                        values.append(n)
    if not values and result:
        for m in CURRENCY_RE.finditer(result):
            n = _to_number(m.group(1))
            if n and n > 0:
                values.append(n)
    return min(values) if values else None


class Hub:
    """Registry of connected UI clients, used to push alerts."""

    def __init__(self):
        self.clients: set[Callable[[dict], Awaitable[None]]] = set()

    def add(self, send) -> None:
        self.clients.add(send)

    def remove(self, send) -> None:
        self.clients.discard(send)

    async def broadcast(self, message: dict) -> None:
        for send in list(self.clients):
            try:
                await send(message)
            except Exception:
                self.clients.discard(send)


async def _noop(_message: dict) -> None:
    return None


async def run_workflow(wf: dict, *, store, hub: Hub, slots: asyncio.Semaphore, runner_kwargs: dict | None = None) -> dict:
    """Run one workflow headlessly, record the outcome and raise an alert if needed."""
    profiles, name, state = get_profiles(), wf.get("profile") or "", None
    if name:
        try:
            state = profiles.load(name)
        except Exception as exc:
            logger.warning("Workflow %s: could not load profile %r: %s", wf["id"], name, exc)
    async with slots:
        async with launch_browser(storage_state=state) as (browser, page):
            session = BrowserSession(browser, page, profile=name if state else None, profiles=profiles)
            runner = AgentRunner(session, _noop, store=store, interactive=False,
                                 source=f"workflow:{wf['id']}", **(runner_kwargs or {}))
            outcome = await runner.run(wf["instruction"])

    value = extract_value(outcome["result"], outcome["data"])
    store.record_workflow_run(wf["id"], outcome["status"], outcome["result"], value)

    threshold = wf.get("alert_below")
    if value is not None and threshold is not None and value < threshold:
        message = f"{wf['name']}: found {value:g}, below your alert level of {threshold:g}"
        alert_id = store.add_alert(wf["id"], outcome["run_id"], message, value)
        await hub.broadcast({"type": "alert", "id": alert_id, "message": message,
                             "value": value, "workflow_id": wf["id"]})
    return {**outcome, "value": value}


class Scheduler:
    def __init__(self, get_store, hub: Hub, slots: asyncio.Semaphore, tick: float = 30.0):
        self.get_store, self.hub, self.slots, self.tick = get_store, hub, slots, tick
        self.running: set[int] = set()
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    async def _loop(self) -> None:
        while True:
            try:
                for wf in self.get_store().due_workflows():
                    self.launch(wf)
            except Exception:
                logger.exception("Scheduler tick failed")
            await asyncio.sleep(self.tick)

    def launch(self, wf: dict) -> bool:
        """Start a workflow run in the background (False if it is already running)."""
        if wf["id"] in self.running:
            return False
        self.running.add(wf["id"])
        asyncio.create_task(self._run(wf))
        return True

    async def _run(self, wf: dict) -> None:
        try:
            await run_workflow(wf, store=self.get_store(), hub=self.hub, slots=self.slots)
        except Exception:
            logger.exception("Workflow %s failed", wf["id"])
            self.get_store().record_workflow_run(wf["id"], "error", "Workflow crashed before finishing.", None)
        finally:
            self.running.discard(wf["id"])
