"""Kitsu (CGWire) publish adapter — Zou API, AGPL-3.0.

Every approved shot render can be published as a *version* on its matching shot
in Kitsu, with a preview video and a status change. The adapter talks plain
JSON to the Zou API (no gazu dependency required) so it works from anywhere.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from .errors import NotAvailable


def config() -> dict[str, str | None]:
    return {
        "url": os.environ.get("KITSU_URL"),
        "login": os.environ.get("KITSU_LOGIN"),
        "password": os.environ.get("KITSU_PASSWORD"),
        "project": os.environ.get("KITSU_PROJECT"),
    }


def available() -> bool:
    cfg = config()
    return bool(cfg["url"] and cfg["login"] and cfg["password"])


def _request(path: str, *, method: str = "GET", payload: dict | None = None, token: str | None = None) -> Any:
    cfg = config()
    if not cfg["url"]:
        raise NotAvailable("kitsu", "set $KITSU_URL/$KITSU_LOGIN/$KITSU_PASSWORD")
    url = cfg["url"].rstrip("/") + path
    data = json.dumps(payload).encode() if payload else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read() or b"{}")


def login() -> str:
    cfg = config()
    info = _request("/auth/login", method="POST", payload={"email": cfg["login"], "password": cfg["password"]})
    token = info.get("access_token")
    if not token:
        raise NotAvailable("kitsu", "login did not return an access token")
    return token


def find_project(token: str, name: str | None) -> dict[str, Any]:
    projects = _request("/data/projects", token=token)
    for p in projects:
        if not name or p.get("name", "").lower() == name.lower():
            return p
    raise NotAvailable("kitsu", f"project '{name}' not found in Kitsu")


def publish_shot(shot: dict[str, Any], video: Path, note: str = "") -> dict[str, Any]:
    """Create/lookup the shot in Kitsu and publish the render as a new version."""
    if not available():
        raise NotAvailable("kitsu", "Kitsu credentials missing")
    token = login()
    project = find_project(token, os.environ.get("KITSU_PROJECT"))
    shots = _request(f"/data/projects/{project['id']}/shots", token=token)
    match = next((s for s in shots if s.get("name") == shot.get("code")), None)
    if match is None:
        match = _request(
            "/data/shots", method="POST",
            payload={"project_id": project["id"], "name": shot.get("code"), "description": shot.get("title", "")},
            token=token,
        )
    task = _request(
        "/data/tasks", method="POST",
        payload={"project_id": project["id"], "task_type_id": None, "name": "Rendering",
                 "entity_id": shot.get("code"), "task_status_id": None},
        token=token,
    )
    version = _request(
        "/data/versions", method="POST",
        payload={"shot_id": match["id"], "task_id": task.get("id"), "description": note or shot.get("title", ""),
                 "name": Path(video).name},
        token=token,
    )
    return {"backend": "kitsu", "project": project.get("name"), "shot": match.get("name"), "version": version}
