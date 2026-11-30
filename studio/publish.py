"""النشر — youtube عبر google-api-python-client. لا تيليجرام (بأمر المالك).

أسماء الأسرار كما في صفحة المستودع بالضبط:
    YT_CLIENT_ID · YT_CLIENT_SECRET · YT_REFRESH_TOKEN
    KAGGLE_USERNAME · KAGGLE_API_TOKEN
لا اسم بديل، ولا مساحة، ولا سطر جديد — تُقرأ كما هي.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

SECRETS = (
    "YT_CLIENT_ID",
    "YT_CLIENT_SECRET",
    "YT_REFRESH_TOKEN",
    "KAGGLE_USERNAME",
    "KAGGLE_API_TOKEN",
)
SCOPES = ["https://www.googleapis.com/auth/youtube.upload",
          "https://www.googleapis.com/auth/youtube"]
# النطاق الأدنى الكافي للرفع. إن كان التوكن صادراً بنطاق آخر تماماً (مثلاً
# drive.file) فالتجديد بنطاقنا يفشل بـinvalid_scope.
SCOPE = "https://www.googleapis.com/auth/youtube.upload"


class PublishError(RuntimeError):
    def __init__(self, message: str, *, step: str, hint: str = ""):
        super().__init__(message)
        self.step, self.hint = step, hint


def secret_report() -> dict:
    """وجود + طول فقط. لا قيمة ولا بادئة ولا بصمة."""
    out = {}
    for name in SECRETS:
        raw = os.environ.get(name)
        value = (raw or "").strip()
        row = {"present": bool(value), "length": len(value)}
        if raw and raw != value:
            row["warning"] = "يحتوي مسافات/سطراً جديداً — قد يُرفض من Google"
        out[name] = row
    return out


def missing() -> list[str]:
    return [n for n in SECRETS[:3] if not (os.environ.get(n) or "").strip()]


def credentials():
    lacking = missing()
    if lacking:
        raise PublishError("أسرار يوتيوب ناقصة: " + ", ".join(lacking), step="config",
                           hint="Repository secrets: YT_CLIENT_ID / YT_CLIENT_SECRET / YT_REFRESH_TOKEN")
    try:
        from google.auth.transport.requests import Request  # type: ignore
        from google.oauth2.credentials import Credentials  # type: ignore
    except ImportError as exc:
        raise PublishError("google-auth غير مثبّتة", step="import",
                           hint="pip install google-auth google-api-python-client") from exc

    cid = os.environ["YT_CLIENT_ID"].strip()
    secret = os.environ["YT_CLIENT_SECRET"].strip()
    refresh = os.environ["YT_REFRESH_TOKEN"].strip()
    # محاولة 1: بلا نطاقات. Google يعيد النطاقات الممنوحة فعلاً للتوكن،
    # وبذلك لا يُرفض التوكن بسبب نطاق لم يُوافق عليه أصلاً.
    last: Exception | None = None
    for scopes in (None, [SCOPE]):
        creds = Credentials(token=None, refresh_token=refresh, client_id=cid,
                            client_secret=secret,
                            token_uri="https://oauth2.googleapis.com/token", scopes=scopes)
        try:
            creds.refresh(Request())
        except Exception as exc:  # noqa: BLE001
            last = exc
            text = _oauth_detail(exc)
            if "invalid_scope" in text.lower() and scopes is None:
                continue          # نعيد المحاولة بالنطاق الصريح
            raise PublishError(redact(text, secret, refresh), step="token_refresh",
                               hint=auth_hint(text)) from None
        granted = creds.scopes or []
        if granted and not any("youtube" in sc for sc in granted):
            raise PublishError(
                "التوكن صالح لكنه بلا نطاق يوتيوب — الممنوح: " + ", ".join(granted),
                step="scope",
                hint=("التوكن لم يُمنح youtube.upload. أعد توليده بصلاحية الرفع: "
                      "python -m studio.oauth --auth  ثم حدّث YT_REFRESH_TOKEN."))
        return creds
    text = _oauth_detail(last) if last else "فشل غير معروف"
    raise PublishError(redact(text, secret, refresh), step="token_refresh",
                       hint=auth_hint(text))


def _oauth_detail(exc: Exception) -> str:
    """يستخرج سبب Google الفعلي (error/error_description) من نص google-auth."""
    text = str(exc)
    for marker in ("{", "{"):
        idx = text.find(marker)
        if idx >= 0:
            try:
                payload = json.loads(text[idx:text.rfind("}") + 1])
                code = payload.get("error", "")
                desc = payload.get("error_description", "")
                return f"{code}: {desc}".strip(": ")
            except Exception:  # noqa: BLE001
                break
    return text[:600]


def auth_hint(text: str) -> str:
    low = text.lower()
    if "deleted_client" in low:
        return ("العميل محذوف من Google Cloud — أنشئ عميل OAuth جديداً (Desktop) وولّد "
                "refresh token جديداً، ثم استبدل YT_CLIENT_ID وYT_CLIENT_SECRET "
                "وYT_REFRESH_TOKEN معاً (توكن عميل قديم لا يعمل مع عميل جديد).")
    if "invalid_grant" in low:
        return ("التوكن منتهٍ أو مُبطَل. إن كان التطبيق في وضع Testing فتنتهي توكنات "
                "التحديث بعد 7 أيام — انشره إلى Production ثم ولّد توكناً جديداً.")
    if "invalid_client" in low:
        return "YT_CLIENT_ID أو YT_CLIENT_SECRET لا يطابقان العميل الذي صدر منه التوكن."
    if "unauthorized_client" in low:
        return "نوع العميل غير مؤهل — أنشئه كـ Desktop app وفعّل YouTube Data API v3."
    if "invalid_scope" in low:
        return ("التوكن لم يُوافق على نطاق youtube.upload (invalid_scope). أعد توليده "
                "بأمر: python -m studio.oauth --auth — سيطلب نطاق الرفع تحديداً، "
                "ثم استبدل YT_REFRESH_TOKEN.")
    if "invalid_request" in low:
        return "طلب التوكن ناقص — تحقق من عدم وجود مسافات أو أسطر جديدة في الأسرار."
    return ("سبب Google لم يُصنَّف. تحقق من أن YT_CLIENT_ID وYT_CLIENT_SECRET "
            "وYT_REFRESH_TOKEN من نفس عميل OAuth، وأن شاشة الموافقة منشورة (Production).")


def redact(text: str, *secrets: str) -> str:
    for value in secrets:
        if value and len(value) > 4:
            text = text.replace(value, f"<{len(value)} أحرف محجوبة>")
    return text


def diagnose() -> dict:
    info = {"present": {n: bool((os.environ.get(n) or "").strip()) for n in SECRETS[:3]}}
    try:
        credentials()
        info["token"] = "ok"
    except PublishError as exc:
        info.update({"token": "failed", "step": exc.step, "error": str(exc), "hint": exc.hint})
    except Exception as exc:  # noqa: BLE001
        info.update({"token": "failed", "step": "unknown", "error": str(exc)})
    return info


def upload(video: Path, *, title: str, description="", tags=None, privacy="private",
           category="24", language="ar", made_for_kids=False, progress=None) -> dict:
    video = Path(video)
    if not video.exists():
        raise PublishError(f"لا فيديو في {video}", step="input",
                           hint="مرّر مسار فيديو عبر STUDIO_VIDEO أو شغّل مرحلة edit")
    creds = credentials()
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
        "status": {"privacyStatus": privacy, "selfDeclaredMadeForKids": made_for_kids,
                   "embeddable": True},
    }
    media = MediaFileUpload(str(video), chunksize=8 * 1024 * 1024, resumable=True,
                            mimetype="video/mp4")
    request = yt.videos().insert(part="snippet,status", body=body, media_body=media)
    response, retries = None, 0
    while response is None:
        try:
            status, response = request.next_chunk()
        except Exception as exc:  # noqa: BLE001 — إعادة محاولة الشبكة فقط
            if retries >= 5:
                raise PublishError(f"فشل الرفع: {exc}", step="upload") from exc
            retries += 1
            import time

            time.sleep(2 ** retries)
            continue
        if status and progress:
            progress(status.progress(), "uploading")
    vid = response["id"]
    if progress:
        progress(1.0, "done")
    return {"id": vid, "url": f"https://youtu.be/{vid}", "privacy": privacy,
            "bytes": video.stat().st_size}


def main(argv: list[str] | None = None) -> int:
    import sys

    argv = argv if argv is not None else sys.argv[1:]
    if "--secrets" in argv:
        print(json.dumps(secret_report(), ensure_ascii=False, indent=2))
        return 0
    if "--diagnose" in argv:
        print(json.dumps(diagnose(), ensure_ascii=False, indent=2))
        return 0
    print(__doc__)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
