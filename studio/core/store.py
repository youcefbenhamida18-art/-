"""On-disk project store.

Everything a production needs lives in one portable folder::

    data/projects/<slug>/
        project.json          # single source of truth (atomic writes)
        renders/              # one folder per shot: frames / mp4 / manifest
        library/              # uploaded references, LUTs, voices, models
        logs/                 # job logs

The store is deliberately dependency-free (stdlib only) and safe to back up.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any

ROOT = Path(os.environ.get("ANIFORGE_HOME", Path(__file__).resolve().parent.parent.parent / "data")).resolve()
PROJECTS = ROOT / "projects"

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,48}$")


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


def now() -> float:
    return time.time()


def slugify(text: str) -> str:
    text = (text or "").strip().lower()
    text = re.sub(r"[^a-z0-9\u0600-\u06FF]+", "-", text)
    text = re.sub(r"-{2,}", "-", text).strip("-")
    return text or "project"


def atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2, sort_keys=False)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


class ProjectLock:
    """Per-project re-entrant lock so concurrent HTTP requests never clobber JSON."""

    _locks: dict[str, threading.RLock] = {}
    _guard = threading.Lock()

    @classmethod
    def get(cls, slug: str) -> threading.RLock:
        with cls._guard:
            if slug not in cls._locks:
                cls._locks[slug] = threading.RLock()
            return cls._locks[slug]


class ProjectStore:
    def __init__(self, base: Path | None = None) -> None:
        self.base = Path(base) if base else PROJECTS
        self.base.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------ paths
    def dir(self, slug: str) -> Path:
        return self.base / slug

    def path(self, slug: str, *parts: str) -> Path:
        p = self.dir(slug).joinpath(*parts)
        p.parent.mkdir(parents=True, exist_ok=True)
        return p

    def exists(self, slug: str) -> bool:
        return (self.dir(slug) / "project.json").exists()

    # ------------------------------------------------------------------- CRUD
    def list(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for child in sorted(self.base.iterdir()):
            meta = child / "project.json"
            if not meta.exists():
                continue
            try:
                data = json.loads(meta.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                continue
            out.append(
                {
                    "slug": data.get("slug", child.name),
                    "title": data.get("title", child.name),
                    "style_summary": data.get("style", {}).get("summary", ""),
                    "updated_at": data.get("updated_at", 0),
                    "shots": len(data.get("shots", [])),
                    "characters": len(data.get("characters", [])),
                    "thumb": self._thumb_url(data.get("slug", child.name), data),
                }
            )
        out.sort(key=lambda p: p.get("updated_at", 0), reverse=True)
        return out

    @staticmethod
    def _thumb_url(slug: str, data: dict[str, Any]) -> str | None:
        for shot in data.get("shots", []):
            render = (shot.get("renders") or {}).get("preview") or {}
            if render.get("url"):
                return render["url"]
        return None

    def create(self, title: str, **seed: Any) -> dict[str, Any]:
        from .models import blank_project

        slug = slugify(seed.pop("slug", "") or title)
        candidate, n = slug, 2
        while self.exists(candidate) or self.dir(candidate).exists():
            candidate = f"{slug}-{n}"
            n += 1
        slug = candidate
        data = blank_project(slug=slug, title=title)
        data.update(seed)
        data["created_at"] = now()
        data["updated_at"] = now()
        self.save(data)
        return data

    def load(self, slug: str) -> dict[str, Any]:
        meta = self.dir(slug) / "project.json"
        if not meta.exists():
            raise KeyError(f"project '{slug}' not found")
        with ProjectLock.get(slug):
            return json.loads(meta.read_text(encoding="utf-8"))

    def save(self, project: dict[str, Any]) -> dict[str, Any]:
        slug = project["slug"]
        project["updated_at"] = now()
        with ProjectLock.get(slug):
            atomic_write_json(self.dir(slug) / "project.json", project)
        return project

    def mutate(self, slug: str, fn) -> dict[str, Any]:
        """Read-modify-write under the project lock. ``fn`` receives the project."""
        with ProjectLock.get(slug):
            project = self.load(slug)
            result = fn(project)
            if isinstance(result, dict):
                project = result
            self.save(project)
            return project

    def delete(self, slug: str) -> None:
        target = self.dir(slug)
        if target.exists():
            shutil.rmtree(target)

    # ------------------------------------------------------------------ shots
    def find_shot(self, project: dict[str, Any], shot_id: str) -> dict[str, Any]:
        for shot in project.get("shots", []):
            if shot["id"] == shot_id or shot.get("code") == shot_id:
                return shot
        raise KeyError(f"shot '{shot_id}' not found")

    def find_character(self, project: dict[str, Any], cid: str) -> dict[str, Any]:
        for ch in project.get("characters", []):
            if ch["id"] == cid or ch.get("name") == cid:
                return ch
        raise KeyError(f"character '{cid}' not found")


STORE = ProjectStore()
