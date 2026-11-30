"""هل اعتماد Kaggle صالح؟ (يعمل داخل GitHub Action فقط، لا يُطبع السر)"""
import base64, json, os, urllib.error, urllib.request

user = os.environ.get("KAGGLE_USERNAME", "")
key = os.environ.get("KAGGLE_API_TOKEN", "")
print(json.dumps({"user_present": bool(user), "key_present": bool(key),
                  "user_len": len(user), "key_len": len(key),
                  "key_prefix": key[:4]}, ensure_ascii=False))
if not (user and key):
    print("::error title=Kaggle::السر غائب — KAGGLE_USERNAME أو KAGGLE_API_TOKEN غير مضبوط")
    raise SystemExit(0)

auth = "Basic " + base64.b64encode(f"{user}:{key}".encode()).decode()
req = urllib.request.Request("https://www.kaggle.com/api/v1/kernels/list?pageSize=1",
                             headers={"Authorization": auth})
try:
    with urllib.request.urlopen(req, timeout=30) as r:
        print("HTTP", r.status, "اعتماد صالح")
except urllib.error.HTTPError as e:
    body = e.read(200).decode(errors="replace")
    print("HTTPError", e.code, body)
    if e.code == 401:
        print("::error title=Kaggle::زوج اسم المستخدم/المفتاح مرفوض (401) — أعد توليد المفتاح")
except Exception as e:  # noqa: BLE001
    print("خطأ شبكة:", type(e).__name__, e)
