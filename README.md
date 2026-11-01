# Agentic Browser 🤖

### AI-Powered Browser Automation Assistant

Agentic Browser is an AI-powered browser automation application that allows users to control web browsers using natural language commands. Instead of manually clicking buttons, filling forms, or navigating websites, users can simply describe what they want to do, and Agentic Browser converts those instructions into browser actions.

The project combines Large Language Models (LLMs), Python, Playwright, React, and WebSockets to provide an interactive browser automation experience.

---

## 🚀 Features

- **Natural Language Commands:** Control browser activities using simple English instructions.
- **AI-Powered Planning:** Uses LLMs to understand user instructions and generate browser action plans.
- **Automated Browser Control:** Performs browser interactions using Playwright.
- **Real-Time Communication:** Uses WebSockets for communication between frontend and backend.
- **DOM Extraction:** Extracts and processes webpage elements to understand page structure.
- **Interactive Dashboard:** Provides a React-based interface for submitting and monitoring tasks.
- **Multi-Website Automation:** Supports browser workflows across websites.

---

## 🛠️ Tech Stack

| Technology | Purpose |
|---|---|
| Python | Backend development |
| FastAPI | Backend API and WebSocket server |
| React.js | Frontend development |
| Vite | Frontend development server |
| Playwright | Browser automation |
| Gemini API | AI-based task planning |
| Groq API | LLM integration |
| WebSockets | Real-time communication |
| JavaScript | Frontend functionality |

---

## 🏗️ Project Architecture

```text
Agentic Browser/
│
├── backend/
│   ├── main.py
│   ├── planner.py
│   ├── executor.py
│   ├── dom_utils.py
│   ├── pyproject.toml
│   └── README.md
│
├── frontend/
│   ├── public/
│   ├── src/
│   │   ├── App.jsx
│   │   ├── BrowserHero.jsx
│   │   ├── BrowserView.jsx
│   │   ├── CommandPanel.jsx
│   │   ├── Sidebar.jsx
│   │   ├── useWebSocket.js
│   │   └── index.css
│   ├── package.json
│   └── vite.config.js
│
├── docs/
│
├── .gitignore
└── README.md
```

---

## ⚙️ How It Works

1. **User Input:** The user enters a natural language command through the React interface.
2. **Backend Communication:** The frontend sends the command to the FastAPI backend.
3. **AI Planning:** The AI planner understands the instruction and generates the required browser actions.
4. **DOM Processing:** The system extracts relevant webpage information to identify elements.
5. **Browser Execution:** Playwright executes the planned actions in the browser.
6. **Real-Time Updates:** WebSockets communicate execution updates to the frontend.
7. **Task Completion:** The user receives the execution result.

---

## 💻 Installation and Setup

### 1. Clone the Repository

```bash
git clone YOUR_GITHUB_REPOSITORY_URL
cd Agentic Browser
```

### 2. Backend Setup

Navigate to the backend folder:

```bash
cd backend
```

Create a virtual environment:

```bash
python -m venv .venv
```

Activate it on Windows:

```powershell
.venv\Scripts\activate
```

Install dependencies using UV:

```bash
uv sync
```

Install Playwright browser:

```bash
uv run playwright install chromium
```

### 3. Environment Variables

Create a `.env` file inside the backend directory and configure the API keys required by your planner.

```env
GEMINI_API_KEY=your_gemini_api_key
GROQ_API_KEY=your_groq_api_key
```

Never upload API keys or other sensitive credentials to GitHub.

### 4. Start Backend

```bash
uv run python main.py
```

### 5. Frontend Setup

Open another terminal:

```bash
cd frontend
```

Install dependencies:

```bash
npm install
```

Start the frontend:

```bash
npm run dev
```

Open the local URL displayed by Vite in your browser.

---

## 🎯 Use Cases

- Automating repetitive browser tasks.
- Navigating websites using natural language.
- Automating form-filling workflows.
- Extracting information from webpages.
- Performing repetitive web interactions.
- Simplifying everyday browser activities.

---

## 🔮 Future Improvements

- Support for additional LLM providers.
- Improved multi-step task planning.
- Better error handling and recovery.
- Enhanced browser element detection.
- Task history and execution tracking.
- More advanced automation workflows.
- Improved security and user authentication.

---

## 👨‍💻 Author

**Devkumar Rajole**

GitHub: [GitHub Profile](https://github.com/devkumar003)

---

## ⭐ Support

If you find this project interesting, consider giving it a ⭐ on GitHub!

**Agentic Browser – Making Browser Automation Smarter with AI.**
---

# v2 — Advanced features

## ✨ What's new

| # | Feature | Where |
|---|---|---|
| 1 | **Confirm before risky actions** — clicking Pay / Buy / Place order / Checkout, or typing into password / card / OTP fields, pauses the agent and shows an Approve / Deny dialog with a screenshot. Scheduled (unattended) runs never perform these. | `agent.py` (`assess_risk`), `ConfirmModal.jsx` |
| 2 | **Pause & take over mid-task** — Pause stops the agent at the next step; the browser is yours (click, scroll, type, change tabs) until you press Resume. | `AgentRunner._checkpoint`, Navbar |
| 3 | **Login / captcha hand-off** — captchas, "verify you are human" pages, password forms (or the model's own `ask_user` action) pause the agent and ask you to handle it, then continue. | `dom_utils.detect_blocker` |
| 4 | **Address bar, back / forward / reload** | `BrowserHero.jsx` |
| 5 | **Numbered-element page reading** — every visible clickable element gets a number; the model replies `{"action":"click","id":7}` instead of guessing CSS selectors. Prompts are ~3–5× smaller. | `dom_utils.get_numbered_snapshot` |
| 6 | **Memory** — notes you save ("I live in Indore, budget under ₹25k") and your last finished tasks are given to the agent. | `store.memory_context`, Library → Memory |
| 7 | **Multi-tab** — popups become the active tab; the agent has `new_tab` / `switch_tab` / `close_tab`; you get a tab strip. | `BrowserSession` |
| 8 | **Self-check** — before accepting "finish", a second LLM call verifies the claim against the final page (max 2 rejections). Fails open if the verifier errors. | `planner.verify_completion` |
| 9 | **Structured results** — the agent returns a table in `data`; the UI shows it and offers **CSV / Excel** download. | `ResultPanel.jsx`, `GET /api/runs/{id}/export` |
| 10 | **Task history & replay** — every run, its steps and screenshots are saved (SQLite); replay as a slideshow, re-run, delete. | Library → History |
| 11 | **Saved workflows, scheduler & price alerts** — turn a run into a workflow, run it hourly/daily in a hidden browser, get an alert when the lowest price drops below your threshold. | `scheduler.py`, Library → Workflows / Alerts |
| 12 | **Voice input** — 🎤 button (browser Web Speech API; Chrome / Edge / Safari). | `useVoice.js` |
| 13 | **Access control** — `ACCESS_TOKEN` login, CORS allow-list, per-IP rate limits, browser-slot cap, and a URL guard that blocks `localhost`, private/link-local/metadata addresses and non-http(s) schemes. | `security.py` |
| 14 | **Model picker, fallback & cost counter** — Auto / Gemini / Groq per task, automatic Gemini→Groq fallback on quota errors, live token and estimated-cost counter. | `planner.py` |
| 15 | **Automated tests** — 138 tests (unit, real-Chromium, agent loop, REST, WebSocket). | `backend/tests/` |

Also fixed: the screen is now interactive (click / scroll / type), **Stop** really cancels the running task, a run that hits the step limit is reported as *incomplete* instead of "done", recoverable failures show as failed steps instead of flipping the whole UI to "error", and history sent to the model is compacted.

## ⚙️ Setup

```bash
# backend
cd backend
uv sync                       # or: pip install -e . (see pyproject.toml)
playwright install chromium
cp ../.env.example ../.env    # add GEMINI_API_KEY and/or GROQ_API_KEY
python main.py                # http://localhost:8000

# frontend
cd frontend
cp .env.example .env.local    # points the UI at ws://localhost:8000/ws
npm install
npm run dev
```

Configuration is documented in [`.env.example`](.env.example).

## 🔐 Before you deploy publicly

1. **Rotate any API key that was ever shared or committed.**
2. Set `ACCESS_TOKEN` (the UI will show a login screen) and `ALLOWED_ORIGINS` to your frontend's URL.
3. Keep `MAX_BROWSERS` low on small servers (each session is a full Chromium).
4. History lives in `DATA_DIR`. On Render's free tier the disk is ephemeral; attach a persistent disk if you need history, workflows and alerts to survive deploys.
5. The URL guard blocks private, loopback, link-local and cloud-metadata addresses for every page navigation, **including each redirect hop**, and for subresource requests (checked per host, cached for a minute). It does not defend against DNS rebinding, so for a public deployment also run the server in a network that cannot reach internal services.

## 🧪 Tests

```bash
cd backend
pip install pytest pytest-asyncio pytest-timeout httpx openpyxl   # or: uv sync --group dev
python -m pytest              # ~1.5 min; launches real headless Chromium against local test pages
```

Tests use a scripted fake LLM and a local web server, so they need no API keys or internet access.

## 🔌 WebSocket protocol (reference)

Client → server: `task {instruction, provider}`, `stop`, `pause`, `resume`, `confirm_response {id, approved}`, `mouse_click {x, y}` (0–1 fractions), `mouse_wheel {dy}`, `key_press {key}`, `type_text {text}`, `navigate_url {url}`, `nav {action: back|forward|reload}`, `tab_switch|tab_new|tab_close`.

Server → client: `ready`, `screenshot`, `url`, `tabs`, `step`, `status`, `usage`, `pausing`, `paused`, `resumed`, `handoff`, `confirm_request`, `confirm_closed`, `done {result, data, status, run_id, usage}`, `error`, `notice`, `alert`.

REST (all under `/api`, token required when `ACCESS_TOKEN` is set): `config`, `auth/check`, `runs`, `runs/{id}`, `runs/{id}/screens/{n}.png`, `runs/{id}/export?fmt=csv|xlsx`, `notes`, `workflows` (+ `from-run/{id}`, `{id}/run`), `alerts`.


---

# v2.1 — logins, live view, deeper page reading, friendlier UI

| Upgrade | What changed |
|---|---|
| **Saved logins** | In the task panel pick **＋ New login**, sign in on the site once, and the session (cookies + localStorage) is saved as a *profile* on the server. Later sessions and **scheduled workflows** start signed in (choose "run signed in as" when saving a workflow). It saves automatically after a hand-off, when a task finishes, and when you disconnect; 💾 saves immediately. Manage them under **Library → Logins**. Profiles are snapshots, so several sessions can use one at once (last save wins). Set `PROFILE_ENCRYPTION_KEY` to encrypt them at rest and `ACCESS_TOKEN` so only you can use them. |
| **`google-genai` SDK** | Replaced the deprecated `google-generativeai`. Same models and fallback to Groq; also enables screenshots as model input. |
| **Deeper page reading** | The agent now sees **open shadow DOM**, and elements inside **iframes, including cross-origin ones** (payment widgets, embedded forms), numbered in one list. Risky-action checks work inside iframes too. For **canvas / image-only pages** it is shown a screenshot and can use `click_at` / `type_keys`. Screenshots are only sent when needed (canvas, almost-empty page, or after repeated failures) to save tokens; set `VISION=0` to disable. Closed shadow roots and canvas *contents* cannot be read as text. |
| **Live view** | The browser is streamed as JPEG frames over the WebSocket (Chrome screencast) instead of one PNG per action, so clicking, scrolling and typing feel immediate. Falls back to screenshots if streaming is unavailable (`STREAMING=0` forces that). |
| **Friendlier UI** | First-visit guide and **?** help; example tasks; plain-language timeline ("Clicked “Add to cart”"); a working follow-up bar; run-button hints; clearer errors; keyboard shortcuts (`Ctrl+Enter` run, `/` task box, `?` help, `Esc` close); connection banner; phone-friendly layout; reduced-motion support. |

New configuration is documented in [`.env.example`](.env.example). New message types: client → server `use_profile {name}`, `save_profile`; server → client `profile {name, loaded, saved}` and **binary** JPEG frames. New REST: `GET /api/profiles`, `DELETE /api/profiles/{name}`; workflows accept a `profile`.

> **Upgrading an existing install:** `cd backend && uv sync` (new packages: `google-genai`, `cryptography`). Existing databases are migrated automatically. If you use a Gemini key, nothing else changes.


---

# v2.2 — hardening, reliability and repo tooling

| Area | What changed |
|---|---|
| **Redirect-proof URL guard** | Chrome follows redirects internally, so a public page could bounce the browser to `http://169.254.169.254/` or `localhost`. Navigations are now fetched without following redirects, each `Location` is checked, and every hop goes back through the guard. Normal browsing (cookies from `Set-Cookie`, redirects between allowed pages, POST forms, saved logins) is covered by tests. |
| **Stronger payment gate** | Besides Pay / Buy / Checkout buttons, approval is now also required when **Enter** is pressed in a form that has card fields or a purchase-style submit button, and when a generic *Continue / Submit* button belongs to a form with card fields. Purchase and password wording is recognised in **Hindi, Chinese, Japanese, Korean, Spanish, Portuguese, French and German** as well as English. Password-only login forms are not treated as payments (typing the password still asks). It is a safety net, not a guarantee: it cannot see a payment button whose label is an image, or a site that submits through scripts. |
| **Clean shutdown** | Session cleanup now runs to completion even if the server cancels the connection handler, and every step is time-bounded, so a dropped connection can no longer leak a Chromium process or a browser slot. `/health` reports `browsers_in_use`. A navigation that starts right after a blocked one is retried once. |
| **Python 3.14** | The full suite was run on Python 3.14 (your `.python-version`) using the locked dependencies. |
| **UI end-to-end test** | `e2e/` builds the frontend, starts the app with a scripted fake model and a local test website, and drives the real UI in Chromium (login, live stream, saved login, approvals, results, history, workflows, phone layout). Run: `cd backend && uv run python ../e2e/run.py`. |
| **Docker & CI** | `backend/Dockerfile`, `docker-compose.yml` and `.github/workflows/ci.yml` (backend tests, frontend lint + build, UI end-to-end). **These were written but not executed** (no Docker or GitHub Actions in the build environment), so expect to adjust them on first use. |
| **Cleanup** | Removed the unused `Sidebar.jsx` and `BrowserView.jsx`. |

```bash
# Docker (from the repository root)
cp .env.example .env     # add your keys, ACCESS_TOKEN, PROFILE_ENCRYPTION_KEY
docker compose up --build
```
