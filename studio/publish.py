"""النشر: youtube (google-api-python-client) + telegram (python-telegram-bot).

لا مكتبة HTTP مكتوبة بيدي للرفع — المكتبتان الرسميتان تفعلان ذلك، وهذا هو المطلوب.
الأسرار تُقرأ من البيئة فقط، ولا تُطبع قيمتها أبداً (وجود + طول فقط).
"""

from __future__ import annotations

import json
import os
from pathlib import Path

SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]

# أسماء الأسرار في GitHub كما أضافها المالك → الأسماء التي يقرأها كود Google
ALIASES = {
    "YOUTUBE_CLIENT_ID": "YT_CLIENT_ID",
    "YOUTUBE_CLIENT_SECRET": "YT_CLIENT_SECRET",
    "YOUTUBE_REFRESH_TOKEN": "YT_REFRESH_TOKEN",
    "TELEGRAM_BOT_TOKEN": "TG_TOKEN",
    "TELEGRAM_CHAT_ID": "TG_CHAT_ID",
}


class PublishError(RuntimeError):
    def __init__(self, message: str, *, step: str, hint: str) -> None:
        super().__init__(message)
        self.step = step
        self.hint = hint


def apply_aliases() -> dict[str, bool]:
    for src, dst in ALIASES.items():
        if os.environ.get(src) and not os.environ.get(dst):
            os.environ[dst] = os.environ[src]
    return {name: bool(os.environ.get(name)) for name in ALIASES}


def secret_report() -> dict:
    """وجود + طول فقط. لا قيمة، ولا بادئة، ولا بصمة."""
    apply_aliases()
    out = {}
    for name in (*ALIASES.values(), "KAGGLE_USERNAME", "KAGGLE_KEY", "KAGGLE_API_TOKEN"):
        value = os.environ.get(name) or ""
        out[name] = {"present": bool(value), "length": len(value)}
    return out


# ---------------------------------------------------------------------------
# YouTube
# ---------------------------------------------------------------------------
def youtube_credentials():
    apply_aliases()
    if not all(os.environ.get(k) for k in ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN")):
        _raise_missing_secrets()
    try:
        from google.auth.transport.requests import Request  # type: ignore
        from google.oauth2.credentials import Credentials  # type: ignore
    except ImportError as exc:
        raise PublishError("google-auth غير مثبّتة", step="import",
                           hint="pip install google-auth google-api-python-client") from exc
    cid, secret, refresh = (os.environ.get("YT_CLIENT_ID"),
                            os.environ.get("YT_CLIENT_SECRET"),
                            os.environ.get("YT_REFRESH_TOKEN"))
    creds = Credentials(token=None, refresh_token=refresh, client_id=cid,
                        client_secret=secret, token_uri="https://oauth2.googleapis.com/token",
                        scopes=SCOPES)
    try:
        creds.refresh(Request())
    except Exception as exc:  # noqa: BLE001
        raise PublishError(redact(str(exc), secret, refresh), step="token_refresh",
                           hint=("invalid_grant → التوكن منتهٍ/مُبطَل (وضع Testing ينهيه بعد 7 أيام). "
                                 "deleted_client → العميل محذوف؛ أنشئ عميلاً جديداً وتوكن جديداً معاً.")
                           ) from None
    return creds


def _raise_missing_secrets() -> None:
    """الأسرار تُذكر بأسمائها التي أضافها المالك، لا بأسمائها الداخلية."""
    missing = [src for src in ("YOUTUBE_CLIENT_ID", "YOUTUBE_CLIENT_SECRET",
                               "YOUTUBE_REFRESH_TOKEN")
               if not os.environ.get(ALIASES[src])]
    raise PublishError("أسرار يوتيوب ناقصة: " + ", ".join(missing), step="config",
                       hint=("GitHub → Settings → Secrets and variables → Actions → "
                             "Repository secrets (Environment secrets لا يراها جوب عادي)"))


def redact(text: str, *secrets: str | None) -> str:
    for value in secrets:
        if value and len(value) > 4:
            text = text.replace(value, f"<{len(value)} chars>")
    return text


def youtube_upload(video: Path, *, title: str, description: str = "", tags: list[str] | None = None,
                   privacy: str = "private", category: str = "24", language: str = "ar",
                   thumbnail: Path | None = None, progress=None) -> dict:
    video = Path(video)
    if not video.exists():
        raise PublishError(f"لا فيديو في {video}", step="input", hint="شغّل مرحلة edit أولاً")
    creds = youtube_credentials()
    try:
        from googleapiclient.discovery import build  # type: ignore
        from googleapiclient.http import MediaFileUpload  # type: ignore
    except ImportError as exc:
        raise PublishError("google-api-python-client غير مثبّتة", step="import",
                           hint="pip install google-api-python-client") from exc
    yt = build("youtube", "v3", credentials=creds, cache_discovery=False)
    body = {
        "snippet": {"title": title[:100], "description": description[:4900],
                    "tags": (tags or [])[:30], "categoryId": category,
                    "defaultLanguage": language, "defaultAudioLanguage": language},
        "status": {"privacyStatus": privacy, "selfDeclaredMadeForKids": False,
                   "embeddable": True},
    }
    media = MediaFileUpload(str(video), chunksize=8 * 1024 * 1024, resumable=True,
                            mimetype="video/mp4")
    request = yt.videos().insert(part="snippet,status", body=body, media_body=media)
    response = None
    while response is None:
        status, response = request.next_chunk()
        if status and progress:
            progress(status.progress(), status.resumable and "uploading" or "finalizing")
    video_id = response["id"]
    if thumbnail and Path(thumbnail).exists():
        request = yt.thumbnails().set(videoId=video_id, media_body=str(thumbnail))
        request.execute()
    url = f"https://youtu.be/{video_id}"
    if progress:
        progress(1.0, url)
    return {"id": video_id, "url": url, "privacy": privacy,
            "bytes": video.stat().st_size}


# ---------------------------------------------------------------------------
# Telegram
# ---------------------------------------------------------------------------
def telegram_notify(text: str, *, token: str | None = None, chat_id: str | None = None) -> dict:
    """إشعار لحظي عند انتهاء الرندر أو حدوث خطأ — عبر المكتبة الرسمية."""
    apply_aliases()
    token = token or os.environ.get("TG_TOKEN")
    chat_id = chat_id or os.environ.get("TG_CHAT_ID")
    if not (token and chat_id):
        return {"sent": False, "reason": "TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID غير مضبوطين"}
    try:
        import asyncio

        from telegram import Bot  # type: ignore
    except ImportError as exc:
        raise PublishError("python-telegram-bot غير مثبّتة", step="import",
                           hint="pip install python-telegram-bot") from exc

    async def _send() -> None:
        async with Bot(token=token) as bot:
            await bot.send_message(chat_id=chat_id, text=text[:4000],
                                   disable_web_page_preview=False)

    try:
        asyncio.run(_send())
        return {"sent": True, "chat": chat_id}
    except Exception as exc:  # noqa: BLE001
        return {"sent": False, "reason": redact(str(exc), token)}


def main(argv: list[str] | None = None) -> int:
    import sys

    argv = argv if argv is not None else sys.argv[1:]
    if "--secrets" in argv:
        print(json.dumps(secret_report(), ensure_ascii=False, indent=2))
        return 0
    if "--test-telegram" in argv:
        print(telegram_notify("✅ AniForge: القناة تعمل"))
        return 0
    print(__doc__)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
