"""One command: send the episode's shots to Kaggle's T4s and bring frames back.

    python scripts/kaggle_go.py                       # all shots of snow-moon-demo
    python scripts/kaggle_go.py --shots SH003 SH004   # just a couple
    python scripts/kaggle_go.py --check               # credentials/CLI diagnosis only

It prints a live transcript of every Kaggle step (dataset → kernel → render log →
download) and never pretends: if a step fails you get the exact reason and the
CLI output, not a green check.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def load_dotenv() -> list[str]:
    """Load .env (KEY=VALUE, # comments) so KAGGLE_* land in os.environ."""
    path = ROOT / ".env"
    loaded = []
    if not path.exists():
        return loaded
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value
            loaded.append(key)
    return loaded


def mask(value: str | None) -> str:
    if not value:
        return "—"
    return value[:3] + "*" * max(0, len(value) - 5) + value[-2:] if len(value) > 6 else "***"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("project", nargs="?", default="snow-moon-demo")
    ap.add_argument("--shots", nargs="*", help="shot codes (SH003 …)")
    ap.add_argument("--frames", type=int, default=24, help="frames per shot on Kaggle (short = cheap)")
    ap.add_argument("--resolution", default="1280x720")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--push-kernel-only", action="store_true")
    args = ap.parse_args(argv)

    loaded = load_dotenv()
    from studio.integrations import kaggle_run

    facts = kaggle_run.creds_present()
    print("=" * 62)
    print("Kaggle readiness")
    print("=" * 62)
    print(f"  .env loaded ......... {', '.join(loaded) if loaded else 'no .env (or already set)'}")
    print(f"  KAGGLE_USERNAME ..... {facts['username'] or 'MISSING'}")
    print(f"  KAGGLE_KEY .......... {mask(os.environ.get('KAGGLE_KEY'))}")
    print(f"  kaggle.json ......... {'present' if facts['file'] else 'absent'}")
    print(f"  kaggle CLI .......... {facts['cli'] or 'will be installed'}")
    if not (facts["env"] or facts["file"]):
        print("\n✗ لا توجد بيانات اعتماد. أضف إلى .env :")
        print("    KAGGLE_USERNAME=اسم_المستخدم")
        print("    KAGGLE_KEY=المفتاح")
        print("  (Kaggle → Account → Create New API Token)")
        return 2

    cli = kaggle_run.ensure_cli()
    print(f"  CLI ready ........... {cli}")
    if args.check:
        status = kaggle_run._run(["kernels", "list", "--mine", "-p", "1"], timeout=120)
        print(f"  API auth ............ {'OK' if status['ok'] else 'FAILED'}")
        if not status["ok"]:
            print((status["stderr"] or status["stdout"])[-600:])
        return 0 if status["ok"] else 1

    shot_ids = None
    if args.shots:
        from studio.core.store import STORE

        project = STORE.load(args.project)
        shot_ids = [STORE.find_shot(project, next(s["id"] for s in project["shots"] if s["code"] == c))["id"]
                    for c in args.shots]

    w, h = (int(x) for x in args.resolution.lower().split("x"))
    t0 = time.time()

    def on_event(ev: dict) -> None:
        step = ev.get("step")
        stamp = f"{time.time() - t0:7.1f}s"
        if step == "export":
            print(f"[{stamp}] export   {ev['shots']} shots · {ev['frames']} frames · {ev['resolution']}")
        elif step == "dataset":
            print(f"[{stamp}] dataset  {'ok' if ev['ok'] else 'FAILED'} {ev.get('dataset')}")
            if not ev["ok"]:
                print("          " + (ev.get("log") or "").replace("\n", "\n          "))
        elif step == "kernel":
            print(f"[{stamp}] kernel   {'pushed' if ev['ok'] else 'FAILED'} {ev.get('kernel')}")
            if not ev["ok"]:
                print("          " + (ev.get("log") or "").replace("\n", "\n          "))
        elif step == "watching":
            print(f"[{stamp}] status   {ev['status']}")
        elif step == "finished":
            print(f"[{stamp}] finished {ev['status']} after {ev['elapsed_s']}s")
        elif step == "download":
            print(f"[{stamp}] download {ev['count']} files → {ev['dest']}")
            for f in ev.get("sample", [])[:8]:
                print(f"          · {f}")

    if args.push_kernel_only:
        exp = kaggle_run.export_shots(args.project, shot_ids, resolution=[w, h], max_frames=args.frames)
        print(json.dumps(exp, ensure_ascii=False, indent=2)[:1500])
        ds = kaggle_run.push_dataset_version(args.project)
        print("dataset:", ds["ok"], ds.get("dataset"))
        push = kaggle_run.push_kernel(args.project, dataset=ds["dataset"])
        print("kernel:", push["ok"], push.get("kernel"))
        print((push.get("stdout") or push.get("stderr") or "")[-800:])
        return 0 if push["ok"] else 1

    result = kaggle_run.run_pipeline(args.project, shot_ids=shot_ids, resolution=[w, h],
                                     max_frames=args.frames, on_event=on_event)
    print("-" * 62)
    print(f"result: ok={result.get('ok')} kernel={result.get('kernel')} dataset={result.get('dataset')}")
    if not result.get("ok"):
        print(f"failed at step: {result.get('step')} · {result.get('reason', '')}")
        detail = result.get("detail")
        if detail:
            print((detail.get("stdout") or detail.get("stderr") or "")[-800:])
        return 1
    print(f"outputs in: {result['outputs']['dest']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
