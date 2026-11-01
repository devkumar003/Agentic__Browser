import asyncio
import logging
import re
import weakref
from urllib.parse import urlparse

from bs4 import BeautifulSoup, Tag
from playwright.async_api import Frame, Page, Error as PlaywrightError

logger = logging.getLogger(__name__)

# Tags that carry little or no useful information for an LLM planner.
STRIP_TAGS = {
    "script", "style", "svg", "noscript", "iframe",
    "head", "meta", "link", "path", "symbol", "defs",
}

KEEP_ATTRS = {
    "id", "class", "name", "type", "placeholder", "value",
    "href", "aria-label", "role", "title", "alt", "for",
    "data-testid", "data-id", "data-component-type", "data-asin",
    "data-cel-widget", "aria-labelledby", "aria-describedby",
    "aria-expanded", "aria-controls", "autocomplete",
}

MAX_CHARS = 12_000
DOM_RETRIES = 4
RETRY_DELAY_SECONDS = 0.6


async def get_dom_snapshot(page: Page) -> str:
    """Return a simplified HTML snapshot, retrying if navigation replaces the DOM."""
    last_error = None

    for attempt in range(1, DOM_RETRIES + 1):
        if page.is_closed():
            raise RuntimeError("Cannot capture DOM: browser page is already closed")

        try:
            # Wait for the document to exist. Do not wait for networkidle: large
            # shopping sites often keep network requests running continuously.
            try:
                await page.wait_for_load_state("domcontentloaded", timeout=8000)
            except PlaywrightError:
                # A timeout can happen on busy pages; the body read below is
                # still attempted and will be retried if navigation is ongoing.
                pass

            # A short settling delay reduces races with client-side redirects.
            await page.wait_for_timeout(250)

            # Use one browser-side operation to read the body. This avoids the
            # extra locator resolution performed by locator.inner_html().
            raw_html = await page.evaluate(
                "() => document.body ? document.body.innerHTML : ''"
            )

            if not raw_html:
                raise RuntimeError("The page body is not available yet")

            soup = BeautifulSoup(raw_html, "lxml")
            _strip_noise(soup)
            _remove_hidden(soup)
            _prune_attrs(soup)

            snapshot = _collapse_whitespace(soup.prettify())[:MAX_CHARS]
            logger.info(
                "DOM snapshot captured successfully (%s chars, attempt %s)",
                len(snapshot), attempt,
            )
            return snapshot

        except (PlaywrightError, RuntimeError) as exc:
            last_error = exc
            logger.warning(
                "DOM snapshot attempt %s/%s failed: %s",
                attempt, DOM_RETRIES, exc,
            )
            if attempt < DOM_RETRIES:
                await asyncio.sleep(RETRY_DELAY_SECONDS * attempt)

    raise RuntimeError(
        f"Could not capture DOM after {DOM_RETRIES} attempts: {last_error}"
    ) from last_error


def _strip_noise(soup: BeautifulSoup) -> None:
    """Remove tags that are not useful for page understanding."""
    for tag_name in STRIP_TAGS:
        for element in soup.find_all(tag_name):
            element.decompose()


def _prune_attrs(soup: BeautifulSoup) -> None:
    """Keep useful selector and accessibility attributes only."""
    for element in soup.find_all(True):
        if not isinstance(element, Tag):
            continue
        for attr in list(element.attrs):
            if attr not in KEEP_ATTRS:
                del element.attrs[attr]


def _remove_hidden(soup: BeautifulSoup) -> None:
    """Remove elements explicitly hidden with inline CSS."""
    for element in list(soup.find_all(True)):
        if not isinstance(element, Tag):
            continue
        style = str((element.attrs or {}).get("style", ""))
        normalized_style = style.replace(" ", "").lower()
        if "display:none" in normalized_style or "visibility:hidden" in normalized_style:
            element.decompose()


def _collapse_whitespace(text: str) -> str:
    """Collapse excessive whitespace while preserving readable HTML."""
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    return text.strip()


# ==================================================
# Numbered-element snapshot (what the planner reads)
# ==================================================

MAX_ELEMENTS = 150
MAX_PAGE_TEXT = 5000
MAX_FRAME_TEXT = 800
MAX_FRAMES = 8

# Runs inside one frame. Walks open shadow roots too. Numbers continue from startId so
# ids stay unique across the main page and all of its iframes.
_NUMBERED_JS = """
({ maxEls, startId, textLimit }) => {
  const SEL = 'a[href],button,input,select,textarea,summary,[role=button],[role=link],[role=tab],' +
    '[role=menuitem],[role=option],[role=checkbox],[role=radio],[role=switch],[role=combobox],' +
    '[onclick],[tabindex]:not([tabindex="-1"]),[contenteditable=""],[contenteditable="true"]';
  const all = [];
  const deep = (root) => {
    for (const el of root.querySelectorAll('*')) {
      all.push(el);
      if (el.shadowRoot) deep(el.shadowRoot);
    }
  };
  deep(document);
  for (const el of all) if (el.hasAttribute('data-agent-id')) el.removeAttribute('data-agent-id');

  const vh = window.innerHeight, vw = window.innerWidth;
  const clip = (s, n) => (s || '').replace(/\\s+/g, ' ').trim().slice(0, n);
  const items = [];
  let n = startId;
  let canvas = false;
  for (const el of all) {
    if (el.tagName === 'CANVAS') {
      const r = el.getBoundingClientRect();
      if (r.width * r.height > 0.35 * vw * vh) canvas = true;
    }
    if (items.length >= maxEls) continue;
    if (!el.matches(SEL)) continue;
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) continue;
    if (r.bottom < 0 || r.top > vh * 2 || r.right < 0 || r.left > vw) continue;
    const st = getComputedStyle(el);
    if (st.visibility === 'hidden' || st.display === 'none' || parseFloat(st.opacity) === 0) continue;
    if (el.tagName === 'INPUT' && el.type === 'hidden') continue;
    n += 1;
    el.setAttribute('data-agent-id', String(n));
    const tag = el.tagName.toLowerCase();
    const item = { id: n, tag, role: el.getAttribute('role') || '' };
    if (tag === 'input') item.type = el.type || 'text';
    if (tag === 'select') {
      item.options = Array.from(el.options).slice(0, 12).map(o => clip(o.text, 30));
      item.value = clip(el.options[el.selectedIndex]?.text, 30);
    } else if (tag === 'input' || tag === 'textarea') {
      item.value = (el.type === 'password') ? '' : clip(el.value, 40);
    }
    item.text = clip(el.innerText || el.textContent, 80);
    item.aria = clip(el.getAttribute('aria-label'), 60);
    item.placeholder = clip(el.getAttribute('placeholder'), 40);
    item.name = clip(el.getAttribute('name'), 30);
    item.href = tag === 'a' ? clip(el.getAttribute('href'), 80) : '';
    if (el.checked) item.checked = true;
    if (el.disabled) item.disabled = true;
    item.offscreen = r.bottom < 0 || r.top > vh;
    items.push(item);
  }
  return {
    items, canvas,
    text: clip(document.body ? document.body.innerText : '', textLimit),
    scrollY: Math.round(window.scrollY),
    scrollMax: Math.max(0, Math.round(document.documentElement.scrollHeight - vh)),
  };
}
"""


def _format_item(it: dict) -> str:
    bits = [f"[{it['id']}]", it["tag"] + (f":{it['type']}" if it.get("type") else "")]
    if it.get("role") and it["role"] != it["tag"]:
        bits.append(f"role={it['role']}")
    label = it.get("text") or it.get("aria") or it.get("placeholder") or it.get("name")
    if label:
        bits.append(f'"{label}"')
    if it.get("aria") and it.get("aria") != label:
        bits.append(f'aria="{it["aria"]}"')
    if it.get("placeholder") and it.get("placeholder") != label:
        bits.append(f'placeholder="{it["placeholder"]}"')
    if it.get("value"):
        bits.append(f'value="{it["value"]}"')
    if it.get("options"):
        bits.append("options=" + " | ".join(it["options"]))
    if it.get("href"):
        bits.append(f'href={it["href"]}')
    for flag in ("checked", "disabled"):
        if it.get(flag):
            bits.append(flag)
    if it.get("offscreen"):
        bits.append("(below fold)")
    return " ".join(bits)


# page -> {"ranges": [(first_id, last_id, frame)], "canvas": bool, "count": int}
_SNAPSHOT_META: "weakref.WeakKeyDictionary" = weakref.WeakKeyDictionary()


def snapshot_meta(page: Page) -> dict:
    return _SNAPSHOT_META.get(page, {"ranges": [], "canvas": False, "count": 0})


def frame_for_id(page: Page, element_id) -> Frame | None:
    """The iframe a numbered element lives in (None for the main page)."""
    try:
        n = int(element_id)
    except (TypeError, ValueError):
        return None
    for lo, hi, frame in snapshot_meta(page)["ranges"]:
        if lo <= n <= hi:
            return None if frame is page.main_frame else frame
    return None


async def _frame_label(frame) -> str:
    try:
        el = await frame.frame_element()
        title = (await el.get_attribute("title")) or (await el.get_attribute("name")) or ""
    except PlaywrightError:
        title = ""
    host = urlparse(frame.url).hostname or frame.url[:40] or "inline"
    return f'IFRAME "{title}" ({host})' if title else f"IFRAME ({host})"


async def get_numbered_snapshot(page: Page) -> str:
    """Tag every visible interactive element with data-agent-id=N and describe them.

    Covers the main page, open shadow roots and iframes (cross-origin too). The planner
    refers to elements by number ({"action":"click","id":7}); numbers are unique across
    frames and reassigned on every call.
    """
    last_error = None
    for attempt in range(1, DOM_RETRIES + 1):
        if page.is_closed():
            raise RuntimeError("Cannot capture DOM: browser page is already closed")
        try:
            try:
                await page.wait_for_load_state("domcontentloaded", timeout=8000)
            except PlaywrightError:
                pass
            await page.wait_for_timeout(250)

            main = await page.main_frame.evaluate(
                _NUMBERED_JS, {"maxEls": MAX_ELEMENTS, "startId": 0, "textLimit": MAX_PAGE_TEXT})
            sections = [(None, main)]
            ranges = [(1, main["items"][-1]["id"], page.main_frame)] if main["items"] else []
            next_id, canvas = (main["items"][-1]["id"] if main["items"] else 0), main["canvas"]

            for frame in page.frames:
                if frame is page.main_frame or frame.is_detached():
                    continue
                if len(sections) > MAX_FRAMES or next_id >= MAX_ELEMENTS:
                    break
                try:
                    box = await (await frame.frame_element()).bounding_box()
                    if not box or box["width"] < 30 or box["height"] < 30:
                        continue
                    raw = await frame.evaluate(_NUMBERED_JS, {
                        "maxEls": MAX_ELEMENTS - next_id, "startId": next_id, "textLimit": MAX_FRAME_TEXT})
                except PlaywrightError:
                    continue  # frame navigated or detached mid-capture
                canvas = canvas or raw["canvas"]
                if not raw["items"] and not raw["text"]:
                    continue
                if raw["items"]:
                    ranges.append((next_id + 1, raw["items"][-1]["id"], frame))
                    next_id = raw["items"][-1]["id"]
                sections.append((await _frame_label(frame), raw))

            _SNAPSHOT_META[page] = {"ranges": ranges, "canvas": canvas, "count": next_id}

            out = [f"SCROLL: {main['scrollY']}/{main['scrollMax']}px",
                   f"INTERACTIVE_ELEMENTS ({next_id}):"]
            for label, raw in sections:
                if label:
                    out.append(f"--- {label} ---")
                out.extend(_format_item(it) for it in raw["items"])
            if next_id == 0:
                out.append("(none visible)")
            if canvas:
                out.append("NOTE: this page has a large <canvas>; its contents are not readable as text. "
                           "Use the screenshot with click_at / type_keys.")
            out.append("\nVISIBLE_PAGE_TEXT:\n" + main["text"])
            for label, raw in sections[1:]:
                if raw["text"]:
                    out.append(f"{label} TEXT: {raw['text']}")
            return "\n".join(out)
        except PlaywrightError as exc:
            last_error = exc
            logger.warning("Numbered snapshot attempt %s/%s failed: %s", attempt, DOM_RETRIES, exc)
            if attempt < DOM_RETRIES:
                await asyncio.sleep(RETRY_DELAY_SECONDS * attempt)
    raise RuntimeError(f"Could not capture page after {DOM_RETRIES} attempts: {last_error}") from last_error


async def get_page_text(page: Page, limit: int = 4000) -> str:
    try:
        text = await page.evaluate("() => document.body ? document.body.innerText : ''")
        return " ".join(text.split())[:limit]
    except PlaywrightError:
        return ""


# ==================================================
# Captcha / login detection (human hand-off)
# ==================================================

_BLOCKER_JS = """
() => {
  const visible = el => { const r = el.getBoundingClientRect();
    const s = getComputedStyle(el);
    return r.width > 20 && r.height > 20 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const text = (document.body ? document.body.innerText : '').slice(0, 4000).toLowerCase();
  const frames = Array.from(document.querySelectorAll('iframe')).filter(visible)
    .map(f => ((f.src || '') + ' ' + (f.title || '')).toLowerCase()).join(' ');
  if (/recaptcha|hcaptcha|turnstile|captcha/.test(frames))
    return { kind: 'captcha', reason: 'A captcha is blocking the page.' };
  if (/verify (that )?you are (a )?human|are you a robot|unusual traffic|press (&|and) hold|enter the characters you see/.test(text))
    return { kind: 'captcha', reason: 'The site is asking to verify you are human.' };
  const pw = Array.from(document.querySelectorAll('input[type=password]')).find(visible);
  if (pw) return { kind: 'login', reason: 'This page needs you to log in.' };
  return null;
}
"""


async def detect_blocker(page: Page) -> dict | None:
    """Return {'kind': 'captcha'|'login', 'reason': str} when a human is needed."""
    try:
        return await page.evaluate(_BLOCKER_JS)
    except PlaywrightError:
        return None
