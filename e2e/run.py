"""End-to-end UI test runner.

Builds the frontend, starts the test backend (scripted fake LLM) and a static file
server, then drives the UI with Playwright. Needs the backend dependencies and Node:

    cd backend && uv run python ../e2e/run.py          (or: python ../e2e/run.py inside your venv)
"""
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
API_PORT, APP_PORT, SITE_PORT = 8765, 5199, 8799


def wait_for(url: str, timeout: float = 60) -> None:
    end = time.time() + timeout
    while time.time() < end:
        try:
            urllib.request.urlopen(url, timeout=2)
            return
        except Exception:
            time.sleep(0.4)
    raise SystemExit(f"timed out waiting for {url}")


def main() -> int:
    work = Path(tempfile.mkdtemp(prefix="e2e-"))
    dist = work / "dist"
    env = {**os.environ, "E2E_DATA": str(work / "data"), "E2E_SHOTS": str(work),
           "E2E_API_PORT": str(API_PORT), "E2E_SITE_PORT": str(SITE_PORT)}
    procs: list[subprocess.Popen] = []
    try:
        print("building frontend…")
        npm = "npm.cmd" if os.name == "nt" else "npm"
        subprocess.run([npm, "install", "--no-audit", "--no-fund", "--loglevel=error"], cwd=ROOT / "frontend", check=True)
        subprocess.run([npm, "run", "build", "--", "--outDir", str(dist), "--emptyOutDir"], cwd=ROOT / "frontend", check=True,
                       env={**env, "VITE_WS_URL": f"ws://127.0.0.1:{API_PORT}/ws"})
        procs.append(subprocess.Popen([sys.executable, str(ROOT / "e2e" / "server.py")], env=env))
        procs.append(subprocess.Popen([sys.executable, "-m", "http.server", str(APP_PORT), "--bind", "127.0.0.1"], cwd=dist,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        wait_for(f"http://127.0.0.1:{API_PORT}/health")
        wait_for(f"http://127.0.0.1:{APP_PORT}/")
        code = subprocess.run([sys.executable, str(ROOT / "e2e" / "test_ui.py")], env=env).returncode
        print(f"screenshots: {work}")
        return code
    finally:
        for p in procs:
            p.terminate()
        for p in procs:
            try:
                p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                p.kill()
        if os.environ.get("E2E_KEEP") != "1":
            shutil.rmtree(work / "data", ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
