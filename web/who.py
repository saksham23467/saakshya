"""Who is calling, from the Cursor identity helper. A typed name is not an identity."""

from __future__ import annotations

import json
import os
import subprocess
from typing import Mapping

from fastapi import HTTPException

from saakshya.pipeline import ROOT

BRIDGE = ROOT / "web" / "identity_bridge.mjs"
_IDENTITY_HEADERS = ("x-cursor-identity", "x-cursor-identity-v2")


def lookup_viewer(headers: Mapping[str, str]) -> dict | None:
    picked = {key: value for key, value in headers.items() if key.lower() in _IDENTITY_HEADERS}
    try:
        proc = subprocess.run(
            ["node", str(BRIDGE)],
            input=json.dumps(picked),
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
            env=os.environ.copy(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0 or not proc.stdout.strip():
        return None
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return None
    if not data.get("verified") or not data.get("sub") or data.get("kind") not in {"person", "key"}:
        return None
    return {
        "sub": str(data["sub"]),
        "name": str(data.get("name") or ""),
        "kind": str(data["kind"]),
        "simulated": bool(data.get("simulated")),
    }


def require_viewer(headers: Mapping[str, str]) -> dict:
    viewer = lookup_viewer(headers)
    if viewer is None:
        raise HTTPException(status_code=401, detail="Sign in is required for this action.")
    return viewer


def viewer_label(viewer: Mapping[str, str]) -> str:
    name = str(viewer.get("name") or "").strip()
    if viewer.get("kind") == "key":
        return name or "API key"
    return name or "Signed-in reviewer"


def viewer_actor_type(viewer: Mapping[str, str]) -> str:
    return "person" if viewer.get("kind") == "person" else "key"


def public_viewer(viewer: Mapping[str, str]) -> dict:
    shown = {"name": viewer_label(viewer), "kind": viewer.get("kind")}
    if viewer.get("simulated"):
        shown["simulated"] = True
    return shown
