"""SQLite persistence: run history, step screenshots, memory notes,
saved workflows and price alerts."""
import base64
import csv
import io
import json
import os
import shutil
import sqlite3
import threading
import time
import uuid
from pathlib import Path

DEFAULT_DATA_DIR = Path(os.getenv("DATA_DIR", Path(__file__).parent / "data"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
  id TEXT PRIMARY KEY, instruction TEXT NOT NULL, status TEXT NOT NULL,
  result TEXT DEFAULT '', data_json TEXT DEFAULT '', provider TEXT DEFAULT '',
  source TEXT DEFAULT 'manual', created_at REAL NOT NULL, finished_at REAL,
  steps_count INTEGER DEFAULT 0, prompt_tokens INTEGER DEFAULT 0,
  completion_tokens INTEGER DEFAULT 0, cost REAL DEFAULT 0);
CREATE TABLE IF NOT EXISTS steps (
  run_id TEXT NOT NULL, idx INTEGER NOT NULL, action_json TEXT NOT NULL,
  url TEXT DEFAULT '', has_screenshot INTEGER DEFAULT 0, ts REAL NOT NULL,
  PRIMARY KEY (run_id, idx));
CREATE TABLE IF NOT EXISTS notes (
  id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT NOT NULL, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS workflows (
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, instruction TEXT NOT NULL,
  interval_minutes INTEGER, alert_below REAL, enabled INTEGER DEFAULT 1,
  next_run_at REAL, last_run_at REAL, last_status TEXT DEFAULT '',
  last_result TEXT DEFAULT '', last_value REAL, created_at REAL NOT NULL, profile TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS alerts (
  id INTEGER PRIMARY KEY AUTOINCREMENT, workflow_id INTEGER, run_id TEXT,
  message TEXT NOT NULL, value REAL, created_at REAL NOT NULL, seen INTEGER DEFAULT 0);
"""

WORKFLOW_FIELDS = {"name", "instruction", "interval_minutes", "alert_below", "enabled", "profile"}


class Store:
    def __init__(self, data_dir: Path | str | None = None, max_runs: int | None = None):
        self.dir = Path(data_dir or DEFAULT_DATA_DIR)
        self.screens = self.dir / "screens"
        self.screens.mkdir(parents=True, exist_ok=True)
        self.max_runs = max_runs or int(os.getenv("MAX_RUNS_KEPT", "100"))
        self._lock = threading.Lock()
        self._db = sqlite3.connect(self.dir / "agent.db", check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        with self._lock:
            self._db.executescript(SCHEMA)
            cols = {r["name"] for r in self._db.execute("PRAGMA table_info(workflows)")}
            if "profile" not in cols:  # upgrade a v2.0 database in place
                self._db.execute("ALTER TABLE workflows ADD COLUMN profile TEXT DEFAULT ''")
            self._db.commit()

    # ---------- helpers ----------
    def _exec(self, sql, params=()):
        with self._lock:
            cur = self._db.execute(sql, params)
            self._db.commit()
            return cur

    def _all(self, sql, params=()):
        with self._lock:
            return [dict(r) for r in self._db.execute(sql, params).fetchall()]

    def _one(self, sql, params=()):
        rows = self._all(sql, params)
        return rows[0] if rows else None

    # ---------- runs ----------
    def create_run(self, instruction: str, provider: str = "", source: str = "manual") -> str:
        run_id = uuid.uuid4().hex[:12]
        self._exec(
            "INSERT INTO runs (id, instruction, status, provider, source, created_at) VALUES (?,?,?,?,?,?)",
            (run_id, instruction, "running", provider, source, time.time()),
        )
        return run_id

    def add_step(self, run_id: str, idx: int, action: dict, url: str = "", screenshot_b64: str | None = None):
        slim = {k: v for k, v in action.items() if k != "screenshot"}
        has = 0
        if screenshot_b64:
            d = self.screens / run_id
            d.mkdir(parents=True, exist_ok=True)
            (d / f"{idx}.png").write_bytes(base64.b64decode(screenshot_b64))
            has = 1
        self._exec(
            "INSERT OR REPLACE INTO steps (run_id, idx, action_json, url, has_screenshot, ts) VALUES (?,?,?,?,?,?)",
            (run_id, idx, json.dumps(slim, default=str), url, has, time.time()),
        )
        self._exec("UPDATE runs SET steps_count = MAX(steps_count, ?) WHERE id = ?", (idx + 1, run_id))

    def finish_run(self, run_id: str, status: str, result: str = "", data=None, usage: dict | None = None):
        usage = usage or {}
        self._exec(
            "UPDATE runs SET status=?, result=?, data_json=?, finished_at=?, prompt_tokens=?, "
            "completion_tokens=?, cost=? WHERE id=?",
            (status, result or "", json.dumps(data) if data else "", time.time(),
             int(usage.get("prompt_tokens", 0)), int(usage.get("completion_tokens", 0)),
             float(usage.get("cost", 0.0)), run_id),
        )
        self.prune()

    @staticmethod
    def _decode_run(row: dict) -> dict:
        row = dict(row)
        raw = row.pop("data_json", "") or ""
        row["data"] = json.loads(raw) if raw else None
        return row

    def list_runs(self, limit: int = 50) -> list[dict]:
        rows = self._all("SELECT * FROM runs ORDER BY created_at DESC LIMIT ?", (limit,))
        return [self._decode_run(r) for r in rows]

    def get_run(self, run_id: str) -> dict | None:
        row = self._one("SELECT * FROM runs WHERE id=?", (run_id,))
        if not row:
            return None
        run = self._decode_run(row)
        steps = self._all("SELECT * FROM steps WHERE run_id=? ORDER BY idx", (run_id,))
        for s in steps:
            s["action"] = json.loads(s.pop("action_json"))
        run["steps"] = steps
        return run

    def screenshot_path(self, run_id: str, idx: int) -> Path | None:
        p = self.screens / run_id / f"{int(idx)}.png"
        return p if p.exists() else None

    def delete_run(self, run_id: str) -> bool:
        existed = self._one("SELECT id FROM runs WHERE id=?", (run_id,)) is not None
        self._exec("DELETE FROM steps WHERE run_id=?", (run_id,))
        self._exec("DELETE FROM runs WHERE id=?", (run_id,))
        shutil.rmtree(self.screens / run_id, ignore_errors=True)
        return existed

    def prune(self):
        rows = self._all("SELECT id FROM runs ORDER BY created_at DESC")
        for r in rows[self.max_runs:]:
            self.delete_run(r["id"])

    # ---------- export ----------
    @staticmethod
    def rows_for_export(run: dict) -> list[dict]:
        data = run.get("data")
        if isinstance(data, list) and data and all(isinstance(r, dict) for r in data):
            return data
        return [{"instruction": run["instruction"], "result": run.get("result", "")}]

    def export_csv(self, run: dict) -> bytes:
        rows = self.rows_for_export(run)
        cols = list(dict.fromkeys(k for r in rows for k in r))
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: ("" if r.get(k) is None else r.get(k)) for k in cols})
        return ("\ufeff" + buf.getvalue()).encode("utf-8")  # BOM so Excel reads ₹ correctly

    def export_xlsx(self, run: dict) -> bytes:
        from openpyxl import Workbook
        rows = self.rows_for_export(run)
        cols = list(dict.fromkeys(k for r in rows for k in r))
        wb = Workbook()
        ws = wb.active
        ws.title = "Results"
        ws.append(cols)
        for r in rows:
            ws.append([r.get(c) if isinstance(r.get(c), (int, float, str, type(None))) else json.dumps(r.get(c)) for c in cols])
        out = io.BytesIO()
        wb.save(out)
        return out.getvalue()

    # ---------- memory notes ----------
    def add_note(self, text: str) -> int:
        return self._exec("INSERT INTO notes (text, created_at) VALUES (?,?)", (text.strip()[:500], time.time())).lastrowid

    def list_notes(self) -> list[dict]:
        return self._all("SELECT * FROM notes ORDER BY id DESC")

    def delete_note(self, note_id: int) -> bool:
        return self._exec("DELETE FROM notes WHERE id=?", (note_id,)).rowcount > 0

    def memory_context(self, recent: int = 5) -> str:
        """Text given to the planner: saved notes + a few recent finished tasks."""
        parts = []
        notes = self.list_notes()
        if notes:
            parts.append("User preferences/facts:\n" + "\n".join(f"- {n['text']}" for n in notes[:20]))
        runs = self._all(
            "SELECT instruction, result FROM runs WHERE status='done' AND result != '' "
            "ORDER BY created_at DESC LIMIT ?", (recent,))
        if runs:
            parts.append("Recent completed tasks:\n" + "\n".join(
                f"- {r['instruction'][:100]} -> {r['result'][:160]}" for r in runs))
        return "\n\n".join(parts)

    # ---------- workflows ----------
    def create_workflow(self, name: str, instruction: str, interval_minutes: int | None = None,
                        alert_below: float | None = None, profile: str = "") -> int:
        now = time.time()
        nxt = now + interval_minutes * 60 if interval_minutes else None
        return self._exec(
            "INSERT INTO workflows (name, instruction, interval_minutes, alert_below, next_run_at, created_at, profile) "
            "VALUES (?,?,?,?,?,?,?)",
            (name.strip()[:80], instruction.strip(), interval_minutes, alert_below, nxt, now, profile or "")).lastrowid

    def list_workflows(self) -> list[dict]:
        return self._all("SELECT * FROM workflows ORDER BY id DESC")

    def get_workflow(self, wf_id: int) -> dict | None:
        return self._one("SELECT * FROM workflows WHERE id=?", (wf_id,))

    def update_workflow(self, wf_id: int, **fields) -> bool:
        fields = {k: v for k, v in fields.items() if k in WORKFLOW_FIELDS}
        if not fields:
            return False
        if "interval_minutes" in fields:
            iv = fields["interval_minutes"]
            fields["next_run_at"] = time.time() + iv * 60 if iv else None
        sets = ", ".join(f"{k}=?" for k in fields)
        return self._exec(f"UPDATE workflows SET {sets} WHERE id=?", (*fields.values(), wf_id)).rowcount > 0

    def delete_workflow(self, wf_id: int) -> bool:
        return self._exec("DELETE FROM workflows WHERE id=?", (wf_id,)).rowcount > 0

    def due_workflows(self, now: float | None = None) -> list[dict]:
        now = time.time() if now is None else now
        return self._all(
            "SELECT * FROM workflows WHERE enabled=1 AND interval_minutes IS NOT NULL "
            "AND next_run_at IS NOT NULL AND next_run_at <= ?", (now,))

    def record_workflow_run(self, wf_id: int, status: str, result: str, value: float | None):
        wf = self.get_workflow(wf_id)
        if not wf:
            return
        now = time.time()
        nxt = now + wf["interval_minutes"] * 60 if wf["interval_minutes"] else None
        self._exec(
            "UPDATE workflows SET last_run_at=?, last_status=?, last_result=?, last_value=?, next_run_at=? WHERE id=?",
            (now, status, (result or "")[:500], value, nxt, wf_id))

    # ---------- alerts ----------
    def add_alert(self, workflow_id: int | None, run_id: str | None, message: str, value: float | None) -> int:
        return self._exec(
            "INSERT INTO alerts (workflow_id, run_id, message, value, created_at) VALUES (?,?,?,?,?)",
            (workflow_id, run_id, message, value, time.time())).lastrowid

    def list_alerts(self, limit: int = 50) -> list[dict]:
        return self._all("SELECT * FROM alerts ORDER BY id DESC LIMIT ?", (limit,))

    def mark_alert_seen(self, alert_id: int) -> bool:
        return self._exec("UPDATE alerts SET seen=1 WHERE id=?", (alert_id,)).rowcount > 0

    def close(self):
        with self._lock:
            self._db.close()


_store: Store | None = None


def get_store() -> Store:
    global _store
    if _store is None:
        _store = Store()
    return _store


def set_store(store: Store | None) -> None:
    global _store
    _store = store
