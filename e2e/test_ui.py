"""Drives the real built UI in Chromium against e2e/server.py. Run via: python e2e/run.py"""
import asyncio, os, re, tempfile
from playwright.async_api import async_playwright, expect

APP = os.environ.get("E2E_APP", "http://127.0.0.1:5199")
API = os.environ.get("E2E_API", "http://127.0.0.1:8765")
SITE = os.environ.get("E2E_SITE", "http://127.0.0.1:8799")
SHOTS = os.environ.get("E2E_SHOTS", tempfile.gettempdir())

async def main():
    async with async_playwright() as pw:
        b = await pw.chromium.launch(args=["--no-sandbox"])
        ctx = await b.new_context(viewport={"width": 1400, "height": 860}, accept_downloads=True)
        page = await ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        await page.goto(APP + "/")

        # 1. login gate, then the first-visit help guide
        await page.get_by_label("Access token").fill("wrong")
        await page.get_by_role("button", name="unlock").click()
        await expect(page.get_by_text("not correct")).to_be_visible()
        await page.get_by_label("Access token").fill("tok")
        await page.get_by_role("button", name="unlock").click()
        help_dialog = page.get_by_role("dialog", name=re.compile("How to use"))
        await expect(help_dialog).to_be_visible(timeout=20000)
        await page.screenshot(path=os.path.join(SHOTS, "ui_0_help.png"))
        await help_dialog.get_by_role("button", name="Got it").click()
        await expect(help_dialog).to_be_hidden()
        img = page.get_by_alt_text("Browser view")
        await expect(img).to_be_visible(timeout=30000)
        print("login gate + help guide OK")

        # 2. live stream: the screen is fed by binary frames (blob: URLs), not PNG data URLs
        await expect(img).to_have_attribute("src", re.compile("^blob:"), timeout=15000)
        first = await img.get_attribute("src")
        addr = page.get_by_label("Address bar")
        await addr.fill(SITE + "/results"); await addr.press("Enter")
        await expect(addr).to_have_value(re.compile("/results$"), timeout=10000)
        await expect(page.get_by_alt_text("Browser view")).not_to_have_attribute("src", first, timeout=10000)
        print("live stream OK")

        # 3. keyboard shortcuts + example task chips
        await page.evaluate("document.activeElement && document.activeElement.blur()")   # shortcuts ignore typing fields
        await page.keyboard.press("?")
        await expect(help_dialog).to_be_visible(); await page.keyboard.press("Escape"); await expect(help_dialog).to_be_hidden()
        await page.keyboard.press("/")
        await expect(page.get_by_label("Describe the task")).to_be_focused()
        await page.get_by_role("button", name=re.compile("Look something up")).click()
        await expect(page.get_by_label("Describe the task")).to_have_value(re.compile("Eiffel Tower"))
        await page.get_by_label("Describe the task").fill("")
        await expect(page.get_by_role("button", name=re.compile("run task"))).to_be_disabled()
        await expect(page.get_by_text("write a task to begin")).to_be_visible()
        print("shortcuts + examples + button hints OK")

        # 4. saved login: create profile, sign in by hand, save, see it in Library -> Logins
        await page.get_by_label("Saved login").select_option("__new")
        await page.get_by_label("New login name").fill("Demo Shop")
        await page.get_by_role("button", name="use", exact=True).click()
        await expect(page.get_by_text(re.compile("New login .demo-shop."))).to_be_visible(timeout=10000)
        await expect(page.get_by_title("Saved login in use")).to_contain_text("demo-shop")
        await addr.fill(SITE + "/setcookie"); await addr.press("Enter")
        await expect(addr).to_have_value(re.compile("/setcookie$"), timeout=10000)
        await page.wait_for_timeout(500)
        await page.get_by_label("Save login").click()
        await expect(page.get_by_text(re.compile("Login saved to"))).to_be_visible(timeout=10000)
        await page.get_by_role("button", name=re.compile("library")).click()
        await page.locator("aside").get_by_role("button", name="Logins").click()
        await expect(page.locator("aside").get_by_text("demo-shop")).to_be_visible()
        await expect(page.locator("aside").get_by_text("127.0.0.1")).to_be_visible()
        await page.screenshot(path=os.path.join(SHOTS, "ui_1_logins.png"))
        await page.keyboard.press("Escape")
        print("saved login OK")

        # 5. run a task: plain-language timeline, confirm modal, result, usage
        await page.get_by_label("Describe the task").fill("find the cheapest phone and buy it")
        await page.get_by_label("Describe the task").press("Control+Enter")
        modal = page.get_by_role("dialog", name="Approve action")
        await expect(modal).to_be_visible(timeout=30000)
        await expect(page.get_by_text(re.compile("Opened 127.0.0.1"))).to_be_visible()
        await page.screenshot(path=os.path.join(SHOTS, "ui_2_confirm.png"))
        await modal.get_by_role("button", name=re.compile("approve")).click()
        await expect(page.get_by_text("Phone B is the cheapest")).to_be_visible(timeout=30000)
        await expect(page.get_by_text(re.compile("Clicked .Pay now."))).to_be_visible()
        await expect(page.get_by_role("cell", name="Phone A")).to_be_visible()
        await expect(page.get_by_text(re.compile(r"7,560 tok"))).to_be_visible()
        async with page.expect_download() as dl:
            await page.get_by_role("link", name=re.compile("CSV")).click()
        csv = open(await (await dl.value).path(), encoding="utf-8-sig").read()
        assert "name,price,url" in csv and "Phone B,19499" in csv, csv
        await page.screenshot(path=os.path.join(SHOTS, "ui_3_result.png"))
        print("task + confirm + friendly timeline + result + CSV OK")

        # 6. follow-up bar runs a second task from the same session; deny path
        follow = page.get_by_label("Follow-up task")
        await expect(follow).to_be_enabled()
        await follow.fill("now do it again"); await follow.press("Enter")
        modal = page.get_by_role("dialog", name="Approve action")
        await expect(modal).to_be_visible(timeout=30000)
        await modal.get_by_role("button", name=re.compile("deny")).click()
        await expect(page.get_by_text(re.compile("task complete|Result"))).to_be_visible(timeout=30000)
        await expect(page.get_by_text(re.compile("You said no"))).to_be_visible()
        print("follow-up + deny OK")

        # 7. library: history replay, workflow with login, memory
        await page.get_by_role("button", name=re.compile("library")).click()
        await page.locator("aside").get_by_role("button", name="History").click()
        await page.locator("aside").get_by_text("find the cheapest phone").first.click()
        await page.locator("aside").get_by_role("button", name=re.compile("replay")).click()
        await page.wait_for_timeout(1200)
        await page.locator("aside").get_by_role("button", name=re.compile("save as workflow")).click()
        await page.get_by_placeholder(re.compile("workflow name")).fill("Phone watch")
        await page.get_by_label("Schedule").select_option("60")
        await page.get_by_label("Alert below").fill("20000")
        await page.get_by_label("Run signed in as").select_option("demo-shop")
        await page.locator("aside").get_by_role("button", name="save workflow").click()
        await page.locator("aside").get_by_role("button", name=re.compile("back")).click()
        await page.locator("aside").get_by_role("button", name="Workflows").click()
        await expect(page.locator("aside").get_by_text("Phone watch")).to_be_visible()
        await expect(page.locator("aside").get_by_text("🔐 demo-shop")).to_be_visible()
        await page.locator("aside").get_by_role("button", name="Memory").click()
        await page.get_by_label("New memory note").fill("I live in Indore")
        await page.get_by_role("button", name="add", exact=True).click()
        await expect(page.get_by_text("I live in Indore")).to_be_visible()
        print("library OK")
        await page.keyboard.press("Escape")

        # 8. phone-sized layout: nothing overflows sideways, controls reachable
        await page.set_viewport_size({"width": 390, "height": 800})
        await page.wait_for_timeout(500)
        overflow = await page.evaluate("document.documentElement.scrollWidth > window.innerWidth + 2")
        assert not overflow, "page scrolls sideways on a phone"
        await expect(page.get_by_label("Describe the task")).to_be_visible()
        await expect(page.get_by_alt_text("Browser view")).to_be_visible()
        await page.screenshot(path=os.path.join(SHOTS, "ui_4_mobile.png"))
        print("mobile layout OK")

        assert not errors, errors
        await b.close()
        print("ALL UI CHECKS PASSED")

asyncio.run(main())
