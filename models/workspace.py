"""Versioned, credential-free workspace state.

The workspace is the portable hand-off between the CLI and the extension.  It
contains generated personas, imported personas, overrides, locks, the active
name, and a small settings object.  The format is deliberately separate from
the SQLite store schema: a workspace can be moved between machines without
copying a credential-bearing profile database.

Imported personas use a reserved store pool so an export can separate them from
generated personas again.  Replacing a workspace replaces the workspace-owned
state; it never deletes unrelated generated profiles that were already in the
store.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from fix.redact import has_credentials, redact_overrides, redact_persona, redact_value
from fpr.fingerprint import entropy_bits
from models import store
from verify.fingerprintjs_vX import fingerprint

SCHEMA = "fp-spoof.workspace"
VERSION = 1
IMPORT_POOL = "workspace-import"

_DEFAULT_STATE: Dict[str, Any] = {
    "schemaVersion": 1,
    "enabled": True,
    "active": None,
    "locks": [],
    "overrides": {},
}


class WorkspaceError(ValueError):
    """Raised when a workspace cannot be validated or applied."""


def state_path() -> Path:
    override = os.environ.get("FPSPOOF_WORKSPACE")
    if override:
        return Path(override).expanduser()
    return store.home() / "workspace.json"


def _default_state() -> Dict[str, Any]:
    return {
        "schemaVersion": 1,
        "enabled": True,
        "active": None,
        "locks": [],
        "overrides": {},
    }


def load_state() -> Dict[str, Any]:
    """Read local workspace settings, tolerating a missing or damaged file."""
    path = state_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _default_state()
    if not isinstance(raw, dict):
        return _default_state()
    state = _default_state()
    state["enabled"] = raw.get("enabled") is not False
    state["active"] = raw.get("active") if isinstance(raw.get("active"), str) else None
    locks = raw.get("locks")
    state["locks"] = ([item for item in locks if isinstance(item, str)]
                      if isinstance(locks, (list, tuple)) else [])
    overrides = raw.get("overrides")
    state["overrides"] = redact_overrides(overrides if isinstance(overrides, dict) else {})
    return state


def write_state(state: Dict[str, Any]) -> Path:
    path = state_path()
    store.ensure_parent(path)
    payload = {
        "schemaVersion": 1,
        "enabled": state.get("enabled") is not False,
        "active": state.get("active") if isinstance(state.get("active"), str) else None,
        "locks": [],
        "overrides": redact_overrides(state.get("overrides") or {}),
    }
    locks = state.get("locks")
    payload["locks"] = sorted({str(item) for item in locks
                               if isinstance(item, (str, int, float))}) \
        if isinstance(locks, (list, tuple)) else []
    path.write_text(json.dumps(payload, indent=2, sort_keys=True, default=str) + "\n",
                    encoding="utf-8")
    store.ensure_private_file(path)
    return path


def _row_parts(row: Dict[str, Any]) -> Tuple[str, str, Dict[str, Any]]:
    persona = row.get("persona") or {}
    browser = str(row.get("browser") or persona.get("browser") or "chrome")
    platform = str(row.get("platform") or persona.get("platform") or "windows")
    return browser, platform, persona


def build_workspace(rows: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Build a portable workspace from the current store and local state."""
    state = load_state()
    personas: Dict[str, Any] = {}
    imports: Dict[str, Any] = {}
    for row in rows if rows is not None else store.list_profiles():
        name = str(row.get("name") or "")
        if not name:
            continue
        persona = redact_persona(row.get("persona") or {})
        target = imports if row.get("pool") == IMPORT_POOL else personas
        target[name] = persona
    active = state.get("active")
    if active not in personas and active not in imports:
        active = None
    return {
        "schema": SCHEMA,
        "version": VERSION,
        "exported": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "settings": {"enabled": state.get("enabled") is not False},
        "active": active,
        "locks": sorted({str(item) for item in state.get("locks", [])}),
        "overrides": redact_overrides(state.get("overrides") or {}),
        "personas": personas,
        "imports": imports,
    }


def validate_workspace(payload: Any) -> List[str]:
    """Return every structural/version/security error in a workspace."""
    errors: List[str] = []
    if not isinstance(payload, dict):
        return ["workspace must be a JSON object"]
    if payload.get("schema") != SCHEMA:
        errors.append("schema must be %r" % SCHEMA)
    version = payload.get("version")
    if not isinstance(version, int) or isinstance(version, bool):
        errors.append("version must be an integer")
    elif version > VERSION:
        errors.append("workspace version %s is newer than supported version %s"
                      % (version, VERSION))
    elif version < 1:
        errors.append("workspace version must be at least 1")

    settings = payload.get("settings", {})
    if not isinstance(settings, dict):
        errors.append("settings must be an object")
    elif "enabled" in settings and not isinstance(settings["enabled"], bool):
        errors.append("settings.enabled must be a boolean")

    active = payload.get("active")
    if active is not None and not isinstance(active, str):
        errors.append("active must be a string or null")
    locks = payload.get("locks", [])
    if not isinstance(locks, list) or any(not isinstance(item, str) for item in locks):
        errors.append("locks must be an array of strings")

    groups: Dict[str, Dict[str, Any]] = {}
    for key in ("personas", "imports", "overrides"):
        value = payload.get(key, {})
        if not isinstance(value, dict):
            errors.append("%s must be an object" % key)
            continue
        groups[key] = value
        if any(not isinstance(name, str) or not name for name in value):
            errors.append("%s keys must be non-empty strings" % key)
    for group in ("personas", "imports"):
        for name, persona in (groups.get(group) or {}).items():
            if not isinstance(persona, dict):
                errors.append("%s.%s must be an object" % (group, name))
    for name, patch in (groups.get("overrides") or {}).items():
        if not isinstance(patch, dict):
            errors.append("overrides.%s must be an object" % name)

    names = set((groups.get("personas") or {}).keys()) | set((groups.get("imports") or {}).keys())
    if active and active not in names:
        errors.append("active names an unknown persona: %s" % active)
    if not names:
        errors.append("workspace must contain at least one persona")
    if has_credentials(payload):
        errors.append("workspace contains credentials; export it again without secrets")
    return errors


def parse_workspace(text: str) -> Dict[str, Any]:
    try:
        payload = json.loads(text)
    except ValueError as exc:
        raise WorkspaceError("not valid JSON: %s" % exc) from exc
    errors = validate_workspace(payload)
    if errors:
        raise WorkspaceError("; ".join(errors))
    return payload


def read_workspace(path: Path) -> Dict[str, Any]:
    try:
        return parse_workspace(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise WorkspaceError("cannot read workspace: %s" % exc) from exc


def _upsert_workspace_personas(payload: Dict[str, Any]) -> None:
    for pool, group in ((store.DEFAULT_POOL if hasattr(store, "DEFAULT_POOL") else "default",
                         payload.get("personas") or {}),
                        (IMPORT_POOL, payload.get("imports") or {})):
        for name, raw in group.items():
            persona = redact_persona(raw)
            if not isinstance(persona, dict):
                continue
            browser, platform, _ = _row_parts({"persona": persona})
            try:
                bits = entropy_bits(persona)
            except (TypeError, ValueError, KeyError):
                bits = 0.0
            try:
                score = fingerprint(persona)
            except (TypeError, ValueError, KeyError):
                score = 0.0
            store.upsert(
                name=name,
                pool=pool,
                browser=browser,
                platform=platform,
                entropy=bits,
                fpjs=score,
                persona=persona,
            )


def import_workspace(payload: Any, mode: str = "merge") -> Dict[str, Any]:
    """Apply a workspace to the store/state and return a summary.

    ``merge`` keeps existing state and lets workspace values win on collisions.
    ``replace`` replaces the workspace-owned import rows, overrides, locks, and
    active/enabled settings.  Unrelated generated profiles are never deleted.
    """
    if mode not in ("merge", "replace"):
        raise WorkspaceError("mode must be merge or replace")
    errors = validate_workspace(payload)
    if errors:
        raise WorkspaceError("; ".join(errors))
    clean = redact_value(payload)
    current = load_state()

    if mode == "replace":
        for row in store.list_profiles(IMPORT_POOL):
            store.delete(str(row["name"]))
        next_state = {
            "schemaVersion": 1,
            "enabled": bool((clean.get("settings") or {}).get("enabled", True)),
            "active": clean.get("active"),
            "locks": sorted(set(clean.get("locks") or [])),
            "overrides": redact_overrides(clean.get("overrides") or {}),
        }
    else:
        current_locks = list(current.get("locks") or [])
        next_state = {
            "schemaVersion": 1,
            "enabled": bool((clean.get("settings") or {}).get(
                "enabled", current.get("enabled", True))),
            "active": clean.get("active") or current.get("active"),
            "locks": sorted(set(current_locks) | set(clean.get("locks") or [])),
            "overrides": {
                **(current.get("overrides") or {}),
                **redact_overrides(clean.get("overrides") or {}),
            },
        }

    _upsert_workspace_personas(clean)
    names = {row["name"] for row in store.list_profiles()}
    if next_state["active"] not in names:
        next_state["active"] = next(iter(sorted(names)), None)
    write_state(next_state)
    return {
        "mode": mode,
        "personas": len(clean.get("personas") or {}),
        "imports": len(clean.get("imports") or {}),
        "active": next_state["active"],
        "locks": len(next_state["locks"]),
        "overrides": len(next_state["overrides"]),
    }
