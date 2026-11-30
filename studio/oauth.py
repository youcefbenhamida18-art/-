"""توليد refresh token لنطاق الرفع فقط — يُشغَّل على جهاز فيه متصفح.

    YT_CLIENT_ID=... YT_CLIENT_SECRET=... python -m studio.oauth --auth

سبب وجوده: التجديد بنطاق لم يُوافق عليه التوكن يعيد `invalid_scope` — وهو ما
رصدته بوابة التشخيص على GitHub. هذا يطلب `youtube.upload` وحده.
"""

from __future__ import annotations

import http.server
import json
import os
import sys
import threading
import urllib.parse
import urllib.request

SCOPE = "https://www.googleapis.com/auth/youtube.upload"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
PORT = 8765
REDIRECT = f"http://localhost:{PORT}/callback"


def authorization_url(client_id: str, *, port: int = PORT) -> str:
    return f"{AUTH_URL}?" + urllib.parse.urlencode({
        "client_id": client_id,
        "redirect_uri": REDIRECT,
        "response_type": "code",
        "scope": SCOPE,
        "access_type": "offline",
        "prompt": "consent",
    })


def exchange(code: str, client_id: str, client_secret: str) -> dict:
    body = urllib.parse.urlencode({
        "code": code,
        "client_id": client_id,
        "client_secret": client_secret,
        "redirect_uri": REDIRECT,
        "grant_type": "authorization_code",
    }).encode()
    req = urllib.request.Request(
        TOKEN_URL, data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read())


class _Handler(http.server.BaseHTTPRequestHandler):
    code: str | None = None
    seen = threading.Event()

    def do_GET(self) -> None:  # noqa: N802
        query = urllib.parse.urlparse(self.path).query
        params = urllib.parse.parse_qs(query)
        _Handler.code = (params.get("code") or [None])[0]
        error = (params.get("error") or [None])[0]
        message = "تم. ارجع إلى الطرفية." if _Handler.code else f"فشل: {error}"
        body = f"<html><body style='font-family:sans-serif'><h2>{message}</h2></body></html>"
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(body.encode("utf-8"))
        _Handler.seen.set()

    def log_message(self, *args) -> None:  # noqa: A003
        pass


def wait_for_code(timeout: float = 300.0) -> str | None:
    server = http.server.HTTPServer(("127.0.0.1", PORT), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        _Handler.seen.wait(timeout)
    finally:
        server.shutdown()
    return _Handler.code


def main(argv: list[str] | None = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    if "--auth" not in argv:
        print(__doc__)
        return 0
    client_id = (os.environ.get("YT_CLIENT_ID") or "").strip()
    client_secret = (os.environ.get("YT_CLIENT_SECRET") or "").strip()
    if not (client_id and client_secret):
        print("اضبط YT_CLIENT_ID و YT_CLIENT_SECRET أولاً.", file=sys.stderr)
        return 2

    print("\nافتح هذا الرابط في المتصفح:\n")
    print(authorization_url(client_id))
    print(f"\nبانتظار التحويل إلى {REDIRECT} ...\n")
    code = wait_for_code()
    if not code:
        print("لم يصل رمز تفويض.", file=sys.stderr)
        return 1

    payload = exchange(code, client_id, client_secret)
    refresh = payload.get("refresh_token")
    if not refresh:
        print("لم يُعد Google refresh_token. أعد المحاولة (prompt=consent مطلوب).",
              file=sys.stderr)
        print(json.dumps({k: v for k, v in payload.items() if k != "refresh_token"}, indent=2))
        return 1

    print("✅ حدّث الـsecret التالي في GitHub:\n")
    print(f"YT_REFRESH_TOKEN = {refresh}\n")
    print("تأكد أن YT_CLIENT_ID و YT_CLIENT_SECRET من نفس عميل OAuth.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
