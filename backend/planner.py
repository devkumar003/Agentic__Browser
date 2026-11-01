"""LLM planning: next-action selection, completion verification,
provider selection (Gemini / Groq / auto-fallback) and usage metering."""
import base64
import json
import logging
import os
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()
logger = logging.getLogger(__name__)

LLM_LOG_PATH = Path(os.getenv("LLM_LOG_PATH", Path(__file__).parent / "llm_calls.jsonl"))
QUOTA_COOLDOWN_SECONDS = 600


# ── System prompts ─────────────────────────────────────────────────────────────

SYSTEM_PROMPT = """
You are BrowserPilot, a careful browser automation agent.

Each turn you receive: INSTRUCTION, CURRENT_DATE, USER_MEMORY (optional),
CURRENT_URL, PAGE_TITLE, OPEN_TABS (if more than one), ACTION_HISTORY and
PAGE_STATE. PAGE_STATE lists the visible interactive elements, each with a
number, followed by the visible page text.

Example element lines:
  [3] input:text "Search" placeholder="Search products"
  [7] button "Add to cart"
  [12] a "Mobiles" href=/mobiles
  [15] select value="Any" options=Any | 1 adult | 2 adults

OUTPUT RULES:
- Return ONLY a valid JSON array of action objects. No prose, no markdown.
- Refer to elements by their number: {"action":"click","id":7}.
  Numbers are re-assigned every turn, so ONLY use numbers from the latest
  PAGE_STATE. Never reuse a number from ACTION_HISTORY.
- Never invent elements, URLs, prices or page content. Use only what is visible.
- Return one or two logical actions per turn, then look at the page again.
- Never claim success if an action failed.

AVAILABLE ACTIONS:
{"action":"navigate","url":"https://example.com"}
{"action":"click","id":7}
{"action":"type","id":3,"text":"example","clear_first":true}
{"action":"select","id":15,"value":"2 adults"}
{"action":"press","key":"Enter"}
{"action":"scroll","direction":"down","px":600}
{"action":"wait","ms":1500}
{"action":"extract","selector":"h1","description":"Page heading"}
{"action":"back"}  {"action":"forward"}
{"action":"new_tab","url":"https://example.com"}  {"action":"switch_tab","index":0}  {"action":"close_tab"}
{"action":"click_at","x":0.52,"y":0.40}   (only when a SCREENSHOT is attached)
{"action":"type_keys","text":"hello"}      (types at the current focus)
{"action":"ask_user","message":"What the human must do (log in, solve captcha, choose an option)"}
{"action":"finish","result":"Short answer for the user","data":[{"name":"...","price":499,"url":"..."}]}

(If an element has no number, you may fall back to {"selector":"css"} instead of "id".)

SCREENSHOT / CANVAS PAGES:
Elements inside iframes are listed under an IFRAME heading and are used the same way
(by number). Some pages (canvas apps, games, maps, image-only widgets) expose few or
no elements. When a SCREENSHOT is attached, use it: click_at takes x and y as
fractions of the screenshot (0,0 = top-left, 1,1 = bottom-right). Click a field with
click_at, then use type_keys / press. Prefer numbered elements whenever they exist.

FINISH RULES:
- Finish as soon as exactly what the user asked for is done. Put the answer in
  "result". If the user wants a list/comparison (products, fares, prices),
  also put it in "data" as a flat array of objects with consistent keys and
  plain numeric values for prices (e.g. 24999, not "₹24,999").
- Do not go beyond the request: never add to cart, book, buy or pay unless the
  user explicitly asked. Never invent passenger/payment details.
- If a human is needed (login, captcha, OTP, a personal choice) use ask_user.
- If you are truly blocked, finish and explain the blocker in "result".

WORKFLOW:
1. Read CURRENT_URL, PAGE_STATE and ACTION_HISTORY.
2. If the page seems to be loading, use wait.
3. For search boxes: type, then press Enter (or click the search button).
4. For autocomplete inputs: type, wait, then click the matching suggestion.
5. Use scroll when the element you need is marked "(below fold)" or absent.
6. Extract/read the needed information from the page text before finishing.
7. Use USER_MEMORY for the user's stated preferences when it is relevant.

ERROR RECOVERY:
If ACTION_HISTORY shows a failed action, do not repeat it. Re-read PAGE_STATE and
choose a different element or approach. If an action says the user denied it,
do not retry it; finish and report that you stopped before that step.
"""

VERIFY_PROMPT = """
You are a strict QA checker for a browser automation agent.
You receive the user's INSTRUCTION, what the agent claims in RESULT/DATA, the
final page (URL, title, text) and the agent's recent actions.

Decide whether the instruction has really been completed.
- complete=true only if the claim is supported by the final page / actions.
- If the instruction asked for information, it must be present in RESULT or DATA
  and consistent with the page text.
- If the instruction asked for an action (search, filter, add to cart...), the
  page state or history must show it was done.
- If the agent says it is blocked, that is acceptable (complete=true).
Return ONLY JSON: {"complete": true|false, "reason": "one short sentence"}
"""


# ── Usage metering ─────────────────────────────────────────────────────────────

def _price(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except ValueError:
        return default


@dataclass
class UsageMeter:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    calls: int = 0
    providers: set = field(default_factory=set)

    def add(self, prompt: int, completion: int, provider: str = "") -> None:
        self.prompt_tokens += int(prompt or 0)
        self.completion_tokens += int(completion or 0)
        self.calls += 1
        if provider:
            self.providers.add(provider)

    @property
    def cost(self) -> float:
        """Estimated USD cost. Override prices with PRICE_PER_M_INPUT / PRICE_PER_M_OUTPUT."""
        return (self.prompt_tokens * _price("PRICE_PER_M_INPUT", 0.10)
                + self.completion_tokens * _price("PRICE_PER_M_OUTPUT", 0.40)) / 1_000_000

    def as_dict(self) -> dict:
        return {
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "calls": self.calls,
            "cost": round(self.cost, 6),
            "providers": sorted(self.providers),
        }


# ── Providers ──────────────────────────────────────────────────────────────────

_gemini_quota_until: float = 0.0


def gemini_model_name() -> str:
    return os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")


def groq_model_name() -> str:
    return os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")


def available_providers() -> list[str]:
    out = []
    if os.getenv("GEMINI_API_KEY"):
        out.append("gemini")
    if os.getenv("GROQ_API_KEY"):
        out.append("groq")
    return out


def public_config() -> dict:
    return {
        "providers": available_providers(),
        "default_provider": os.getenv("LLM_PROVIDER", "auto"),
        "models": {"gemini": gemini_model_name(), "groq": groq_model_name()},
        "pricing": {"per_m_input": _price("PRICE_PER_M_INPUT", 0.10),
                    "per_m_output": _price("PRICE_PER_M_OUTPUT", 0.40)},
    }


_gemini_clients: dict = {}


def _gemini_client(key: str):
    """One cached google-genai client per API key."""
    if key not in _gemini_clients:
        from google import genai

        _gemini_clients[key] = genai.Client(api_key=key)
    return _gemini_clients[key]


async def _call_gemini(system: str, user: str, meter: UsageMeter | None, image_b64: str | None = None) -> str:
    from google.genai import types

    key = os.getenv("GEMINI_API_KEY")
    if not key:
        raise RuntimeError("GEMINI_API_KEY is not set.")
    contents: list = [user]
    if image_b64:
        contents.append(types.Part.from_bytes(data=base64.b64decode(image_b64), mime_type="image/png"))
    response = await _gemini_client(key).aio.models.generate_content(
        model=gemini_model_name(),
        contents=contents,
        config=types.GenerateContentConfig(
            system_instruction=system, temperature=0, response_mime_type="application/json"),
    )
    usage = getattr(response, "usage_metadata", None)
    if meter is not None:
        meter.add(getattr(usage, "prompt_token_count", 0) or 0,
                  getattr(usage, "candidates_token_count", 0) or 0, "gemini")
    return response.text


async def _call_groq(system: str, user: str, meter: UsageMeter | None, image_b64: str | None = None) -> str:
    from groq import AsyncGroq

    key = os.getenv("GROQ_API_KEY")
    if not key:
        raise RuntimeError("GROQ_API_KEY is not set.")
    model, content = groq_model_name(), user
    vision_model = os.getenv("GROQ_VISION_MODEL")
    if image_b64 and vision_model:  # the default Groq text model cannot read images
        model = vision_model
        content = [{"type": "text", "text": user},
                   {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{image_b64}"}}]
    client = AsyncGroq(api_key=key)
    response = await client.chat.completions.create(
        model=model,
        messages=[{"role": "system", "content": system}, {"role": "user", "content": content}],
        temperature=0,
    )
    usage = getattr(response, "usage", None)
    if meter is not None:
        meter.add(getattr(usage, "prompt_tokens", 0), getattr(usage, "completion_tokens", 0), "groq")
    return response.choices[0].message.content


def _is_quota_error(exc: Exception) -> bool:
    err = str(exc).lower()
    return "quota" in err or "429" in err or "resource" in err or "rate limit" in err


async def _complete(system: str, user: str, provider: str | None, meter: UsageMeter | None,
                    image_b64: str | None = None) -> tuple[str, str]:
    """Run one LLM call. Returns (raw_text, provider_used)."""
    global _gemini_quota_until
    choice = (provider or os.getenv("LLM_PROVIDER", "auto")).lower()
    if choice not in ("auto", "gemini", "groq"):
        choice = "auto"

    if choice == "gemini":
        return await _call_gemini(system, user, meter, image_b64), "gemini"
    if choice == "groq":
        return await _call_groq(system, user, meter, image_b64), "groq"

    # auto: prefer Gemini, fall back to Groq when Gemini is missing / over quota.
    have = available_providers()
    if "gemini" in have and time.time() >= _gemini_quota_until:
        try:
            return await _call_gemini(system, user, meter, image_b64), "gemini"
        except Exception as exc:
            if _is_quota_error(exc) and "groq" in have:
                _gemini_quota_until = time.time() + QUOTA_COOLDOWN_SECONDS
                logger.warning("[PLANNER] Gemini quota hit - using Groq for %ss", QUOTA_COOLDOWN_SECONDS)
            else:
                raise
    if "groq" in have:
        return await _call_groq(system, user, meter, image_b64), "groq"
    raise RuntimeError("No LLM available. Set GEMINI_API_KEY and/or GROQ_API_KEY.")


# ── Prompt assembly ────────────────────────────────────────────────────────────

RECENT_FULL = 8
MAX_ENTRY_CHARS = 6000


def _compress_history(history: list[dict]) -> list[dict]:
    """Keep the last few actions in full, older ones as one-line summaries."""
    out = []
    older, recent = history[:-RECENT_FULL], history[-RECENT_FULL:]
    for a in older:
        target = next((a[k] for k in ("id", "selector", "url", "key") if a.get(k) is not None), "")
        out.append({"action": a.get("action"), "target": str(target)[:60],
                    "ok": "error" not in a, **({"error": str(a["error"])[:120]} if "error" in a else {})})
    for a in recent:
        entry = {k: v for k, v in a.items() if k != "screenshot"}
        if len(json.dumps(entry, default=str)) > MAX_ENTRY_CHARS:
            entry["extracted"] = str(entry.get("extracted"))[:MAX_ENTRY_CHARS] + "…(truncated)"
        out.append(entry)
    return out


def _build_user_message(instruction: str, url: str, title: str, dom: str, history: list[dict],
                        memory: str = "", tabs: str = "", has_image: bool = False) -> str:
    history_text = json.dumps(_compress_history(history), default=str) if history else "[]"
    parts = [f"INSTRUCTION: {instruction}",
             f"CURRENT_DATE: {datetime.now().strftime('%A, %d %B %Y')}"]
    if memory:
        parts.append(f"USER_MEMORY:\n{memory}")
    parts += [f"CURRENT_URL: {url}", f"PAGE_TITLE: {title}"]
    if tabs:
        parts.append(f"OPEN_TABS:\n{tabs}")
    parts += [f"ACTION_HISTORY: {history_text}", f"PAGE_STATE:\n{dom}"]
    if has_image:
        parts.append("SCREENSHOT: attached - the current page as an image.")
    return "\n".join(parts)


def _parse_json(raw: str):
    raw = re.sub(r"^```(?:json)?\s*", "", raw.strip())
    raw = re.sub(r"\s*```$", "", raw.strip())
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        lines = [l.strip() for l in raw.splitlines() if l.strip()]
        return [json.loads(l) for l in lines]  # newline-delimited objects


def _parse_actions(raw: str) -> list[dict]:
    """Parse the model's reply into a list of action dicts (tolerates fences/wrappers)."""
    parsed = _parse_json(raw)

    if isinstance(parsed, dict) and isinstance(parsed.get("actions"), list):
        parsed = parsed["actions"]
    if isinstance(parsed, list) and len(parsed) == 1 and isinstance(parsed[0], list):
        parsed = parsed[0]
    if isinstance(parsed, dict):
        return [parsed]
    if not isinstance(parsed, list):
        raise ValueError(f"Expected a JSON array, got: {type(parsed)}")
    return parsed


def _log_llm_call(*, provider: str, prompt: str, raw_response: str, parsed_actions, error: str | None = None) -> None:
    """Append a compact record. Full prompts only when LOG_FULL_PROMPTS=1."""
    record = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "provider": provider,
        "prompt_chars": len(prompt),
        "prompt": prompt if os.getenv("LOG_FULL_PROMPTS") == "1" else prompt[:300],
        "raw_response": raw_response[:4000],
        "parsed_actions": parsed_actions,
        "error": error,
    }
    try:
        with LLM_LOG_PATH.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, default=str) + "\n")
    except OSError as exc:
        logger.warning("Could not write LLM log: %s", exc)


# ── Public API ─────────────────────────────────────────────────────────────────

async def get_next_actions(
    instruction: str, url: str, title: str, dom: str, history: list[dict],
    *, memory: str = "", tabs: str = "", provider: str | None = None,
    meter: UsageMeter | None = None, screenshot_b64: str | None = None,
) -> list[dict]:
    """Ask the LLM for the next list of actions (optionally with a screenshot)."""
    user_message = _build_user_message(instruction, url, title, dom, history, memory, tabs,
                                       has_image=bool(screenshot_b64))
    raw_text, used = "", provider or ""
    try:
        raw_text, used = await _complete(SYSTEM_PROMPT, user_message, provider, meter, screenshot_b64)
        actions = _parse_actions(raw_text)
        logger.info("[PLANNER] %s -> %s action(s)", used, len(actions))
        _log_llm_call(provider=used, prompt=user_message, raw_response=raw_text, parsed_actions=actions)
        return actions
    except Exception as exc:
        _log_llm_call(provider=used, prompt=user_message, raw_response=raw_text, parsed_actions=[],
                      error=f"{type(exc).__name__}: {exc}")
        logger.error("[PLANNER] failed (%s): %s", used, exc)
        raise


async def verify_completion(
    instruction: str, url: str, title: str, page_text: str, result: str, data,
    history: list[dict], *, provider: str | None = None, meter: UsageMeter | None = None,
) -> tuple[bool, str]:
    """Second-opinion check that the task is really done. Fails open (True) on errors."""
    recent = [{k: v for k, v in a.items() if k not in ("screenshot", "extracted")} for a in history[-10:]]
    user_message = (
        f"INSTRUCTION: {instruction}\nFINAL_URL: {url}\nPAGE_TITLE: {title}\n"
        f"PAGE_TEXT: {page_text[:4000]}\nRESULT: {result}\n"
        f"DATA: {json.dumps(data, default=str)[:3000] if data else 'none'}\n"
        f"RECENT_ACTIONS: {json.dumps(recent, default=str)[:3000]}"
    )
    try:
        raw, used = await _complete(VERIFY_PROMPT, user_message, provider, meter)
        parsed = _parse_json(raw)
        if isinstance(parsed, list) and parsed:
            parsed = parsed[0]
        complete = bool(parsed.get("complete", True))
        reason = str(parsed.get("reason", ""))
        _log_llm_call(provider=used, prompt=user_message, raw_response=raw, parsed_actions=[parsed])
        return complete, reason
    except Exception as exc:
        logger.warning("[VERIFY] skipped (%s)", exc)
        return True, ""
