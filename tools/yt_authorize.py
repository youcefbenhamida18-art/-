"""توليد YT_REFRESH_TOKEN صالح للرفع — بصلاحيات الرفع لا القراءة فقط.

لماذا هذا الملف: التوكن الحالي يعمل (Google يقبله) لكنه لا يحمل صلاحية
upload، فردّ يوتيوب:
    403 "Request had insufficient authentication scopes."
أي أن القناة تُقرأ بصلاحية واحدة، والرفع يحتاج أخرى. لا حلّ إلا إعادة
الموافقة مرة واحدة بـscope الرفع.

الاستخدام (على جهازك، لا في الـCI):
    export YT_CLIENT_ID=...      YT_CLIENT_SECRET=...
    python tools/yt_authorize.py

سيطبع رابطاً تفتحه، توافق، ثم تلصق رمزاً واحداً. الناتج: refresh token
تضعه في GitHub → Settings → Secrets → YT_REFRESH_TOKEN.

الصلاحيات المطلوبة (اختر واحدة):
    SCOPE=upload  → youtube.upload فقط (الأقل صلاحية، يكفي للنشر)
    SCOPE=full    → youtube + youtube.upload (لقراءة القناة أيضاً)
"""

from __future__ import annotations

import json
import os
import sys
import urllib.parse
import urllib.request

AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN = "https://oauth2.googleapis.com/token"
REDIRECT = "urn:ietf:wg:oauth:2.0:oob"

SCOPES = {
    "upload": ["https://www.googleapis.com/auth/youtube.upload"],
    "full": ["https://www.googleapis.com/auth/youtube",
             "https://www.googleapis.com/auth/youtube.upload"],
}


def main() -> int:
    scope_key = os.environ.get("SCOPE", "upload").strip().lower()
    if scope_key not in SCOPES:
        print(f"SCOPE غير معروف: {scope_key} (المتاح: {', '.join(SCOPES)})")
        return 2
    client_id = os.environ.get("YT_CLIENT_ID", "").strip()
    client_secret = os.environ.get("YT_CLIENT_SECRET", "").strip()
    if not (client_id and client_secret):
        print("صدّر YT_CLIENT_ID و YT_CLIENT_SECRET أولاً (من Google Cloud Console).")
        return 2

    url = AUTH + "?" + urllib.parse.urlencode({
        "client_id": client_id,
        "redirect_uri": REDIRECT,
        "response_type": "code",
        "scope": " ".join(SCOPES[scope_key]),
        "access_type": "offline",     # بلا هذا لا يصل refresh_token
        "prompt": "consent",          # يجبر Google على إرجاع refresh_token جديد
    })
    print("\n1) افتح الرابط وسجّل الدخول بالقناة الصحيحة:\n")
    print(url)
    print("\n2) انسخ الرمز الذي يعرضه Google والصقه هنا:\n")
    code = sys.stdin.readline().strip()
    if not code:
        print("لم يُلصق رمز.")
        return 2

    body = urllib.parse.urlencode({
        "code": code,
        "client_id": client_id,
        "client_secret": client_secret,
        "redirect_uri": REDIRECT,
        "grant_type": "authorization_code",
    }).encode()
    req = urllib.request.Request(TOKEN, data=body, headers={
        "Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        print("رفض Google:", exc.code, exc.read().decode("utf-8", "replace")[:400])
        return 1

    refresh = data.get("refresh_token")
    if not refresh:
        print("لم يُرجع Google refresh_token. أعد المحاولة مع prompt=consent.")
        print(json.dumps({k: v for k, v in data.items() if k != "refresh_token"}))
        return 1

    print("\n✅ نجح. ضع هذه القيمة في GitHub → Settings → Secrets → YT_REFRESH_TOKEN:\n")
    print(refresh)
    print("\n(الصلاحيات:", " ".join(SCOPES[scope_key]), ")")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
