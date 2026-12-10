"""سيرفر حالة محلي: تعرض فيه تقدّم الرندر مباشرة من Kaggle.

لماذا: أنت في الجزائر وأنا في بيئة محجوبة. `kaggle kernels status` يعطي
سطراً واحداً كل دقيقة، لكن `kaggle kernels output` لا يعمل قبل النهاية.
فهذا السيرفر يعرض:
    • حالة النواة الحالية + الزمن المنقضي.
    • آخر سطور السجل التي التقطها الـworkflow (إن كانت منشورة في Issue).
    • الفيديو النهائي فور نزوله إلى outputs/.

التشغيل: python -m product.status_server --port 8000
ثم افتح المعاينة. لا يحتاج أي اعتماد للعرض (يقرأ ملفات فقط).
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "outputs" / "status.json"


def kaggle_status() -> dict:
    user = os.environ.get("KAGGLE_USERNAME", "")
    slug = os.environ.get("KERNEL_SLUG", "product-ad-render")
    if not user:
        return {"state": "غير مضبوط", "detail": "KAGGLE_USERNAME غائب"}
    try:
        out = subprocess.run(
            ["kaggle", "kernels", "status", f"{user}/{slug}"],
            capture_output=True, text=True, timeout=45).stdout.strip()
        return {"state": out.splitlines()[-1] if out else "؟", "raw": out}
    except Exception as exc:                              # noqa: BLE001
        return {"state": "خطأ", "detail": f"{type(exc).__name__}: {exc}"}


def snapshot() -> dict:
    data: dict = {"time": time.strftime("%H:%M:%S"), "kaggle": kaggle_status(),
                  "video": None, "artifacts": []}
    for rel in ("outputs/product_ad_30s.mp4", "outputs/voice.mp3",
                "products/brief.json", "outputs/edit_report.json"):
        p = ROOT / rel
        if p.exists():
            data["artifacts"].append({"path": rel,
                                      "kb": round(p.stat().st_size / 1024, 1)})
    vid = ROOT / "outputs/product_ad_30s.mp4"
    if vid.exists():
        data["video"] = {"path": "/video.mp4",
                         "mb": round(vid.stat().st_size / 1e6, 2)}
    if STATE.exists():
        data["last_run"] = json.loads(STATE.read_text("utf-8"))
    return data


PAGE = """<!doctype html><html lang="ar" dir="rtl"><meta charset="utf-8">
<title>حالة إعلان المنتج</title>
<style>
:root{color-scheme:dark}
body{margin:0;font:16px/1.6 system-ui,"Segoe UI",sans-serif;background:#0b0f17;color:#e8edf6}
main{max-width:900px;margin:0 auto;padding:32px 20px}
h1{font-size:24px;margin:0 0 4px}
.card{background:#131a25;border:1px solid #223047;border-radius:14px;padding:18px;margin:16px 0}
.mono{font-family:ui-monospace,Menlo,monospace;font-size:13px;white-space:pre-wrap;word-break:break-word}
.pill{display:inline-block;padding:3px 10px;border-radius:999px;background:#1c2a3f;font-size:13px}
video{width:100%;border-radius:12px;background:#000}
a{color:#7cc4ff}
.muted{color:#8fa0b8}
</style>
<main>
<h1>إعلان المنتج — 30 ثانية</h1>
<p class="muted">تحديث تلقائي كل 15 ثانية. لا شيء هنا يُخمَّن: كل القيم من الملفات الحقيقية.</p>
<div class="card"><span class="pill" id="time">…</span>
<div class="mono" id="state" style="margin-top:10px">…</div></div>
<div class="card" id="videobox" style="display:none">
  <div style="margin-bottom:8px">الفيديو النهائي</div>
  <video id="v" controls playsinline src="/video.mp4"></video>
</div>
<div class="card"><div style="margin-bottom:8px">الملفات</div>
<div class="mono" id="files">…</div></div>
<script>
async function tick(){
  try{
    const r = await fetch('/status.json',{cache:'no-store'});
    const d = await r.json();
    document.getElementById('time').textContent = 'آخر تحديث ' + d.time;
    document.getElementById('state').textContent =
      'Kaggle: ' + (d.kaggle.state||'؟') + (d.kaggle.detail? '\\n'+d.kaggle.detail : '');
    document.getElementById('files').textContent =
      (d.artifacts||[]).map(a=>a.path+'  —  '+a.kb+' KB').join('\\n') || 'لا ملفات بعد';
    if(d.video){
      document.getElementById('videobox').style.display='block';
      const v=document.getElementById('v');
      if(!v.src) v.src=d.video.path;
    }
  }catch(e){ document.getElementById('state').textContent='تعذّر قراءة الحالة: '+e; }
}
tick(); setInterval(tick, 15000);
</script></main></html>"""


class Handler(BaseHTTPRequestHandler):
    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:                             # noqa: N802
        if self.path.startswith("/status.json"):
            self._send(200, json.dumps(snapshot(), ensure_ascii=False).encode(),
                       "application/json; charset=utf-8")
        elif self.path.startswith("/video.mp4"):
            vid = ROOT / "outputs/product_ad_30s.mp4"
            if not vid.exists():
                self._send(404, b"no video yet", "text/plain")
                return
            data = vid.read_bytes()
            rng = self.headers.get("Range")
            if rng and rng.startswith("bytes="):
                start_s, _, end_s = rng[6:].partition("-")
                start = int(start_s or 0)
                end = int(end_s) if end_s else len(data) - 1
                chunk = data[start:end + 1]
                self.send_response(206)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Content-Range",
                                 f"bytes {start}-{end}/{len(data)}")
                self.send_header("Content-Length", str(len(chunk)))
                self.send_header("Accept-Ranges", "bytes")
                self.end_headers()
                self.wfile.write(chunk)
                return
            self._send(200, data, "video/mp4")
        else:
            self._send(200, PAGE.encode(), "text/html; charset=utf-8")

    def log_message(self, *args) -> None:
        pass


def main() -> int:
    import argparse  # noqa: PLC0415

    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", 8000)))
    ap.add_argument("--host", default="0.0.0.0")
    a = ap.parse_args()
    srv = ThreadingHTTPServer((a.host, a.port), Handler)
    print(f"http://{a.host}:{a.port}", flush=True)
    srv.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
