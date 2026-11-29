"""demo-vid-mcp bridge (sandraschi/demo-vid-mcp, MIT).

That server records a real browser walkthrough of a page, narrates it with TTS,
adds music/SFX/transitions and returns an MP4 + WebVTT/SRT + poster. For a studio
it is the *release-trailer* machine: instead of hand-editing a promo of the
episode, we point it at the studio's own web UI and let it direct the trailer.

Transport
---------
MCP over stdio (`uvx mcpb run …`) or SSE/HTTP when the server runs elsewhere.
We speak JSON-RPC 2.0 directly (no SDK dependency) so the adapter works on the
same bare Python that runs the rest of the studio.

Tools we rely on (see the project README):
    demo_vid_generate, demo_vid_list_pages, demo_vid_script_draft,
    demo_vid_script_validate, demo_vid_list
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any

DEFAULT_TIMEOUT = 120


class DemoVidError(RuntimeError):
    pass


# ---------------------------------------------------------------------------
# transport
# ---------------------------------------------------------------------------
class StdioMCP:
    """Minimal JSON-RPC client over a child process' stdin/stdout."""

    def __init__(self, command: list[str], env: dict[str, str] | None = None) -> None:
        self.command = command
        self.proc = subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, bufsize=1, env={**os.environ, **(env or {})},
        )
        self._id = 0
        self._lock = threading.Lock()
        self._stderr: list[str] = []
        threading.Thread(target=self._drain, daemon=True).start()
        self.initialize()

    def _drain(self) -> None:
        assert self.proc.stderr
        for line in self.proc.stderr:
            self._stderr.append(line.rstrip())
            if len(self._stderr) > 200:
                self._stderr = self._stderr[-200:]

    def _send(self, payload: dict[str, Any]) -> None:
        assert self.proc.stdin
        self.proc.stdin.write(json.dumps(payload) + "\n")
        self.proc.stdin.flush()

    def _read(self, deadline: float) -> dict[str, Any]:
        assert self.proc.stdout
        while time.time() < deadline:
            line = self.proc.stdout.readline()
            if not line:
                raise DemoVidError("demo-vid-mcp closed the connection\n" + "\n".join(self._stderr[-10:]))
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue  # log noise on stdout
            if "id" in msg:
                return msg
        raise TimeoutError("demo-vid-mcp did not answer in time")

    def request(self, method: str, params: dict[str, Any] | None = None, timeout: float = DEFAULT_TIMEOUT) -> Any:
        with self._lock:
            self._id += 1
            rid = self._id
            self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}})
            msg = self._read(time.time() + timeout)
        if "error" in msg:
            raise DemoVidError(f"{method}: {msg['error'].get('message')}")
        return msg.get("result")

    def initialize(self) -> Any:
        result = self.request("initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "aniforge-studio", "version": "1.0.0"},
        })
        self.notify("notifications/initialized", {})
        return result

    def notify(self, method: str, params: dict[str, Any]) -> None:
        with self._lock:
            self._send({"jsonrpc": "2.0", "method": method, "params": params})

    def list_tools(self) -> list[dict[str, Any]]:
        return self.request("tools/list", {})["tools"]

    def call(self, name: str, arguments: dict[str, Any], timeout: float = DEFAULT_TIMEOUT) -> Any:
        result = self.request("tools/call", {"name": name, "arguments": arguments}, timeout=timeout)
        return _unwrap(result)

    def close(self) -> None:
        try:
            self.proc.terminate()
            self.proc.wait(timeout=5)
        except Exception:  # noqa: BLE001
            self.proc.kill()

    @property
    def log(self) -> list[str]:
        return list(self._stderr)


def _unwrap(result: Any) -> Any:
    """MCP returns {content: [{type: text, text: "…json…"}]} — parse when possible."""
    if not isinstance(result, dict):
        return result
    content = result.get("content") or []
    texts = [c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text"]
    if not texts:
        return result
    blob = "\n".join(texts)
    try:
        return json.loads(blob)
    except json.JSONDecodeError:
        return blob


# ---------------------------------------------------------------------------
# the adapter
# ---------------------------------------------------------------------------
def available() -> bool:
    """Is demo-vid-mcp reachable in any supported mode?"""
    if os.environ.get("DEMO_VID_MCP_URL"):
        return True
    if os.environ.get("DEMO_VID_MCP_CMD"):
        return True
    return shutil.which("mcpb") is not None or shutil.which("uvx") is not None


def _command() -> list[str]:
    if os.environ.get("DEMO_VID_MCP_CMD"):
        return os.environ["DEMO_VID_MCP_CMD"].split()
    if shutil.which("mcpb"):
        return ["mcpb", "run", "sandraschi/demo-vid-mcp"]
    return ["uvx", "--from", "mcpb", "mcpb", "run", "sandraschi/demo-vid-mcp"]


class DemoVidClient:
    def __init__(self, timeout: float = DEFAULT_TIMEOUT) -> None:
        self.timeout = timeout
        self.transport: StdioMCP | None = None
        self.url = os.environ.get("DEMO_VID_MCP_URL", "")

    # -- lifecycle -------------------------------------------------------
    def __enter__(self) -> "DemoVidClient":
        if self.url:
            self.transport = None  # HTTP mode: JSON-RPC posted to the URL
            self._rpc = self._http_rpc
            self._rpc("initialize", {"protocolVersion": "2024-11-05", "capabilities": {},
                                     "clientInfo": {"name": "aniforge", "version": "1.0.0"}})
        else:
            self.transport = StdioMCP(_command())
            self._rpc = self.transport.request
        return self

    def __exit__(self, *exc: Any) -> None:
        if self.transport:
            self.transport.close()

    def _http_rpc(self, method: str, params: dict[str, Any]) -> Any:
        req = urllib.request.Request(
            self.url, data=json.dumps({"jsonrpc": "2.0", "id": int(time.time() * 1000),
                                       "method": method, "params": params}).encode(),
            headers={"Content-Type": "application/json", "Accept": "application/json, text/event-stream"},
        )
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            body = resp.read().decode()
        for line in body.splitlines():
            if line.startswith("data:"):
                body = line[5:].strip()
                break
        msg = json.loads(body)
        if "error" in msg:
            raise DemoVidError(msg["error"].get("message", "rpc error"))
        return msg.get("result")

    # -- tools -----------------------------------------------------------
    def tools(self) -> list[str]:
        return [t["name"] for t in self._rpc("tools/list", {})["tools"]]

    def call(self, tool: str, **arguments: Any) -> Any:
        return _unwrap(self._rpc("tools/call", {"name": tool, "arguments": arguments}))

    def list_pages(self, repo: str) -> Any:
        return self.call("demo_vid_list_pages", repo=repo)

    def script_draft(self, repo: str, **kw: Any) -> Any:
        return self.call("demo_vid_script_draft", repo=repo, **kw)

    def script_validate(self, script_yaml: str) -> Any:
        return self.call("demo_vid_script_validate", script_yaml=script_yaml)

    def generate(self, repo: str, script_yaml: str, *, base_url: str, theme: str = "dark",
                 aspect_ratio: str = "16:9", resolution: str = "1080p",
                 voice: str | None = None, music_enabled: bool = False,
                 music_prompt: str | None = None, page_config: dict[str, Any] | None = None,
                 timeout: float = 900) -> Any:
        args: dict[str, Any] = {
            "repo": repo, "script_yaml": script_yaml, "base_url": base_url, "theme": theme,
            "aspect_ratio": aspect_ratio, "resolution": resolution, "music_enabled": music_enabled,
        }
        if voice:
            args["voice"] = voice
        if music_prompt:
            args["music_prompt"] = music_prompt
        if page_config:
            args["page_config"] = page_config
        self.timeout = timeout
        return self.call("demo_vid_generate", **args)

    def list_videos(self) -> Any:
        return self.call("demo_vid_list")


# ---------------------------------------------------------------------------
# studio-side helper: turn a project into a demo-vid script
# ---------------------------------------------------------------------------
def script_for_project(project: dict[str, Any], base_url: str) -> str:
    """Build the YAML script demo-vid-mcp expects, from a studio project."""
    title = project.get("title", "AniForge")
    slug = project.get("slug", "")
    scenes = [
        ("hero", "/", title, "هذا هو استوديو الأنمي ثلاثي الأبعاد الخاص بي."),
        ("plan", f"/?project={slug}&tab=pipeline", "الإخراج الآلي",
         "نضغط زراً واحداً فيُبنى الـ beat sheet والكاميرا والإضاءة والشخصيات."),
        ("shots", f"/?project={slug}&tab=shots", "اللقطات",
         "كل لقطة تُصيَّر بـ cel shading وتُركَّب على مزرعة تصيير موزّعة."),
        ("preview", f"/?project={slug}&tab=edit", "الحلقة النهائية",
         "ثم تُجمّع في حلقة واحدة جاهزة للنشر على يوتيوب."),
    ]
    out = ["# auto-generated trailer script for demo-vid-mcp", "scenes:"]
    for key, url, caption, narration in scenes:
        out += [f"  {key}:", f"    url: {url}", f'    caption: "{caption}"', f'    narration: "{narration}"']
    out.append(f"base_url: {base_url}")
    return "\n".join(out)


_SRT_TS = re.compile(r"(\d{2}):(\d{2}):(\d{2}),(\d{3})")


def parse_srt(text: str) -> list[dict[str, Any]]:
    """Tiny SRT parser so the studio can import demo-vid captions as subtitles."""
    cues: list[dict[str, Any]] = []
    for block in re.split(r"\n\s*\n", text.strip()):
        lines = [ln for ln in block.splitlines() if ln.strip()]
        if len(lines) < 2:
            continue
        timing = next((ln for ln in lines if "-->" in ln), None)
        if not timing:
            continue
        start, _, end = timing.partition("-->")
        cues.append({
            "start": _ts(start.strip()),
            "end": _ts(end.strip()),
            "text": " ".join(ln for ln in lines if "-->" not in ln and not ln.strip().isdigit()),
        })
    return cues


def _ts(value: str) -> float:
    m = _SRT_TS.match(value)
    if not m:
        return 0.0
    h, mi, s, ms = (int(g) for g in m.groups())
    return h * 3600 + mi * 60 + s + ms / 1000
