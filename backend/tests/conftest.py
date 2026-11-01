import asyncio
import re
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
import pytest_asyncio

from agent import BrowserSession
from executor import launch_browser
from profiles import ProfileStore, set_profiles
from store import Store, set_store

PAGES = {
    "/": """<html><head><title>Shop Home</title></head><body>
      <h1>Shop</h1>
      <input id="q" name="q" placeholder="Search" aria-label="Search">
      <button id="go" onclick="document.getElementById('out').textContent='searched:'+document.getElementById('q').value">Search</button>
      <select id="sort"><option>Relevance</option><option>Price low to high</option></select>
      <a href="/results">Mobiles</a>
      <a href="/popup-target" target="_blank">Open deals</a>
      <button style="display:none" id="ghost">Hidden</button>
      <p id="out"></p><div style="height:3000px">tall</div></body></html>""",
    "/results": """<html><head><title>Results</title></head><body>
      <h1>Results</h1>
      <div>Phone A price Rs. 24,999</div><div>Phone B price Rs. 19,499</div>
      <button id="add" onclick="this.textContent='added'">Add to cart</button>
      <button id="pay" onclick="this.textContent='PAID'">Pay now</button>
      <a href="/">Home</a></body></html>""",
    "/popup-target": "<html><head><title>Deals</title></head><body><h1>Deals page</h1></body></html>",
    "/captcha": "<html><head><title>Check</title></head><body><p>Please verify you are human to continue.</p></body></html>",
    "/login": "<html><head><title>Login</title></head><body><input type='password' name='pw'><button>Sign in</button></body></html>",
    "/whoami": "<html><head><title>Who</title></head><body><script>document.body.append('cookie:' + document.cookie + ' ls:' + (localStorage.getItem('tok')||''))</script></body></html>",
    "/checkout-form": """<html><head><title>Checkout</title></head><body><form onsubmit="event.preventDefault();document.title='SUBMITTED'">
      <input id="email" name="email" placeholder="Email"><input id="num" name="card_number" placeholder="Card number">
      <button id="cont" type="submit">Continue</button></form></body></html>""",
    "/login-form": """<html><head><title>Sign in</title></head><body><form onsubmit="event.preventDefault();document.title='SIGNED-IN'">
      <input id="user" name="user" placeholder="Username"><input id="pw" type="password" name="pw">
      <button id="signin" type="submit">Sign in</button></form></body></html>""",
    "/search-form": """<html><head><title>Search</title></head><body><form onsubmit="event.preventDefault();document.title='SEARCHED'">
      <input id="q" name="q" placeholder="Search"><button type="submit">Search</button></form></body></html>""",
    "/buy-form": """<html><head><title>Buy</title></head><body><form onsubmit="event.preventDefault();document.title='BOUGHT'">
      <input id="addr" name="address" placeholder="Address"><button type="submit">Place your order</button></form></body></html>""",
    "/i18n": """<html><head><title>i18n</title></head><body>
      <button id="hi">अभी खरीदें</button><button id="es">Comprar ahora</button><button id="de">Jetzt kaufen</button>
      <button id="fr">Payer maintenant</button><button id="zh">立即购买</button><button id="ok">Mehr erfahren</button>
      <button id="ok2">Add to wishlist</button><input id="pwd-es" placeholder="Contraseña"><input id="pwd-de" name="passwort"></body></html>""",
    "/post-form": """<html><head><title>Form</title></head><body><form method="post" action="/post-target">
      <input name="q" value="hello"><button id="go" type="submit">Send</button></form></body></html>""",
    "/setcookie": "<html><head><title>Signed in</title></head><body><h1>Welcome back</h1><script>document.cookie='sid=demo-session; path=/'; localStorage.setItem('tok','demo')</script></body></html>",
    "/shadow": """<html><head><title>Shadow</title></head><body><my-box></my-box><script>
      class B extends HTMLElement { constructor(){ super(); const r=this.attachShadow({mode:'open'});
        r.innerHTML='<input id="sin" placeholder="Shadow input"><button id="sgo" onclick="document.title=\\'SHADOW:\\'+this.getRootNode().getElementById(\\'sin\\').value">Shadow go</button>'; } }
      customElements.define('my-box', B);</script></body></html>""",
    "/iframes": """<html><head><title>Frames</title></head><body>
      <button id="mainbtn">Main button</button>
      <iframe title="Same origin card" width="500" height="150" srcdoc="<input id='cc' name='card_number' placeholder='Card number'><button id='ipay' onclick=&quot;document.body.append('INNER-PAID')&quot;>Pay now</button><button id='inote' onclick=&quot;document.body.append('INNER-NOTE')&quot;>Add note</button>"></iframe>
      <iframe title="Payment widget" width="500" height="150" src="__OTHER__/frame-content"></iframe>
      </body></html>""",
    "/frame-content": """<html><head><title>Widget</title></head><body>
      <input id="wname" placeholder="Name on card">
      <button id="wpay" onclick="document.body.append('WIDGET-PAID')">Pay now</button>
      <button id="wsave" onclick="document.body.append('WIDGET-SAVED')">Save details</button></body></html>""",
    "/canvas": """<html><head><title>Canvas</title></head><body style="margin:0"><canvas id="c" width="1280" height="720" style="display:block"></canvas>
      <script>const c=document.getElementById('c'),x=c.getContext('2d');x.fillStyle='#0a0';x.fillRect(512,288,256,144);
      c.addEventListener('click',e=>{const r=c.getBoundingClientRect();const px=e.clientX-r.left,py=e.clientY-r.top;
        document.title=(px>=512&&px<=768&&py>=288&&py<=432)?'HIT':'MISS';});
      document.addEventListener('keydown',e=>{document.title='KEY:'+e.key;});</script></body></html>""",
    "/pay": """<html><head><title>Payment</title></head><body>
      <input id="cc" name="card_number" placeholder="Card number">
      <button id="pay" onclick="this.textContent='PAID'">Pay now</button></body></html>""",
}


class Handler(BaseHTTPRequestHandler):
    other_base = ""   # origin of the second test server (for cross-origin iframes)

    def do_GET(self):
        if self.path.startswith("/set-cookie-header"):         # cookie set by a response header, not by JS
            data = b"<html><head><title>Cookie set</title></head><body>ok</body></html>"
            self.send_response(200)
            self.send_header("Set-Cookie", "hdr=from-header; Path=/")
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if self.path.startswith("/echo-cookie"):                # shows the Cookie header the browser sent
            data = f"<html><head><title>Echo</title></head><body>COOKIE[{self.headers.get('Cookie', '')}]</body></html>".encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if self.path.startswith("/redirect-same"):              # redirect between allowed pages
            self.send_response(302)
            self.send_header("Location", "/results")
            self.end_headers()
            return
        if self.path.startswith("/redirect-other"):          # 302 to a different origin
            self.send_response(302)
            self.send_header("Location", Handler.other_base.replace("127.0.0.1", "localhost") + "/frame-content")
            self.end_headers()
            return
        body = PAGES.get(self.path.split("?")[0])
        if body is not None:
            body = body.replace("__OTHER__", Handler.other_base)
        if body is None:
            self.send_response(404); self.end_headers(); return
        data = body.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length).decode()
        data = f"<html><head><title>POSTED:{body}</title></head><body>posted</body></html>".encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


@pytest.fixture(scope="session")
def site():
    server = HTTPServer(("127.0.0.1", 0), Handler)
    other = HTTPServer(("127.0.0.1", 0), Handler)          # a different port == a different origin
    Handler.other_base = f"http://127.0.0.1:{other.server_address[1]}"
    for srv in (server, other):
        threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    other.shutdown()


@pytest.fixture(autouse=True)
def allow_private(monkeypatch):
    """Tests talk to 127.0.0.1; the URL guard has its own dedicated tests."""
    monkeypatch.setenv("ALLOW_PRIVATE_URLS", "1")
    monkeypatch.delenv("ACCESS_TOKEN", raising=False)


@pytest.fixture(autouse=True)
def profile_store(tmp_path):
    """Every test gets its own empty login-profile directory."""
    p = ProfileStore(tmp_path / "pdata", key="")
    set_profiles(p)
    yield p
    set_profiles(None)


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "data")
    set_store(s)
    yield s
    set_store(None)
    s.close()


@pytest_asyncio.fixture
async def session(site, profile_store):
    async with launch_browser() as (browser, page):
        s = BrowserSession(browser, page, profiles=profile_store)
        await page.goto(site + "/")
        yield s


class Recorder:
    """Collects messages the runner would send to the UI."""

    def __init__(self):
        self.messages = []

    async def __call__(self, msg):
        self.messages.append(msg)

    def of(self, kind):
        return [m for m in self.messages if m.get("type") == kind]

    async def wait_for(self, kind, timeout=20):
        for _ in range(int(timeout / 0.05)):
            found = self.of(kind)
            if found:
                return found[-1]
            await asyncio.sleep(0.05)
        raise AssertionError(f"timed out waiting for '{kind}'; got {[m['type'] for m in self.messages]}")


@pytest.fixture
def rec():
    return Recorder()


def element_id(dom: str, pattern: str) -> int:
    """Find the number of the first element line matching `pattern` in a PAGE_STATE."""
    for line in dom.splitlines():
        m = re.match(r"\[(\d+)\] ", line)
        if m and re.search(pattern, line):
            return int(m.group(1))
    raise AssertionError(f"no element matching {pattern!r} in:\n{dom[:1500]}")


def scripted(*turns):
    """Build a fake planner. Each turn is a list of actions, or a callable(dom, history) -> list."""
    state = {"i": 0, "calls": []}

    async def planner_fn(instruction, url, title, dom, history, **kwargs):
        state["calls"].append({"url": url, "dom": dom, "history": list(history), **kwargs})
        turn = turns[min(state["i"], len(turns) - 1)]
        state["i"] += 1
        return turn(dom, history) if callable(turn) else turn

    planner_fn.state = state
    return planner_fn


async def always_ok(*args, **kwargs):
    return True, ""
