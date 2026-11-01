"""Saved login profiles.

A profile is a Playwright *storage state* (cookies + localStorage) saved under
DATA_DIR/profiles. Loading it into a fresh browser context starts the session
already signed in. Because it is only a snapshot, several sessions (live or
scheduled) can use the same profile at once; the last save wins.

Cookies are as sensitive as passwords. Set PROFILE_ENCRYPTION_KEY (a Fernet key)
to encrypt them at rest, and always set ACCESS_TOKEN on a public server.
Generate a key with:
    python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
"""
import json
import os
import re
import time
from pathlib import Path

from store import DEFAULT_DATA_DIR

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")


def normalize_name(name: str) -> str:
    cleaned = re.sub(r"\s+", "-", (name or "").strip().lower())
    if not NAME_RE.match(cleaned):
        raise ValueError("Profile names use letters, numbers, '-' or '_' (max 40 characters).")
    return cleaned


class ProfileStore:
    def __init__(self, data_dir: Path | str | None = None, key: str | None = None):
        self.dir = Path(data_dir or DEFAULT_DATA_DIR) / "profiles"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.key = key if key is not None else os.getenv("PROFILE_ENCRYPTION_KEY", "")

    # ---- helpers ----
    def _fernet(self):
        from cryptography.fernet import Fernet
        return Fernet(self.key.encode())

    def _paths(self, name: str) -> tuple[Path, Path]:
        return self.dir / f"{name}.json", self.dir / f"{name}.enc"

    def exists(self, name: str) -> bool:
        try:
            return any(p.exists() for p in self._paths(normalize_name(name)))
        except ValueError:
            return False

    # ---- API ----
    def save(self, name: str, state: dict) -> str:
        name = normalize_name(name)
        plain, enc = self._paths(name)
        raw = json.dumps({"saved_at": time.time(), "state": state}).encode()
        if self.key:
            target, data, stale = enc, self._fernet().encrypt(raw), plain
        else:
            target, data, stale = plain, raw, enc
        tmp = target.with_suffix(target.suffix + ".tmp")
        tmp.write_bytes(data)
        os.chmod(tmp, 0o600)
        tmp.replace(target)
        stale.unlink(missing_ok=True)  # never keep an old copy in the other format
        return name

    def _read(self, name: str) -> dict | None:
        plain, enc = self._paths(name)
        if enc.exists():
            if not self.key:
                raise RuntimeError("This profile is encrypted but PROFILE_ENCRYPTION_KEY is not set.")
            return json.loads(self._fernet().decrypt(enc.read_bytes()))
        if plain.exists():
            return json.loads(plain.read_bytes())
        return None

    def load(self, name: str) -> dict | None:
        """The storage-state dict for Playwright, or None if the profile does not exist."""
        data = self._read(normalize_name(name))
        return data["state"] if data else None

    def list(self) -> list[dict]:
        names = sorted({p.stem for p in self.dir.iterdir() if p.suffix in (".json", ".enc")})
        out = []
        for name in names:
            try:
                data = self._read(name)
            except Exception:
                out.append({"name": name, "saved_at": None, "cookies": 0, "domains": [], "locked": True})
                continue
            state = data["state"]
            domains = sorted({c.get("domain", "").lstrip(".") for c in state.get("cookies", []) if c.get("domain")})
            out.append({"name": name, "saved_at": data.get("saved_at"), "cookies": len(state.get("cookies", [])),
                        "domains": domains[:12], "locked": False})
        return out

    def delete(self, name: str) -> bool:
        name = normalize_name(name)
        removed = False
        for p in self._paths(name):
            if p.exists():
                p.unlink()
                removed = True
        return removed


_profiles: ProfileStore | None = None


def get_profiles() -> ProfileStore:
    global _profiles
    if _profiles is None:
        _profiles = ProfileStore()
    return _profiles


def set_profiles(p: ProfileStore | None) -> None:
    global _profiles
    _profiles = p
