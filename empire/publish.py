"""رفع إلى يوتيوب بـrefresh token — بلا متصفح ولا إعادة موافقة.

الأسرار (بنفس الأسماء المعتمدة في المستودع):
    YT_CLIENT_ID / YT_CLIENT_SECRET / YT_REFRESH_TOKEN

الرفع من Kaggle يحتاج إنترنت مفعّلاً وجلسة صالحة. أي فشل يُشرح بنصه، لا
«تحقّق من السجل»: نطبع رمز حالة Google ورسالة الخطأ نفسها.
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.parse
import urllib.request
from pathlib import Path

TOKEN_URL = "https://oauth2.googleapis.com/token"
UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos"
YOUTUBE_URL = "https://www.youtube.com/watch?v="
CHUNK = 8 * 1024 * 1024


class PublishError(RuntimeError):
    pass


def _post(url: str, data: dict, *, timeout: float = 60) -> dict:
    body = urllib.parse.urlencode(data).encode()
    req = urllib.request.Request(url, data=body, headers={
        "Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:500]
        raise PublishError(f"Google رفض الطلب ({exc.code}): {detail}") from exc


def access_token() -> str:
    """تبديل refresh token بـaccess token — ويشرح أي رفض بنصه."""
    need = ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN")
    missing = [name for name in need if not os.environ.get(name)]
    if missing:
        raise PublishError("أسرار ناقصة: " + ", ".join(missing))
    payload = {"client_id": os.environ["YT_CLIENT_ID"],
               "client_secret": os.environ["YT_CLIENT_SECRET"],
               "refresh_token": os.environ["YT_REFRESH_TOKEN"],
               "grant_type": "refresh_token"}
    try:
        data = _post(TOKEN_URL, payload)
    except PublishError as exc:
        text = str(exc)
        if "invalid_grant" in text:
            raise PublishError(
                "refresh token مرفوض (invalid_grant): انتهت صلاحيته أو أُلغي. "
                "أعد توليده من OAuth Playground بنفس client id.") from exc
        if "insufficient" in text.lower() or "PERMISSION_DENIED" in text:
            raise PublishError(
                "التوكن لا يحمل صلاحية الرفع (insufficient authentication scopes). "
                "شغّل tools/yt_authorize.py بـSCOPE=upload وضع الناتج في "
                "YT_REFRESH_TOKEN — التوكن الحالي للقراءة فقط.") from exc
        if "invalid_client" in text:
            raise PublishError(
                "client id/secret غير مطابقين للتوكن. تأكد أنهما من نفس التطبيق.") from exc
        raise
    token = data.get("access_token")
    if not token:
        raise PublishError(f"لم يُرجع Google access_token: {data}")
    return token


def channel(token: str) -> dict:
    """القناة التي سيرفع عليها — نتحقق قبل رفع 10 دقائق ثم نفشل."""
    req = urllib.request.Request(
        "https://www.googleapis.com/youtube/v3/channels?part=snippet&mine=true",
        headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            items = json.loads(resp.read()).get("items") or []
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:300]
        raise PublishError(f"تعذّر قراءة القناة ({exc.code}): {detail}") from exc
    return {"title": (items[0]["snippet"]["title"] if items else None),
            "id": (items[0]["id"] if items else None)}


def upload(video: Path, *, title: str, description: str = "", tags=None,
           privacy: str = "public", category: str = "27",
           language: str = "ar", token: str | None = None) -> dict:
    """رفع قابل للاستئناف (resumable) — لا يفقد التقدّم عند انقطاع الشبكة."""
    video = Path(video)
    if not video.exists():
        raise PublishError(f"الملف غير موجود: {video}")
    token = token or access_token()
    t0 = time.time()
    size = video.stat().st_size
    meta = {
        "snippet": {"title": title[:100], "description": description[:4900],
                    "tags": (tags or [])[:30], "categoryId": category,
                    "defaultLanguage": language,
                    "defaultAudioLanguage": language},
        "status": {"privacyStatus": privacy, "selfDeclaredMadeForKids": False},
    }
    start = urllib.request.Request(
        UPLOAD_URL + "?uploadType=resumable&part=snippet,status",
        data=json.dumps(meta).encode(),
        headers={"Authorization": f"Bearer {token}",
                 "Content-Type": "application/json; charset=UTF-8",
                 "X-Upload-Content-Type": "video/mp4",
                 "X-Upload-Content-Length": str(size)})
    try:
        with urllib.request.urlopen(start, timeout=60) as resp:
            session = resp.headers.get("Location")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:500]
        if "quotaExceeded" in detail:
            raise PublishError(
                "حصة يوتيوب اليومية انتهت (quotaExceeded): الرفع يستهلك 1600 وحدة، "
                "والحصة 10,000 — أي 6 رفع/يوم كحد أقصى.") from exc
        raise PublishError(f"تعذّر بدء الرفع ({exc.code}): {detail}") from exc
    if not session:
        raise PublishError("Google لم يُرجع جلسة رفع (Location مفقود)")

    offset = 0
    with open(video, "rb") as fh:
        while offset < size:
            fh.seek(offset)
            chunk = fh.read(CHUNK)
            put = urllib.request.Request(
                session, data=chunk, method="PUT",
                headers={"Content-Length": str(len(chunk)),
                         "Content-Range": f"bytes {offset}-{offset + len(chunk) - 1}/{size}"})
            try:
                with urllib.request.urlopen(put, timeout=600) as resp:
                    body = json.loads(resp.read() or b"{}")
                    if body.get("id"):
                        return {"id": body["id"], "url": YOUTUBE_URL + body["id"],
                                "privacy": privacy,
                                "seconds": round(time.time() - t0, 1)}
            except urllib.error.HTTPError as exc:
                if exc.code in (308, 500, 502, 503, 504):
                    offset = _resume_offset(exc)
                    continue
                detail = exc.read().decode("utf-8", "replace")[:400]
                raise PublishError(f"فشل رفع القطعة ({exc.code}): {detail}") from exc
            offset += len(chunk)
    raise PublishError("انتهى الرفع بلا مُعرّف فيديو")


def _resume_offset(exc) -> int:
    """Google يقول من أي بايت نكمل — لا نبدأ من الصفر."""
    header = exc.headers.get("Range") if exc.headers else None
    if header:
        match = re.search(r"bytes=0-(\d+)", header)
        if match:
            return int(match.group(1)) + 1
    return 0


def check() -> dict:
    """فحص سريع: توكن + قناة. تُستخدم في المرحلة اليومية قبل الإنتاج."""
    try:
        token = access_token()
        info = channel(token)
        return {"ok": True, **info}
    except PublishError as exc:
        return {"ok": False, "error": str(exc)[:500]}
    except Exception as exc:  # noqa: BLE001
        # أي استثناء غير متوقّع كان يترك ملف الفحص فارغاً فيبدو الغموض كأنه نجاح
        return {"ok": False,
                "error": f"{type(exc).__name__}: {exc}"[:500]}


if __name__ == "__main__":
    print(json.dumps(check(), ensure_ascii=False, indent=2))
