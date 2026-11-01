"""Browser session (tabs + manual input), risk checks and the agent loop.

The same AgentRunner serves interactive WebSocket sessions and unattended
scheduled workflows; only the `send`, `confirm` and `interactive` arguments differ.
"""
import asyncio
import json
import logging
import os
import re
from typing import Any, Awaitable, Callable
from urllib.parse import quote_plus, urlparse

from dom_utils import (detect_blocker, frame_for_id, get_dom_snapshot, get_numbered_snapshot,
                       get_page_text, snapshot_meta)
from executor import execute_action, goto_with_retry, take_screenshot
from planner import UsageMeter, get_next_actions, verify_completion
from profiles import normalize_name
from security import check_url_async, install_network_guard

logger = logging.getLogger(__name__)

SendFn = Callable[[dict], Awaitable[None]]
ConfirmFn = Callable[[dict], Awaitable[bool]]

MAX_STEPS = int(os.getenv("MAX_STEPS", "20"))
MAX_VERIFY_REJECTIONS = 2
MAX_CONSECUTIVE_ERRORS = 3
VIEWPORT = {"width": 1280, "height": 720}
INPUT_TYPES = {"mouse_click", "mouse_wheel", "key_press", "type_text",
               "navigate_url", "nav", "tab_switch", "tab_new", "tab_close"}
TAB_ACTIONS = {"new_tab", "switch_tab", "close_tab", "back", "forward"}


# ==================================================
# Browser session: tabs + manual control
# ==================================================

class BrowserSession:
    """Wraps a Playwright browser context and tracks the active tab and login profile."""

    def __init__(self, browser, page, *, profile: str | None = None, profiles=None):
        self.browser = browser
        self.context = page.context
        self._page = page
        self.profile = profile          # name of the saved-login profile in use (or None)
        self.profiles = profiles        # a profiles.ProfileStore
        self.on_change: Callable[[], Awaitable[None]] | None = None   # tab list changed
        self.on_active: Callable[[Any], Awaitable[None]] | None = None  # active page changed
        self.context.on("page", self._handle_new_page)
        page.on("close", self._handle_closed)

    @property
    def page(self):
        return self._page

    @page.setter
    def page(self, value) -> None:
        changed = value is not self._page
        self._page = value
        if changed and self.on_active:
            asyncio.ensure_future(self._safe_active(value))

    async def _safe_active(self, page) -> None:
        try:
            await self.on_active(page)
        except Exception as exc:
            logger.debug("active-page hook failed: %s", exc)

    # -- saved logins --
    async def save_profile(self, name: str | None = None) -> bool:
        name = name or self.profile
        if not name or self.profiles is None:
            return False
        self.profiles.save(name, await self.context.storage_state())
        self.profile = normalize_name(name)
        return True

    async def autosave(self) -> bool:
        """Persist the current login (cookies etc.) if a profile is active. Never raises."""
        if not self.profile:
            return False
        try:
            return await self.save_profile()
        except Exception as exc:
            logger.warning("Could not save profile %r: %s", self.profile, exc)
            return False

    async def use_profile(self, name: str | None, start_url: str | None = None) -> bool:
        """Switch to a fresh browser context signed in with profile `name` (None = anonymous).

        Returns True when saved cookies were loaded.
        """
        await self.autosave()                      # keep the login we are leaving
        state, loaded = None, False
        if name:
            name = normalize_name(name)
            state = self.profiles.load(name) if self.profiles is not None else None
            loaded = state is not None
        old = self.context
        ctx = await self.browser.new_context(viewport=VIEWPORT, **({"storage_state": state} if state else {}))
        await install_network_guard(ctx)
        page = await ctx.new_page()
        page.set_default_timeout(15000)
        page.set_default_navigation_timeout(30000)
        ctx.on("page", self._handle_new_page)
        page.on("close", self._handle_closed)
        self.context, self.profile = ctx, name or None
        self.page = page
        if start_url:
            await goto_with_retry(page, start_url, wait_until="domcontentloaded", timeout=30000)
        try:
            await old.close()
        except Exception:
            pass
        self._notify()
        return loaded

    # -- events (called by Playwright) --
    def _notify(self) -> None:
        if self.on_change:
            asyncio.ensure_future(self._safe_notify())

    async def _safe_notify(self) -> None:
        try:
            await self.on_change()
        except Exception as exc:  # never let UI updates break the browser
            logger.debug("tab notify failed: %s", exc)

    def _handle_new_page(self, page) -> None:
        page.set_default_timeout(15000)
        page.set_default_navigation_timeout(30000)
        page.on("close", self._handle_closed)
        self.page = page  # a new tab/popup becomes the active one
        self._notify()

    def _handle_closed(self, page) -> None:
        if page is self.page:
            remaining = self.open_pages()
            if remaining:
                self.page = remaining[-1]
        self._notify()

    # -- helpers --
    def open_pages(self) -> list:
        return [p for p in self.context.pages if not p.is_closed()]

    async def ensure_page(self):
        if self.page.is_closed():
            pages = self.open_pages()
            self.page = pages[-1] if pages else await self.context.new_page()
        return self.page

    async def tabs_info(self) -> list[dict]:
        out = []
        for i, p in enumerate(self.open_pages()):
            try:
                title = await asyncio.wait_for(p.title(), 2)
            except Exception:
                title = ""
            out.append({"index": i, "title": (title or "New tab")[:40], "url": p.url, "active": p is self.page})
        return out

    async def tabs_text(self) -> str:
        tabs = await self.tabs_info()
        if len(tabs) < 2:
            return ""
        return "\n".join(f"[{t['index']}]{'*' if t['active'] else ''} {t['title']} - {t['url']}" for t in tabs)

    async def switch(self, index: int) -> None:
        pages = self.open_pages()
        if not 0 <= index < len(pages):
            raise ValueError(f"No tab with index {index}.")
        self.page = pages[index]
        await self.page.bring_to_front()
        self._notify()

    async def new_tab(self, url: str | None = None) -> None:
        if url:
            err = await check_url_async(url)
            if err:
                raise ValueError(err)
        page = await self.context.new_page()  # "page" event makes it active
        self.page = page
        if url:
            await goto_with_retry(page, url, wait_until="domcontentloaded", timeout=30000)

    async def close_tab(self, index: int | None = None) -> None:
        pages = self.open_pages()
        if len(pages) <= 1:
            raise ValueError("Cannot close the only open tab.")
        target = self.page if index is None else pages[index]
        await target.close()

    async def push(self, send: SendFn, screenshot: bool = True) -> None:
        """Send screenshot, URL and tab list to the UI."""
        page = await self.ensure_page()
        if screenshot:
            shot = await take_screenshot(page)
            if shot:
                await send({"type": "screenshot", "data": shot})
        await send({"type": "url", "data": page.url})
        await send({"type": "tabs", "data": await self.tabs_info()})


def normalize_address(text: str) -> str:
    """Turn what the user typed in the URL bar into a URL (or a search)."""
    text = text.strip()
    if "://" in text:
        return text
    if " " in text or "." not in text:
        return "https://www.google.com/search?q=" + quote_plus(text)
    return "https://" + text


async def handle_input(session: BrowserSession, message: dict) -> str | None:
    """Apply one manual user action. Returns a notice string on failure."""
    kind = message.get("type")
    try:
        page = await session.ensure_page()
        vp = page.viewport_size or VIEWPORT

        if kind == "mouse_click":
            x, y = float(message.get("x", -1)), float(message.get("y", -1))
            if not (0 <= x <= 1 and 0 <= y <= 1):
                return None
            await page.mouse.click(x * vp["width"], y * vp["height"])
            await page.wait_for_timeout(60)

        elif kind == "mouse_wheel":
            dy = max(-3000.0, min(3000.0, float(message.get("dy", 0))))
            await page.mouse.wheel(0, dy)

        elif kind == "key_press":
            key = message.get("key")
            if isinstance(key, str) and 0 < len(key) <= 20:
                await page.keyboard.press(key)

        elif kind == "type_text":
            text = message.get("text")
            if isinstance(text, str) and 0 < len(text) <= 500:
                await page.keyboard.type(text)

        elif kind == "navigate_url":
            url = normalize_address(str(message.get("url", "")))
            err = await check_url_async(url)
            if err:
                return err
            await goto_with_retry(page, url, wait_until="domcontentloaded", timeout=30000)

        elif kind == "nav":
            action = message.get("action")
            if action == "back":
                await page.go_back(wait_until="domcontentloaded", timeout=15000)
            elif action == "forward":
                await page.go_forward(wait_until="domcontentloaded", timeout=15000)
            elif action == "reload":
                await page.reload(wait_until="domcontentloaded", timeout=30000)

        elif kind == "tab_switch":
            await session.switch(int(message.get("index", 0)))
        elif kind == "tab_new":
            url = message.get("url")
            await session.new_tab(normalize_address(url) if url else None)
        elif kind == "tab_close":
            idx = message.get("index")
            await session.close_tab(int(idx) if idx is not None else None)

    except Exception as exc:
        logger.warning("Manual input %s failed: %s", kind, exc)
        return f"{kind} failed: {str(exc).splitlines()[0][:140]}"
    return None


# ==================================================
# Risk assessment (human confirmation gate)
# ==================================================

RISKY_CLICK = re.compile(
    r"\b(pay(ment)?(\s+now)?|place\s+(your\s+)?order|buy(\s+now)?|confirm\s+(order|booking|payment|purchase)|"
    r"book\s+now|complete\s+(purchase|order|booking)|proceed\s+to\s+pay|make\s+payment|check\s*out|"
    r"purchase|subscribe|donate|delete\s+(my\s+)?account|submit\s+order|order\s+now|"
    # Spanish / Portuguese / French / German
    r"pagar|comprar(\s+ahora)?|finalizar\s+(la\s+)?(compra|pedido)|realizar\s+pedido|"
    r"payer|acheter|commander|valider\s+(la\s+)?commande|passer\s+(la\s+)?commande|"
    r"jetzt\s+kaufen|kaufen|bezahlen|zahlungspflichtig\s+bestellen)\b", re.I)
# Scripts without word boundaries (Devanagari marks are not \w), so these are plain substrings.
RISKY_CLICK_I18N = re.compile(
    r"(भुगतान|खरीदें|खरीद\s*लें|अभी\s*खरीद|ऑर्डर\s*करें|ऑर्डर\s*की\s*पुष्टि|पेमेंट|"
    r"付款|支付|购买|立即购买|结算|提交订单|購入|支払|注文を確定|결제|구매|주문하기)")
SENSITIVE_FIELD = re.compile(
    r"(passw|card.?n(um|o)|cc-num|cvv|cvc|security.?code|\botp\b|\bpin\b|"
    r"contrase|mot.?de.?passe|passwort|tarjeta|carte|kartennummer|पासवर्ड|कार्ड|सीवीवी|ओटीपी|密码|カード)", re.I)


def is_risky_label(text: str) -> bool:
    return bool(RISKY_CLICK.search(text) or RISKY_CLICK_I18N.search(text))


_TARGET_JS = """el => {
  const f = el.closest ? el.closest('form') : null;
  let form = null;
  if (f) {
    const submit = Array.from(f.querySelectorAll('button,input[type=submit],input[type=button]'))
      .map(b => (b.innerText || b.value || b.getAttribute('aria-label') || '').trim()).join(' | ').slice(0, 300);
    form = {
      submit,
      card: !!f.querySelector('[autocomplete^="cc-"],[name*="card" i],[name*="cvv" i],[name*="cvc" i],[id*="card" i],[id*="cvv" i]'),
      password: !!f.querySelector('input[type=password]'),
    };
  }
  return {
    text: (el.innerText || el.textContent || '').trim().slice(0, 80),
    aria: el.getAttribute('aria-label') || '', value: el.value || '',
    title: el.getAttribute('title') || '', type: el.getAttribute('type') || '',
    name: el.getAttribute('name') || '', autocomplete: el.getAttribute('autocomplete') || '',
    placeholder: el.getAttribute('placeholder') || '',
    isSubmit: !!(el.matches && el.matches('button:not([type=button]):not([type=reset]),input[type=submit]')),
    form,
  };
}"""

_FOCUS_JS = "() => { const el = document.activeElement; if (!el || el === document.body || el.tagName === 'IFRAME') return null; return (" + _TARGET_JS + ")(el); }"


async def describe_focused(page) -> dict | None:
    """Facts about the element that currently has keyboard focus (main page or any iframe)."""
    for frame in page.frames:
        try:
            info = await frame.evaluate(_FOCUS_JS)
        except Exception:
            continue
        if info:
            return info
    return None


async def describe_target(root, selector: str) -> dict | None:
    """Facts about the element a selector points at (root = page or iframe)."""
    try:
        return await root.locator(selector).first.evaluate(_TARGET_JS, timeout=2000)
    except Exception:
        return None


def label_from_info(info: dict | None) -> str:
    if not info:
        return ""
    for key in ("text", "aria", "placeholder", "value", "title", "name"):
        if info.get(key):
            return " ".join(str(info[key]).split())[:50]
    return ""


def _risk_from_info(kind: str, info: dict | None, key: str | None = None) -> str | None:
    if not info:
        return None
    form = info.get("form") or {}
    if kind == "click":
        label = " ".join(str(info.get(k) or "") for k in ("text", "aria", "value", "title")).strip()
        if is_risky_label(label):
            return f'Clicking "{label[:60]}" looks like a purchase, payment or irreversible action.'
        if info.get("isSubmit") and form.get("card"):
            return "This button submits a form that contains card details."
    elif kind == "type":
        meta = " ".join(str(info.get(k) or "") for k in ("type", "name", "autocomplete", "aria", "placeholder"))
        if info.get("type") == "password" or SENSITIVE_FIELD.search(meta):
            return "The agent wants to type into a password / card / OTP field."
    elif kind == "press" and key == "Enter":
        if form.get("card"):
            return "Pressing Enter here would submit a form that contains card details."
        if form.get("submit") and is_risky_label(form["submit"]):
            return "Pressing Enter here would submit a purchase / payment form."
    return None


async def assess_risk(page, action: dict, frame=None, info: dict | None = None) -> str | None:
    """Return a human-readable reason if `action` needs the user's approval."""
    kind, selector = action.get("action"), action.get("selector")
    if kind in ("click", "type", "select") and selector:
        info = info or await describe_target(frame or page, selector)
        return _risk_from_info(kind, info)
    if kind == "press" and action.get("key") == "Enter":
        info = await describe_target(frame or page, selector) if selector else await describe_focused(page)
        return _risk_from_info("press", info, "Enter")
    # Position-based actions cannot be inspected, so judge by what the page offers.
    if kind == "click_at":
        text = await get_page_text(page, 3000)
        if is_risky_label(text):
            return "Clicking by position on a page that has purchase / payment buttons."
    elif kind == "type_keys":
        if SENSITIVE_FIELD.search(await get_page_text(page, 3000)):
            return "Typing on a page that asks for a password, card or OTP."
    return None


# ==================================================
# Agent runner
# ==================================================

def clean_data(data: Any) -> list[dict] | None:
    """Normalise the model's `data` field into a flat list of dict rows."""
    if not isinstance(data, list) or not data:
        return None
    rows = []
    for item in data[:500]:
        rows.append(item if isinstance(item, dict) else {"value": item})
    return rows


async def settle(page) -> None:
    """Give the page a moment to react to an action."""
    try:
        await page.wait_for_load_state("domcontentloaded", timeout=3000)
    except Exception:
        pass
    await page.wait_for_timeout(400)


class AgentRunner:
    def __init__(self, session: BrowserSession, send: SendFn, *, store=None,
                 confirm: ConfirmFn | None = None, interactive: bool = True,
                 provider: str | None = None, source: str = "manual",
                 max_steps: int | None = None, verify: bool = True, use_memory: bool = True,
                 vision: bool | None = None, planner_fn=None, verifier_fn=None):
        self.session, self.send, self.store = session, send, store
        self.confirm, self.interactive = confirm, interactive
        self.provider, self.source = provider, source
        self.max_steps = max_steps or MAX_STEPS
        self.verify, self.use_memory = verify, use_memory
        self.vision = (os.getenv("VISION", "1") != "0") if vision is None else vision
        self.planner_fn = planner_fn or get_next_actions
        self.verifier_fn = verifier_fn or verify_completion
        self.meter = UsageMeter()
        self.run_id: str | None = None
        self.step_idx = 0
        self.at_checkpoint = False  # True while parked waiting for Resume
        self.pause_reason = ""
        self._resume = asyncio.Event()
        self._resume.set()

    # ---------- pause / hand-off ----------
    def request_pause(self, reason: str = "Paused by you") -> None:
        self.pause_reason = reason
        self._resume.clear()

    def resume(self) -> None:
        self._resume.set()

    async def _checkpoint(self) -> None:
        """Block here (between steps) while paused."""
        if self._resume.is_set():
            return
        self.at_checkpoint = True
        await self.session.push(self.send)
        await self.send({"type": "paused", "reason": self.pause_reason})
        try:
            await self._resume.wait()
        finally:
            self.at_checkpoint = False
        await self.send({"type": "resumed"})

    async def _handoff(self, reason: str, kind: str = "help") -> None:
        self.request_pause(reason)
        await self.send({"type": "handoff", "reason": reason, "kind": kind})
        await self._checkpoint()
        if await self.session.autosave():      # the user probably just logged in: remember it
            await self.send({"type": "profile", "data": {"name": self.session.profile, "saved": True}})

    # ---------- public entry ----------
    async def run(self, instruction: str) -> dict:
        if self.store:
            self.run_id = self.store.create_run(instruction, self.provider or "", self.source)
        status, result, data = "error", "", None
        try:
            status, result, data = await self._loop(instruction)
        except asyncio.CancelledError:
            status, result = "stopped", "Stopped by user."
            raise
        except Exception as exc:
            logger.exception("Agent crashed")
            result = f"Agent crashed: {exc}"
            await self.send({"type": "error", "data": result})
        finally:
            if self.store and self.run_id:
                try:
                    self.store.finish_run(self.run_id, status, result, data, self.meter.as_dict())
                except Exception:
                    logger.exception("Could not save run")
        return {"status": status, "result": result, "data": data, "run_id": self.run_id}

    # ---------- helpers ----------
    async def _record_step(self, action: dict, shot: str | None, url: str) -> None:
        if self.store and self.run_id:
            try:
                self.store.add_step(self.run_id, self.step_idx, action, url, shot)
            except Exception:
                logger.exception("Could not save step")
        self.step_idx += 1
        await self.send({"type": "step", "action": action, "screenshot": shot, "url": url})
        await self.session.push(self.send, screenshot=False)

    async def _ask_confirm(self, action: dict, reason: str) -> bool:
        if not self.interactive or not self.confirm:
            return False  # unattended runs never perform risky actions
        shot = await take_screenshot(await self.session.ensure_page())
        return bool(await self.confirm({"action": action, "reason": reason, "screenshot": shot}))

    async def _tab_action(self, action: dict) -> str | None:
        kind = action.get("action")
        try:
            page = await self.session.ensure_page()
            if kind == "new_tab":
                await self.session.new_tab(action.get("url"))
            elif kind == "switch_tab":
                await self.session.switch(int(action.get("index", 0)))
            elif kind == "close_tab":
                await self.session.close_tab(action.get("index"))
            elif kind == "back":
                await page.go_back(wait_until="domcontentloaded", timeout=15000)
            elif kind == "forward":
                await page.go_forward(wait_until="domcontentloaded", timeout=15000)
        except Exception as exc:
            return f"Action {kind} failed: {str(exc).splitlines()[0][:160]}"
        return None

    async def _finish(self, status: str, result: str, data) -> tuple:
        if status == "done":
            await self.session.autosave()      # keep refreshed cookies
        await self.session.push(self.send)
        await self.send({"type": "done", "status": status, "result": result, "data": data,
                         "run_id": self.run_id, "usage": self.meter.as_dict()})
        return status, result, data

    # ---------- the loop ----------
    async def _loop(self, instruction: str) -> tuple:
        history: list[dict] = []
        memory = self.store.memory_context() if (self.store and self.use_memory) else ""
        turns = rejections = errors = repeats = 0
        handled: set = set()
        last_key = None

        while turns < self.max_steps:
            await self._checkpoint()
            page = await self.session.ensure_page()

            # -- human needed? (captcha / login) --
            blocker = await detect_blocker(page)
            if blocker:
                key = (urlparse(page.url).hostname, blocker["kind"])
                if key not in handled:
                    handled.add(key)
                    if not self.interactive:
                        return await self._finish("blocked", f"Blocked: {blocker['reason']}", None)
                    await self._handoff(f"{blocker['reason']} Do it in the browser, then press Resume.", blocker["kind"])
                    history.append({"action": "human_handoff", "note": f"{blocker['reason']} The user handled it."})
                    continue

            # -- observe --
            try:
                dom = await get_numbered_snapshot(page)
            except Exception:
                try:
                    dom = await get_dom_snapshot(page)
                except Exception as exc:
                    msg = f"Could not read the page: {exc}"
                    await self.send({"type": "error", "data": msg})
                    return "error", msg, None
            try:
                title = await page.title()
            except Exception:
                title = ""

            # Canvas pages, nearly empty pages, or repeated failures: let the model see the page.
            meta = snapshot_meta(page)
            shot = None
            if self.vision and (meta["canvas"] or meta["count"] < 3 or errors >= 2):
                shot = await take_screenshot(page)

            # -- plan --
            turns += 1
            try:
                actions = await self.planner_fn(
                    instruction, page.url, title, dom, history, memory=memory,
                    tabs=await self.session.tabs_text(), provider=self.provider, meter=self.meter,
                    screenshot_b64=shot)
            except Exception as exc:
                msg = f"Planner failed: {exc}"
                await self.send({"type": "error", "data": msg})
                return "error", msg, None
            await self.send({"type": "usage", **self.meter.as_dict()})

            if not isinstance(actions, list):
                msg = "Planner returned an invalid response."
                await self.send({"type": "error", "data": msg})
                return "error", msg, None
            if not actions:  # legacy "[]" == finished
                return await self._finish("done", "", None)

            # -- act --
            replan = False
            for action in actions:
                if replan:
                    break
                if not isinstance(action, dict):
                    history.append({"action": "invalid", "error": f"Not an object: {str(action)[:80]}"})
                    break
                kind = action.get("action")

                if kind == "finish":
                    result, data = str(action.get("result", "")), clean_data(action.get("data"))
                    if self.verify and (result or data) and rejections < MAX_VERIFY_REJECTIONS:
                        await self.send({"type": "status", "data": "Verifying result…"})
                        ok, reason = await self.verifier_fn(
                            instruction, page.url, title, await get_page_text(page), result, data,
                            history, provider=self.provider, meter=self.meter)
                        if not ok:
                            rejections += 1
                            history.append({"action": "finish", "result": result[:200], "error":
                                            f"Verifier rejected this: {reason}. Keep working until it is truly done, "
                                            "or use ask_user / finish with the blocker."})
                            await self.send({"type": "status", "data": f"Not done yet: {reason}"})
                            break
                    return await self._finish("done", result, data)

                if kind == "ask_user":
                    msg = str(action.get("message") or "The agent needs your help.")
                    if not self.interactive:
                        return await self._finish("blocked", f"Needs a human: {msg}", None)
                    await self._handoff(msg, "ask")
                    history.append({"action": "ask_user", "message": msg[:200], "note": "User responded and resumed."})
                    break

                # -- run the action --
                exec_action = dict(action)
                if "id" in action and not action.get("selector"):
                    try:
                        exec_action["selector"] = f'[data-agent-id="{int(action["id"])}"]'
                    except (TypeError, ValueError):
                        exec_action["selector"] = None

                err = None
                page = await self.session.ensure_page()
                frame = frame_for_id(page, action["id"]) if action.get("id") is not None else None
                if kind in TAB_ACTIONS:
                    err = await self._tab_action(action)
                else:
                    if kind == "navigate":
                        err = await check_url_async(str(action.get("url", "")))
                    info = None
                    if not err and exec_action.get("selector") and kind in ("click", "type", "select"):
                        info = await describe_target(frame or page, exec_action["selector"])
                        label = label_from_info(info)
                        if label:
                            action["label"] = label      # shown in the UI timeline and history
                    if not err:
                        reason = await assess_risk(page, exec_action, frame, info)
                        if reason and not await self._ask_confirm(action, reason):
                            denied = {**action, "error": "The user DENIED this action. Do not retry it; "
                                      "finish and report that you stopped before it."}
                            history.append(denied)
                            await self._record_step(denied, None, page.url)
                            replan = True
                            continue
                    if not err:
                        try:
                            err = await execute_action(page, exec_action, frame=frame)
                        except Exception as exc:
                            err = str(exc)
                        if "extracted" in exec_action:
                            action["extracted"] = exec_action["extracted"]

                page = await self.session.ensure_page()
                if err:
                    failed = {**action, "error": str(err)[:400]}
                    history.append(failed)
                    await self._record_step(failed, None, page.url)
                    errors += 1
                    last_key = None
                    if errors >= MAX_CONSECUTIVE_ERRORS:
                        errors = 0
                        history.append({"action": "note", "note": "Several actions failed in a row. "
                                        "Re-read PAGE_STATE and try a different approach."})
                    replan = True
                    continue

                errors = 0
                if kind != "wait":
                    await settle(page)
                history.append(action)
                await self._record_step(action, await take_screenshot(page), page.url)

                key = json.dumps({k: v for k, v in action.items() if k != "extracted"}, sort_keys=True, default=str)
                repeats = repeats + 1 if key == last_key else 1
                last_key = key
                if repeats >= 3:
                    history.append({"action": "note", "note": "You repeated the same action 3 times without progress. "
                                    "Try something different, ask_user, or finish with the blocker."})
                    repeats, replan = 0, True

        msg = (f"Stopped after {self.max_steps} steps without confirming completion. "
               "You can take over the browser yourself.")
        await self.session.push(self.send)
        await self.send({"type": "error", "data": msg})
        return "incomplete", msg, None
