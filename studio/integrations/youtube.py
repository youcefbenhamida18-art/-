"""YouTube publishing — OAuth2 refresh-token flow + resumable upload.

Why this shape: an unattended studio cannot babysit a 1-hour access token, so we
keep only the **refresh token** (obtained once with ``access_type=offline``),
mint access tokens on demand, and upload with the resumable protocol so a flaky
connection can resume instead of restarting a 200 MB file.

Endpoints used (Google, stable):
    token:   https://oauth2.googleapis.com/token
    upload:  https://www.googleapis.com/upload/youtube/v3/videos
             ?uploadType=resumable&part=snippet,status
    thumbnails: https://www.googleapis.com/upload/youtube/v3/thumbnails/set

Credentials (env or .env)::

    YT_CLIENT_ID, YT_CLIENT_SECRET, YT_REFRESH_TOKEN
    # one-time consent (prints a refresh token):
    python -m studio.integrations.youtube --auth

Nothing is stored in the repo. The adapter refuses to run without a token rather
than silently skipping an upload.
"""
from __future__ import annotations

import argparse
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

TOKEN_URL = "https://oauth2.googleapis.com/token"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos"
THUMB_URL = "https://www.googleapis.com/upload/youtube/v3/thumbnails/set"
SCOPE = "https://www.googleapis.com/auth/youtube.upload"
SCOPE_READ = "https://www.googleapis.com/auth/youtube.readonly"


def config() -> dict[str, str | None]:
    return {
        "client_id": os.environ.get("YT_CLIENT_ID"),
        "client_secret": os.environ.get("YT_CLIENT_SECRET"),
        "refresh_token": os.environ.get("YT_REFRESH_TOKEN"),
        "privacy": os.environ.get("YT_PRIVACY", "private"),
        "category": os.environ.get("YT_CATEGORY", "1"),  # 1 = Film & Animation
    }


def available() -> bool:
    c = config()
    return bool(c["client_id"] and c["client_secret"] and c["refresh_token"])


class AuthError(RuntimeError):
    """A refresh failure that says *which* step failed and what to do about it."""

    def __init__(self, message: str, *, step: str, hint: str, http: int | None = None) -> None:
        super().__init__(message)
        self.step = step
        self.hint = hint
        self.http = http

    def as_dict(self) -> dict:
        return {"error": str(self), "step": self.step, "hint": self.hint, "http": self.http}


# Google OAuth failure modes → what the owner has to do. The HTTP status alone is
# not enough: 401 means three very different things depending on the `error` field.
_OAUTH_HINTS = {
    "invalid_grant": (
        "التوافق مرفوض: refresh token منتهٍ أو مُبطَل (أو صادر من عميل OAuth آخر). "
        "أعد توليده بالأمر: python -m studio.integrations.youtube --auth — "
        "وتأكد أن تطبيق OAuth في وضع Production وليس Testing (توكنات وضع الاختبار "
        "تنتهي بعد 7 أيام، وهذا سبب شائع جداً)."
    ),
    "deleted_client": (
        "عميل OAuth الذي صدر منه التوكن **محذوف** من Google Cloud. "
        "لا يمكن إصلاح ذلك بتعديل الأسرار: يجب إنشاء عميل OAuth جديد (Desktop app)، "
        "ثم توليد refresh token جديد بالأمر: python -m studio.integrations.youtube --auth، "
        "ثم استبدال الأسرار الثلاثة YOUTUBE_CLIENT_ID / YOUTUBE_CLIENT_SECRET / YOUTUBE_REFRESH_TOKEN "
        "بالقيم الجديدة معاً (توكن من عميل قديم لا يعمل مع عميل جديد)."
    ),
    "invalid_client": (
        "معرّف/سر العميل غير صحيحين أو لا يطابقان المشروع الذي صدر منه التوكن. "
        "أعد نسخ YOUTUBE_CLIENT_ID وYOUTUBE_CLIENT_SECRET من نفس عميل OAuth."
    ),
    "unauthorized_client": (
        "العميل غير مصرّح له بنوع المنحة refresh_token — أنشئ عميل OAuth من نوع "
        "Desktop/Web واضبط شاشة الموافقة (OAuth consent screen)."
    ),
    "invalid_request": "طلب التوكن ناقص أو بصيغة خاطئة — تحقق من عدم وجود مسافات/أسطر جديدة في الأسرار.",
}


def _redact(text: str, *secrets: str | None) -> str:
    for value in secrets:
        if value and len(value) > 4:
            text = text.replace(value, f"<{len(value)} chars hidden>")
    return text


def access_token() -> str:
    c = config()
    if not (c["client_id"] and c["client_secret"] and c["refresh_token"]):
        missing = [name for name in ("client_id", "client_secret", "refresh_token") if not c[name]]
        raise AuthError(
            f"YouTube: الأسرار الناقصة {missing}",
            step="config",
            hint=("في GitHub: Settings → Secrets and variables → Actions أضف "
                  "YOUTUBE_CLIENT_ID وYOUTUBE_CLIENT_SECRET وYOUTUBE_REFRESH_TOKEN. "
                  "لاحظ أن أسرار القراءة (Environment secrets) لا تُمرَّر لجوب عادي — "
                  "استخدم Repository secrets."),
        )
    body = urllib.parse.urlencode({
        "client_id": c["client_id"],
        "client_secret": c["client_secret"],
        "refresh_token": c["refresh_token"],
        "grant_type": "refresh_token",
    }).encode()
    req = urllib.request.Request(TOKEN_URL, data=body, headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            payload = json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            detail = json.loads(raw)
        except Exception:  # noqa: BLE001
            detail = {"error": raw[:200]}
        code = str(detail.get("error") or detail.get("error_description") or f"http_{exc.code}")
        hint = _OAUTH_HINTS.get(code.split(":")[0].strip(), "")
        if not hint:
            hint = ("تعذّر تجديد التوكن. تحقق أن العميل من النوع الصحيح وأن شاشة الموافقة "
                    "منشورة (Production)، وأن التوكن صادر عن *نفس* العميل.")
        raise AuthError(
            _redact(f"فشل تجديد توكن يوتيوب: {code} (HTTP {exc.code})",
                    c["client_secret"], c["refresh_token"]),
            step="token_refresh", hint=hint, http=exc.code) from None
    except Exception as exc:  # noqa: BLE001
        raise AuthError(f"تعذّر الوصول إلى oauth2.googleapis.com: {exc}",
                        step="network", hint="الشبكة محجوبة أو DNS لا يعمل في هذا المشغّل.") from None
    if "access_token" not in payload:
        raise AuthError("رد Google لا يحتوي access_token",
                        step="token_refresh", hint=str(payload)[:200])
    return payload["access_token"]


def diagnose() -> dict:
    """The step-by-step check to run when publishing fails.

    Order matters: an expired refresh token is the most common cause, so we test
    it first and report the exact OAuth error rather than a blanket 401.
    """
    c = config()
    out: dict = {"present": {k: bool(c[k]) for k in ("client_id", "client_secret", "refresh_token")},
                 "token_url": TOKEN_URL}
    try:
        out["access_token"] = "ok" if access_token() else "empty"
        out["scopes_note"] = "توكن صالح — تحقق أن النطاق يشمل youtube.upload"
    except AuthError as exc:
        out.update(exc.as_dict())
    return out


def _metadata(title: str, description: str, tags: list[str], privacy: str, *, made_for_kids: bool = False,
              category: str = "1", publish_at: str | None = None) -> dict[str, Any]:
    status: dict[str, Any] = {
        "privacyStatus": privacy,
        "selfDeclaredMadeForKids": made_for_kids,
        "license": "youtube",
        "embeddable": True,
    }
    if publish_at:
        status["privacyStatus"] = "private"
        status["publishAt"] = publish_at
    return {
        "snippet": {
            "title": title[:100],
            "description": description[:5000],
            "tags": tags[:35],
            "categoryId": category,
            "defaultLanguage": "ar",
            "defaultAudioLanguage": "ar",
        },
        "status": status,
    }


def _resume_offset(range_header: str | None) -> int | None:
    """`Range: bytes=0-1234` → next byte to send (1235)."""
    if not range_header:
        return None
    try:
        span = range_header.split("=", 1)[1]
        _, end = span.split("-", 1)
        return int(end) + 1
    except (IndexError, ValueError):
        return None


def upload(video: Path, *, title: str, description: str = "", tags: list[str] | None = None,
           privacy: str | None = None, thumbnail: Path | None = None,
           publish_at: str | None = None, chunk_mb: int = 8,
           progress: Callable[[float, str], None] | None = None) -> dict[str, Any]:
    """Resumable upload. Returns {video_id, url, status}."""
    token = access_token()
    c = config()
    privacy = privacy or c["privacy"] or "private"
    meta = _metadata(title, description, tags or ["anime", "3d", "aniforge"], privacy,
                     category=c["category"] or "1", publish_at=publish_at)

    init = urllib.request.Request(
        f"{UPLOAD_URL}?uploadType=resumable&part=snippet,status",
        data=json.dumps(meta).encode(),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json; charset=UTF-8",
            "X-Upload-Content-Type": "video/mp4",
            "X-Upload-Content-Length": str(video.stat().st_size),
        },
        method="POST",
    )
    with urllib.request.urlopen(init, timeout=60) as resp:
        session = resp.headers.get("Location")
    if not session:
        raise RuntimeError("YouTube did not return a resumable session URL")

    size = video.stat().st_size
    chunk = max(256 * 1024, chunk_mb * 1024 * 1024)
    sent = 0
    result: dict[str, Any] | None = None
    with video.open("rb") as fh:
        while sent < size:
            data = fh.read(chunk)
            start = sent
            end = sent + len(data) - 1
            req = urllib.request.Request(
                session,
                data=data,
                method="PUT",
                headers={
                    "Content-Length": str(len(data)),
                    "Content-Range": f"bytes {start}-{end}/{size}",
                },
            )
            try:
                with urllib.request.urlopen(req, timeout=600) as resp:
                    body = resp.read()
                    if resp.status in (200, 201) and body:
                        result = json.loads(body)
                        break
                sent = end + 1
            except urllib.error.HTTPError as exc:
                if exc.code == 308:
                    # Resume Incomplete: the Range header says how much landed.
                    # Without it we simply resend this chunk.
                    resume = _resume_offset(exc.headers.get("Range") if exc.headers else None)
                    sent = resume if resume is not None else start
                    continue
                if exc.code in (429, 500, 502, 503, 504):  # transient → retry the same chunk
                    time.sleep(2)
                    continue
                raise RuntimeError(f"upload failed {exc.code}: {exc.read()[:400]!r}") from exc
            if progress:
                progress(sent / size, f"uploaded {sent / 1e6:.1f}/{size / 1e6:.1f} MB")

    if not result:
        raise RuntimeError("upload finished without a response body")

    video_id = result.get("id")
    info = {
        "video_id": video_id,
        "url": f"https://www.youtube.com/watch?v={video_id}",
        "studio": f"https://studio.youtube.com/video/{video_id}/edit",
        "status": result.get("status"),
        "privacy": privacy,
        "scheduled_for": publish_at,
    }
    if thumbnail and thumbnail.exists() and video_id:
        try:
            set_thumbnail(video_id, thumbnail, token)
            info["thumbnail"] = "set"
        except Exception as exc:  # noqa: BLE001 — thumbnail is best-effort
            info["thumbnail"] = f"skipped: {exc}"
    return info


def set_thumbnail(video_id: str, image: Path, token: str | None = None) -> dict[str, Any]:
    token = token or access_token()
    boundary = "aniforge"
    body = (
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"image\"; filename=\"{image.name}\"\r\n"
        f"Content-Type: image/png\r\n\r\n"
    ).encode() + image.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(
        f"{THUMB_URL}?videoId={video_id}", data=body, method="POST",
        headers={"Authorization": f"Bearer {token}", "Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        return json.loads(resp.read() or b"{}")


def channel_info(token: str | None = None) -> dict[str, Any]:
    token = token or access_token()
    req = urllib.request.Request(
        "https://www.googleapis.com/youtube/v3/channels?part=snippet,statistics&mine=true",
        headers={"Authorization": f"Bearer {token}"},
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read())
    items = data.get("items", [])
    if not items:
        return {"channel": None}
    it = items[0]
    return {
        "channel": it["snippet"]["title"],
        "id": it["id"],
        "subscribers": it.get("statistics", {}).get("subscriberCount"),
        "videos": it.get("statistics", {}).get("videoCount"),
    }


# ---------------------------------------------------------------------------
# publishing metadata that actually helps a channel
# ---------------------------------------------------------------------------
def build_metadata(project: dict[str, Any], episode_path: Path) -> dict[str, Any]:
    title = project.get("title", "AniForge Episode")
    style = project.get("style", {}).get("preset", "")
    shots = project.get("shots", [])
    cast = ", ".join(c["name"] for c in project.get("characters", [])[:4]) or "—"
    logline = project.get("logline", "")
    description = "\n".join([
        f"{logline}",
        "",
        f"🎬 {len(shots)} لقطات · أسلوب: {style} · مدة ~{round(sum(s.get('frames', 0) for s in shots) / max(1, project.get('engine', {}).get('fps', 24)), 1)}s",
        f"👥 الشخصيات: {cast}",
        "",
        "صُنع بالكامل داخل AniForge 3D Studio:",
        "• إخراج آلي (beat sheet + كاميرا + إضاءة) • مُصيّر NPR (cel + ink + fog + FX)",
        "• مسار Blender / Goo Engine (.blend لكل لقطة) • Index-AniSora V3.1 للحركة",
        "• صوت: Piper/TTS + visemes + مزج • مونتاج ffmpeg بانتقالات وتدريج",
        "",
        "#anime #3danimation #aniforge #demonslayer #blender",
    ])
    return {
        "title": title[:100],
        "description": description,
        "tags": ["anime", "3d animation", "blender anime", "AniForge", "cel shading",
                 "Demon Slayer style", "anime studio", "anime short film", "AI animation"],
        "thumbnail": episode_path.with_name("poster.png"),
    }


# ---------------------------------------------------------------------------
# one-time interactive consent → prints a refresh token
# ---------------------------------------------------------------------------
def auth_url(redirect_uri: str = "http://localhost:8080/oauth2callback") -> str:
    c = config()
    if not (c["client_id"] and c["client_secret"]):
        raise RuntimeError("set YT_CLIENT_ID and YT_CLIENT_SECRET first")
    return AUTH_URL + "?" + urllib.parse.urlencode({
        "client_id": c["client_id"],
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": f"{SCOPE} {SCOPE_READ}",
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "true",
    })


def exchange_code(code: str, redirect_uri: str = "http://localhost:8080/oauth2callback") -> str:
    c = config()
    body = urllib.parse.urlencode({
        "code": code, "client_id": c["client_id"], "client_secret": c["client_secret"],
        "redirect_uri": redirect_uri, "grant_type": "authorization_code",
    }).encode()
    req = urllib.request.Request(TOKEN_URL, data=body, headers={"Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        payload = json.loads(resp.read())
    if "refresh_token" not in payload:
        raise RuntimeError(f"no refresh_token returned — revoke the app and retry with prompt=consent. {payload}")
    return payload["refresh_token"]


def main() -> int:
    ap = argparse.ArgumentParser(description="YouTube OAuth helper")
    ap.add_argument("--auth", action="store_true", help="print the consent URL")
    ap.add_argument("--code", help="paste the ?code= value from the redirect")
    ap.add_argument("--check", action="store_true", help="verify the configured refresh token")
    args = ap.parse_args()
    if args.auth:
        print(auth_url())
    elif args.code:
        print("YT_REFRESH_TOKEN=" + exchange_code(args.code))
    elif args.check:
        print(json.dumps(channel_info(), indent=2, ensure_ascii=False))
    else:
        ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
