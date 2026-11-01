
import asyncio
import logging
import base64
import re

from contextlib import asynccontextmanager

from security import install_network_guard
from playwright.async_api import (
    async_playwright,
    Browser,
    Page,
    TimeoutError as PlaywrightTimeoutError,
)

logger = logging.getLogger(__name__)


# =============================================
# BROWSER LAUNCH
# =============================================

@asynccontextmanager
async def launch_browser(storage_state=None):
    """Launch Chromium and yield (browser, page).

    `storage_state` (a Playwright storage-state dict) restores cookies and
    localStorage so a saved login profile starts out already signed in.
    """

    async with async_playwright() as pw:

        browser = await pw.chromium.launch(
            headless=True,
            args=[
                "--no-sandbox",
                "--disable-dev-shm-usage",
                
                "--disable-http2",
                "--disable-quic",
    
            ],
        )

        context = None

        try:
            context = await browser.new_context(
                viewport={"width": 1280, "height": 720},
                **({"storage_state": storage_state} if storage_state else {}),
            )

            await install_network_guard(context)
            page = await context.new_page()

            page.set_default_timeout(15000)
            page.set_default_navigation_timeout(30000)

            logger.info("Browser Launched")

            yield browser, page

        except Exception as exc:
            # A client closing its tab surfaces here as WebSocketDisconnect: expected, not an error.
            if type(exc).__name__ == "WebSocketDisconnect":
                logger.info("Browser session ended (client disconnected)")
            else:
                logger.exception("Browser session error")
            raise

        finally:

            # Bounded so a stuck page can never keep a browser slot (and its memory) forever,
            # and shielded so a cancelled handler still closes Chromium.
            async def close_everything():
                if context:
                    try:
                        await asyncio.wait_for(context.close(), 10)
                    except Exception as exc:
                        logger.warning("context.close() did not finish cleanly: %s", exc)
                if browser.is_connected():
                    try:
                        await asyncio.wait_for(browser.close(), 10)
                    except Exception as exc:
                        logger.warning("browser.close() did not finish cleanly: %s", exc)

            await run_shielded(close_everything())

            logger.info("Browser Closed")


# =============================================
# SCREENSHOT
# =============================================

async def take_screenshot(page: Page) -> str | None:

    for attempt in range(1, 4):

        try:
            if page.is_closed():
                return None

            screenshot_bytes = await page.screenshot(
                type="png",
                full_page=False,
                animations="disabled",
                caret="hide",
                timeout=20000,
            )

            logger.info(
                "[SCREENSHOT] Captured successfully "
                "(attempt %s)",
                attempt,
            )

            return base64.b64encode(
                screenshot_bytes
            ).decode("utf-8")

        except Exception as e:

            logger.warning(
                "[SCREENSHOT] Attempt %s failed: %s",
                attempt,
                e,
            )

            if page.is_closed():
                return None

            await asyncio.sleep(1)

    return None


# =============================================
# OVERLAY INSPECTION
# =============================================

async def inspect_pointer_blocker(locator):

    try:

        return await locator.evaluate("""
            el => {

                const rect = el.getBoundingClientRect();

                const x = rect.left + rect.width / 2;
                const y = rect.top + rect.height / 2;

                const top = document.elementFromPoint(x, y);

                if (!top) {
                    return {
                        blocked: true,
                        reason: "No element at click position"
                    };
                }

                const dropdown = top.closest(
                    '[role="listbox"], ul[role="listbox"], ' +
                    '[id^="downshift-"], [role="option"]'
                );

                return {
                    blocked: !(
                        top === el ||
                        el.contains(top)
                    ),

                    blocker: top.tagName,

                    blockerText: (
                        top.innerText || ""
                    ).slice(0, 120),

                    blockerClass: (
                        typeof top.className === "string"
                            ? top.className
                            : ""
                    ).slice(0, 120),

                    isDropdown: !!dropdown
                };
            }
        """)

    except Exception as e:

        return {
            "blocked": False,
            "inspection_error": str(e),
        }


# =============================================
# DISMISS AUTOCOMPLETE
# =============================================

async def dismiss_autocomplete(page):

    """
    Dismiss an open autocomplete dropdown.

    Do not use this before clicking an item
    inside the dropdown.
    """

    try:

        dropdown = page.locator(
            '[role="listbox"], '
            'ul[role="listbox"]'
        )

        count = await dropdown.count()

        visible = False

        for i in range(count):

            if await dropdown.nth(i).is_visible():
                visible = True
                break

        if visible:

            await page.keyboard.press("Escape")

            await page.wait_for_timeout(400)

            logger.info(
                "[OVERLAY] Autocomplete dismissed"
            )

    except Exception as e:

        logger.warning(
            "[OVERLAY] Could not dismiss dropdown: %s",
            e,
        )


# =============================================
# SMART CLICK
# =============================================


async def safe_click(
    page: Page,
    selector: str,
    timeout: int = 15000,
):
    """
    Click only when the selector identifies exactly one
    visible element. Never silently click the first match.
    """

    locator = page.locator(selector)

    count = await locator.count()

    if count == 0:
        raise RuntimeError(
            f"No element matched selector: {selector}. "
            "Inspect the latest DOM snapshot."
        )

    if count > 1:
        candidates = []

        for i in range(min(count, 5)):
            item = locator.nth(i)

            try:
                if await item.is_visible():
                    details = await item.evaluate("""
                        el => ({
                            tag: el.tagName,
                            text: (el.innerText || el.textContent || "")
                                .trim().slice(0, 100),
                            id: el.id,
                            ariaLabel: el.getAttribute("aria-label"),
                            className: typeof el.className === "string"
                                ? el.className.slice(0, 100)
                                : ""
                        })
                    """)
                    candidates.append(details)
            except Exception:
                continue

        raise RuntimeError(
            f"Selector matched {count} elements: {selector}. "
            f"Visible candidates: {candidates}. "
            "Use a more specific selector."
        )

    target = locator

    await target.wait_for(
        state="visible",
        timeout=timeout
    )

    if not await target.is_enabled():
        raise RuntimeError(
            f"Element is disabled: {selector}"
        )

    await target.scroll_into_view_if_needed()

    try:
        await target.click(
            timeout=timeout,
            trial=True
        )

        await target.click(
            timeout=timeout
        )

        logger.info(
            "[CLICK] Successfully clicked: %s",
            selector
        )

    except PlaywrightTimeoutError as exc:
        blocker = await inspect_pointer_blocker(target)

        raise RuntimeError(
            f"Click timed out for selector '{selector}'. "
            f"Pointer inspection: {blocker}"
        ) from exc



# =============================================
# GENERIC TEXT EXTRACTION
# =============================================

async def extract_text(
    page: Page,
    selector: str,
    limit: int = 150,
):

    locator = page.locator(selector)

    count = await locator.count()

    if count == 0:
        return []

    count = min(count, limit)

    extracted = []

    for i in range(count):

        try:

            item = locator.nth(i)

            if not await item.is_visible():
                continue

            text = await item.inner_text(
                timeout=3000
            )

            text = " ".join(text.split())

            if text:
                extracted.append(text)

        except Exception:
            continue

    return extracted


# =============================================
# BUS CARD EXTRACTION
# =============================================

async def extract_bus_cards(
    page: Page,
    selector: str = 'div[class*="BusCard"]',
):

    """
    Extract complete bus card information.

    Returns raw card text and fare candidates.
    Does not assume that the first extracted
    fare is the actual payable fare.
    """

    cards = page.locator(selector)

    count = await cards.count()

    results = []

    logger.info(
        "[BUS] Found %s candidate cards",
        count,
    )

    for i in range(min(count, 100)):

        try:

            card = cards.nth(i)

            if not await card.is_visible():
                continue

            text = await card.inner_text(
                timeout=3000
            )

            text = " ".join(text.split())

            if not text:
                continue

            fares = re.findall(
                r"₹\s?([\d,]+(?:\.\d{1,2})?)",
                text,
            )

            results.append({
                "index": i,
                "text": text[:3000],
                "fare_candidates": fares,
            })

        except Exception as e:

            logger.warning(
                "[BUS] Card %s extraction failed: %s",
                i,
                e,
            )

    logger.info(
        "[BUS] Successfully extracted %s cards",
        len(results),
    )

    for result in results[:10]:

        logger.info(
            "[BUS] Card %s | Fares: %s | %s",
            result["index"],
            result["fare_candidates"],
            result["text"][:250],
        )

    return results


# =============================================
# ACTION EXECUTOR
# =============================================

async def run_shielded(coro) -> None:
    """Run cleanup to completion even if the calling task is cancelled.

    Servers cancel handlers on shutdown/disconnect, and some cancellation schemes re-deliver
    the cancel at every await. Cleanup (closing Chromium!) runs in its own task and we keep
    waiting for it; the cancellation is re-raised once it is done.
    """
    task = asyncio.ensure_future(coro)
    cancelled = False
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            cancelled = True
        except Exception:
            break
    if task.done() and not task.cancelled():
        task.exception()          # mark as retrieved; failures were already logged by the steps
    if cancelled:
        raise asyncio.CancelledError


async def goto_with_retry(page, url: str, **kwargs):
    """page.goto, retried once if a previous (blocked/failed) navigation is still settling.

    After a navigation fails, Chrome commits an internal error page; a goto issued in that
    window is reported as "interrupted by another navigation". Waiting briefly fixes it.
    """
    try:
        return await page.goto(url, **kwargs)
    except Exception as exc:
        if "interrupted by another navigation" not in str(exc):
            raise
        await page.wait_for_timeout(400)
        return await page.goto(url, **kwargs)


async def execute_action(
    page: Page,
    action: dict,
    frame=None,
) -> str | None:

    """
    Execute one browser action.

    Supported:
        navigate
        click
        type
        press
        scroll
        wait
        screenshot
        extract
        extract_bus_cards
        select
        click_at   (x, y as 0..1 fractions of the viewport; for canvas pages)
        type_keys  (type raw text at the current focus)

    `frame` is the iframe the selector lives in (page-level actions such as
    keyboard, mouse and navigation still use `page`).

    Returns None on success.
    Returns an error string on failure.
    """

    kind = action.get("action")
    root = frame or page  # where selectors are resolved

    try:

        if page.is_closed():
            return "Browser page is already closed."

        # =====================================
        # NAVIGATE
        # =====================================

        if kind == "navigate":

            url = action.get("url")

            if not url:
                return "Navigate action requires URL."

            await goto_with_retry(
                page,
                url,
                wait_until="domcontentloaded",
                timeout=30000,
            )

            logger.info(
                "[NAVIGATE] Opened: %s",
                url,
            )

        # =====================================
        # CLICK
        # =====================================

        elif kind == "click":

            selector = action.get("selector")

            if not selector:
                return "Click action requires selector."

            # Escape dropdown only when clicking
            # an element outside the dropdown.
            await safe_click(
                root,
                selector,
                timeout=15000,
            )

            logger.info(
                "[CLICK] Clicked: %s",
                selector,
            )

        # =====================================
        # TYPE
        # =====================================

        elif kind == "type":

            selector = action.get("selector")
            value = str(action.get("text", ""))

            if not selector:
                return "Type action requires selector."

            locator = root.locator(selector).first

            await locator.wait_for(
                state="visible",
                timeout=15000,
            )

            await locator.scroll_into_view_if_needed()

            if action.get("clear_first", True):

                await locator.fill(
                    value,
                    timeout=10000,
                )

            else:

                await locator.press_sequentially(
                    value,
                    timeout=10000,
                )

            logger.info(
                "[TYPE] Entered text: %s",
                value,
            )

        # =====================================
        # PRESS
        # =====================================

        elif kind == "press":

            key = action.get("key")

            if not key:
                return "Press action requires key."

            selector = action.get("selector")

            if selector:

                locator = root.locator(selector).first

                await locator.wait_for(
                    state="visible",
                    timeout=10000,
                )

                await locator.press(
                    key,
                    timeout=10000,
                )

            else:

                await page.keyboard.press(key)

            logger.info(
                "[PRESS] Pressed: %s",
                key,
            )

        # =====================================
        # SCROLL
        # =====================================

        elif kind == "scroll":

            direction = action.get(
                "direction",
                "down",
            )

            px = int(action.get("px", 500))

            px = max(1, min(px, 2000))

            delta = (
                px if direction == "down"
                else -px
            )

            await page.mouse.wheel(
                0,
                delta,
            )

            await page.wait_for_timeout(500)

            logger.info(
                "[SCROLL] %s %s px",
                direction,
                px,
            )

        # =====================================
        # WAIT
        # =====================================

        elif kind == "wait":

            ms = int(action.get("ms", 1000))

            ms = max(
                0,
                min(ms, 15000),
            )

            await page.wait_for_timeout(ms)

            logger.info(
                "[WAIT] Waited %s ms",
                ms,
            )

        # =====================================
        # SCREENSHOT
        # =====================================

        elif kind == "screenshot":

            logger.info(
                "[SCREENSHOT] Label: %s",
                action.get(
                    "label",
                    "Browser screenshot",
                ),
            )

        # =====================================
        # EXTRACT
        # =====================================

        elif kind == "extract":

            selector = action.get("selector")

            if not selector:
                return "Extract action requires selector."

            description = action.get(
                "description",
                "Extracting page data",
            )

            logger.info(
                "[EXTRACT] %s",
                description,
            )

            extracted = await extract_text(
                root,
                selector,
                limit=int(action.get("limit", 150)),
            )

            action["extracted"] = extracted

            logger.info(
                "[EXTRACT] Found %s elements",
                len(extracted),
            )

            for i, item in enumerate(
                extracted[:20],
                start=1,
            ):

                logger.info(
                    "[EXTRACT] %s. %s",
                    i,
                    item[:250],
                )

            if not extracted:

                return (
                    f"No visible elements found: {selector}"
                )

        # =====================================
        # EXTRACT BUS CARDS
        # =====================================

        elif kind == "extract_bus_cards":

            selector = action.get(
                "selector",
                'div[class*="BusCard"]',
            )

            results = await extract_bus_cards(
                root,
                selector,
            )

            action["extracted"] = results

            if not results:

                return (
                    "No bus cards found. "
                    "Inspect the current DOM and "
                    "provide a better card selector."
                )

        # =====================================
        # SELECT (native <select> dropdown)
        # =====================================

        elif kind == "select":

            selector = action.get("selector")
            option = action.get("value", action.get("label"))

            if not selector:
                return "Select action requires selector."
            if option is None:
                return "Select action requires value."

            locator = root.locator(selector).first

            await locator.wait_for(state="visible", timeout=10000)

            try:
                await locator.select_option(label=str(option), timeout=5000)
            except Exception:
                await locator.select_option(value=str(option), timeout=5000)

            logger.info("[SELECT] %s -> %s", selector, option)

        # =====================================
        # CLICK AT A POSITION (canvas / image-only pages)
        # =====================================

        elif kind == "click_at":

            try:
                x, y = float(action.get("x")), float(action.get("y"))
            except (TypeError, ValueError):
                return "click_at requires numeric x and y (0..1)."
            if not (0 <= x <= 1 and 0 <= y <= 1):
                return "click_at x and y must be between 0 and 1."

            vp = page.viewport_size or {"width": 1280, "height": 720}
            await page.mouse.click(x * vp["width"], y * vp["height"])

            logger.info("[CLICK_AT] %.3f, %.3f", x, y)

        # =====================================
        # TYPE RAW KEYS AT THE CURRENT FOCUS
        # =====================================

        elif kind == "type_keys":

            text = str(action.get("text", ""))
            if not text:
                return "type_keys requires text."

            await page.keyboard.type(text[:500])

            logger.info("[TYPE_KEYS] %d chars", len(text))

        # =====================================
        # UNKNOWN ACTION
        # =====================================

        else:

            return f"Unknown action type: {kind}"

        return None

    except Exception as e:

        error_msg = (
            f"Action {kind} failed: {str(e)}"
        )

        logger.error(
            error_msg,
            exc_info=True,
        )

        return error_msg
