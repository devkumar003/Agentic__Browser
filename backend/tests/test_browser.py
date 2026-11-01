"""Real-Chromium tests against the local test site."""
import pytest

from agent import assess_risk, handle_input, normalize_address
from dom_utils import detect_blocker, get_numbered_snapshot
from executor import execute_action
from tests.conftest import element_id


async def test_numbered_snapshot_labels_visible_elements_only(session):
    page = session.page
    dom = await get_numbered_snapshot(page)
    assert "INTERACTIVE_ELEMENTS" in dom and "VISIBLE_PAGE_TEXT" in dom and "Shop" in dom
    assert "Hidden" not in dom                                   # display:none button is skipped
    search_id = element_id(dom, r'input:text .*placeholder="Search"|input:text "Search"')
    # the number really points at that element in the live page
    attr = await page.locator(f'[data-agent-id="{search_id}"]').get_attribute("id")
    assert attr == "q"
    assert "options=Relevance | Price low to high" in dom        # selects expose their options
    assert 'href=/results' in dom


async def test_numbers_are_reassigned_on_each_snapshot(session):
    page = session.page
    first = await get_numbered_snapshot(page)
    await page.goto(page.url.rstrip("/") + "/results")
    second = await get_numbered_snapshot(page)
    assert first != second and "Pay now" in second
    # every number in the listing exists as a tag on the live page
    n_listed = sum(1 for line in second.splitlines() if line.startswith("["))
    assert n_listed >= 3 and await page.locator("[data-agent-id]").count() == n_listed


async def test_executor_acts_on_numbered_ids(session):
    page = session.page
    dom = await get_numbered_snapshot(page)
    qid = element_id(dom, r"input:text")
    assert await execute_action(page, {"action": "type", "selector": f'[data-agent-id="{qid}"]', "text": "earbuds"}) is None
    btn = element_id(dom, r'button "Search"')
    assert await execute_action(page, {"action": "click", "selector": f'[data-agent-id="{btn}"]'}) is None
    assert await page.locator("#out").text_content() == "searched:earbuds"
    sid = element_id(dom, r"select")
    assert await execute_action(page, {"action": "select", "selector": f'[data-agent-id="{sid}"]', "value": "Price low to high"}) is None
    assert await page.locator("#sort").input_value() == "Price low to high"
    assert "requires value" in await execute_action(page, {"action": "select", "selector": "#sort"})
    assert "No element matched" in await execute_action(page, {"action": "click", "selector": '[data-agent-id="999"]'})


async def test_blocker_detection(session, site):
    page = session.page
    assert await detect_blocker(page) is None
    await page.goto(site + "/captcha")
    assert (await detect_blocker(page))["kind"] == "captcha"
    await page.goto(site + "/login")
    assert (await detect_blocker(page))["kind"] == "login"


async def test_risk_assessment(session, site):
    page = session.page
    await page.goto(site + "/results")
    assert await assess_risk(page, {"action": "click", "selector": "#add"}) is None
    assert "purchase" in await assess_risk(page, {"action": "click", "selector": "#pay"})
    await page.goto(site + "/pay")
    assert "card" in (await assess_risk(page, {"action": "type", "selector": "#cc", "text": "4111"})).lower()
    await page.goto(site + "/login")
    assert await assess_risk(page, {"action": "type", "selector": "input[type=password]", "text": "x"})


# ---------- manual control ----------

def test_address_bar_normalisation():
    assert normalize_address("flipkart.com") == "https://flipkart.com"
    assert normalize_address("http://a.b") == "http://a.b"
    assert normalize_address("cheap phones").startswith("https://www.google.com/search?q=cheap+phones")


async def test_manual_click_type_scroll_and_keys(session):
    page = session.page
    vp = page.viewport_size
    # click the search box (find its position, send as 0..1 fractions like the UI does)
    box = await page.locator("#q").bounding_box()
    cx, cy = (box["x"] + box["width"] / 2) / vp["width"], (box["y"] + box["height"] / 2) / vp["height"]
    assert await handle_input(session, {"type": "mouse_click", "x": cx, "y": cy}) is None
    for ch in "hey":
        await handle_input(session, {"type": "type_text", "text": ch})
    await handle_input(session, {"type": "key_press", "key": "Backspace"})
    assert await page.locator("#q").input_value() == "he"
    await handle_input(session, {"type": "mouse_wheel", "dy": 700})
    await page.wait_for_function("scrollY === 700")          # wheel scrolling applies asynchronously
    assert await handle_input(session, {"type": "mouse_click", "x": 5, "y": 5}) is None   # out of range is ignored


async def test_manual_navigation_back_forward_reload_and_guard(session, site, monkeypatch):
    page = session.page
    assert await handle_input(session, {"type": "navigate_url", "url": site + "/results"}) is None
    assert page.url.endswith("/results")
    await handle_input(session, {"type": "nav", "action": "back"})
    assert page.url == site + "/"
    await handle_input(session, {"type": "nav", "action": "forward"})
    assert page.url.endswith("/results")
    assert await handle_input(session, {"type": "nav", "action": "reload"}) is None
    monkeypatch.delenv("ALLOW_PRIVATE_URLS")
    assert "blocked" in await handle_input(session, {"type": "navigate_url", "url": "http://169.254.169.254/"})
    assert page.url.endswith("/results")


async def test_tabs_popups_switch_and_close(session, site):
    page = session.page
    await page.get_by_text("Open deals").click()          # target=_blank popup
    await page.wait_for_timeout(500)
    tabs = await session.tabs_info()
    assert len(tabs) == 2 and tabs[1]["active"] and "Deals" in tabs[1]["title"]
    assert session.page is not page                        # popup became the active tab
    assert await handle_input(session, {"type": "tab_switch", "index": 0}) is None
    assert session.page is page
    assert await handle_input(session, {"type": "tab_new", "url": site + "/results"}) is None
    assert len(await session.tabs_info()) == 3
    assert await handle_input(session, {"type": "tab_close"}) is None
    assert len(await session.tabs_info()) == 2
    await handle_input(session, {"type": "tab_close", "index": 1})
    assert "only open tab" in await handle_input(session, {"type": "tab_close"})
    assert "No tab" in await handle_input(session, {"type": "tab_switch", "index": 9})
