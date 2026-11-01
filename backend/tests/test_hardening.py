"""Hardened payment gate and the request-level URL guard."""
import pytest

import security
from agent import AgentRunner, assess_risk, is_risky_label
from executor import execute_action
from tests.conftest import always_ok, element_id, scripted


# ---------- payment gate ----------

@pytest.mark.parametrize("label", [
    "अभी खरीदें", "Comprar ahora", "Jetzt kaufen", "Payer maintenant", "立即购买", "Place your order",
    "Buy now", "Pay now", "Proceed to Pay", "Confirm booking", "Finalizar compra", "Valider la commande", "भुगतान करें",
])
def test_purchase_buttons_in_many_languages_are_risky(label):
    assert is_risky_label(label)


@pytest.mark.parametrize("label", ["Mehr erfahren", "Add to wishlist", "Search", "Continue shopping", "Sign in", "Learn more", "Next"])
def test_harmless_buttons_are_not_flagged(label):
    assert not is_risky_label(label)


async def test_i18n_buttons_and_fields_are_gated_on_a_real_page(session, site):
    page = session.page
    await page.goto(site + "/i18n")
    for sel in ("#hi", "#es", "#de", "#fr", "#zh"):
        assert await assess_risk(page, {"action": "click", "selector": sel}), sel
    for sel in ("#ok", "#ok2"):
        assert await assess_risk(page, {"action": "click", "selector": sel}) is None, sel
    for sel in ("#pwd-es", "#pwd-de"):
        assert await assess_risk(page, {"action": "type", "selector": sel, "text": "x"}), sel


async def test_enter_in_a_card_form_needs_approval_but_search_does_not(session, site):
    page = session.page
    await page.goto(site + "/checkout-form")
    await page.focus("#email")                         # not even the card field: the *form* has card details
    assert "card" in (await assess_risk(page, {"action": "press", "key": "Enter"})).lower()
    assert await assess_risk(page, {"action": "press", "key": "Tab"}) is None
    assert await assess_risk(page, {"action": "press", "key": "Enter", "selector": "#num"})

    await page.goto(site + "/search-form")
    await page.focus("#q")
    assert await assess_risk(page, {"action": "press", "key": "Enter"}) is None

    await page.goto(site + "/buy-form")                # no card field, but the submit button is a purchase
    await page.focus("#addr")
    assert "purchase" in (await assess_risk(page, {"action": "press", "key": "Enter"})).lower()


async def test_generic_submit_button_on_a_card_form_needs_approval(session, site):
    page = session.page
    await page.goto(site + "/checkout-form")
    assert "card details" in await assess_risk(page, {"action": "click", "selector": "#cont"})
    await page.goto(site + "/login-form")              # password-only forms are NOT payment forms
    assert await assess_risk(page, {"action": "click", "selector": "#signin"}) is None
    assert await assess_risk(page, {"action": "type", "selector": "#pw", "text": "x"})   # typing the password still asks


async def test_agent_cannot_submit_a_payment_form_with_enter_without_approval(session, rec, store, site):
    await session.page.goto(site + "/checkout-form")
    asked = []

    async def deny(payload):
        asked.append(payload["reason"])
        return False

    planner_fn = scripted(
        lambda dom, h: [{"action": "click", "id": element_id(dom, "Email")}],
        [{"action": "press", "key": "Enter"}],
        [{"action": "finish", "result": "stopped"}])
    await AgentRunner(session, rec, store=store, planner_fn=planner_fn, verifier_fn=always_ok, confirm=deny).run("t")
    assert asked and "card" in asked[0].lower()
    assert await session.page.title() == "Checkout"          # the form was never submitted


async def test_approved_enter_does_submit(session, rec, store, site):
    await session.page.goto(site + "/checkout-form")

    async def approve(payload):
        return True

    planner_fn = scripted(lambda dom, h: [{"action": "click", "id": element_id(dom, "Email")}],
                          [{"action": "press", "key": "Enter"}], [{"action": "finish", "result": "ok"}])
    await AgentRunner(session, rec, store=store, planner_fn=planner_fn, verifier_fn=always_ok, confirm=approve).run("t")
    assert await session.page.title() == "SUBMITTED"


# ---------- request-level URL guard ----------

async def test_browser_itself_cannot_reach_private_addresses(session, site, monkeypatch):
    """Even a navigation that bypassed the agent-level check is stopped by the network guard."""
    monkeypatch.delenv("ALLOW_PRIVATE_URLS")
    security.clear_host_cache()
    with pytest.raises(Exception, match="BLOCKED_BY_CLIENT"):
        await session.page.goto(site + "/results")


async def test_redirects_to_blocked_addresses_are_stopped(session, site, monkeypatch):
    real = security.check_url

    def fake(url):                      # the redirect target is a different host: "localhost"
        return "internal address" if "localhost" in url else real(url)

    monkeypatch.setattr(security, "check_url", fake)
    security.clear_host_cache()
    with pytest.raises(Exception, match="BLOCKED_BY_CLIENT"):
        await session.page.goto(site + "/redirect-other")          # allowed origin that 302s to a blocked one
    # right after a blocked navigation the agent can navigate again (Chrome is still settling)
    assert await execute_action(session.page, {"action": "navigate", "url": site + "/results"}) is None
    assert await session.page.title() == "Results"
    security.clear_host_cache()


async def test_guard_results_are_cached_per_host(session, site, monkeypatch):
    calls = []
    real = security.check_url

    def counting(url):
        calls.append(url)
        return real(url)

    monkeypatch.setattr(security, "check_url", counting)
    security.clear_host_cache()
    await session.page.goto(site + "/results")
    await session.page.goto(site + "/")
    await session.page.goto(site + "/results")
    assert len([u for u in calls if site in u]) == 1                  # one lookup, not one per request
    security.clear_host_cache()


async def test_new_contexts_from_profile_switching_are_guarded_too(session, site, monkeypatch):
    await session.use_profile("guarded", site + "/results")
    monkeypatch.delenv("ALLOW_PRIVATE_URLS")
    security.clear_host_cache()
    with pytest.raises(Exception, match="BLOCKED_BY_CLIENT"):
        await session.page.goto(site + "/")
    security.clear_host_cache()


# ---------- the guard must not break normal browsing ----------

async def test_guard_keeps_cookies_set_by_response_headers(session, site):
    page = session.page
    await page.goto(site + "/set-cookie-header")
    assert "hdr=from-header" in await page.evaluate("document.cookie")
    await page.goto(site + "/echo-cookie")                                  # ...and the browser sends it back
    assert "hdr=from-header" in await page.locator("body").inner_text()
    assert any(c["name"] == "hdr" for c in await session.context.cookies())   # present in the context (saved logins rely on this)


async def test_guard_allows_redirects_between_permitted_pages(session, site):
    await session.page.goto(site + "/redirect-same")
    assert session.page.url.endswith("/results") and await session.page.title() == "Results"


async def test_guard_allows_post_form_submissions(session, site):
    page = session.page
    await page.goto(site + "/post-form")
    await page.click("#go")
    await page.wait_for_function("document.title.startsWith('POSTED')")
    assert await page.title() == "POSTED:q=hello"


async def test_header_cookie_login_is_saved_to_a_profile(session, site, profile_store):
    await session.use_profile("hdr", site + "/set-cookie-header")
    assert await session.save_profile()
    assert any(c["name"] == "hdr" for c in profile_store.load("hdr")["cookies"])


# ---------- cleanup must survive cancellation (no leaked Chromium / browser slots) ----------

async def test_cleanup_runs_to_completion_even_when_the_task_is_cancelled():
    import asyncio
    from executor import run_shielded
    done = []

    async def cleanup():
        await asyncio.sleep(0.2)
        done.append("closed")

    async def handler():
        try:
            await asyncio.sleep(30)
        finally:
            await run_shielded(cleanup())

    task = asyncio.create_task(handler())
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):                     # cancellation still propagates...
        await task
    assert done == ["closed"]                                        # ...but only after cleanup finished


async def test_cleanup_survives_cancellation_that_is_redelivered_at_every_await():
    """anyio-style cancellation re-cancels on each await; cleanup must still finish."""
    import asyncio
    from executor import run_shielded
    done = []

    async def cleanup():
        for _ in range(5):
            await asyncio.sleep(0.05)
        done.append("closed")

    async def handler():
        try:
            await asyncio.sleep(30)
        finally:
            await run_shielded(cleanup())

    task = asyncio.create_task(handler())
    await asyncio.sleep(0.05)
    for _ in range(30):
        task.cancel()
        await asyncio.sleep(0.02)
    with pytest.raises(asyncio.CancelledError):
        await task
    assert done == ["closed"]


async def test_failing_cleanup_does_not_raise():
    from executor import run_shielded

    async def broken():
        raise RuntimeError("boom")

    await run_shielded(broken())
