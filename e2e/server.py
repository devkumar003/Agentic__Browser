"""Backend used by the UI end-to-end test: real app + a local test website + a scripted fake LLM.
(No API keys or internet needed.)"""
import functools, os, sys, threading
from http.server import HTTPServer
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "backend"))
os.environ.update(ALLOW_PRIVATE_URLS="1", ACCESS_TOKEN="tok", DISABLE_SCHEDULER="1",
                  DATA_DIR=os.environ.get("E2E_DATA", "/tmp/e2e-data"),
                  GEMINI_API_KEY="x", PRICE_PER_M_INPUT="0.1", PRICE_PER_M_OUTPUT="0.4")
from tests.conftest import Handler, element_id, scripted, always_ok
srv = HTTPServer(("127.0.0.1", int(os.environ.get("E2E_SITE_PORT", "8799"))), Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
SITE = f"http://127.0.0.1:{os.environ.get('E2E_SITE_PORT', '8799')}"
import main
main.BROWSER_START_URL = SITE + "/"

def fake(*a, **k):
    pass

def make_planner():
    return scripted(
        [{"action": "navigate", "url": SITE + "/results"}],
        lambda dom, h: [{"action": "click", "id": element_id(dom, r'button "Pay now"')}],
        [{"action": "finish", "result": "Phone B is the cheapest at Rs. 19,499",
          "data": [{"name": "Phone A", "price": 24999, "url": SITE + "/a"}, {"name": "Phone B", "price": 19499, "url": SITE + "/b"}]}],
    )

_Real = main.AgentRunner

def runner_factory(*args, **kwargs):
    planner = make_planner()
    async def metered(*a, **k):
        out = await planner(*a, **k)
        k["meter"].add(2400, 120, "gemini")
        return out
    return _Real(*args, planner_fn=metered, verifier_fn=always_ok, **kwargs)

main.AgentRunner = runner_factory
import uvicorn
uvicorn.run(main.app, host="127.0.0.1", port=int(os.environ.get("E2E_API_PORT", "8765")), log_level="warning")
