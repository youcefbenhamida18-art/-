"""Run a Blender build with full tracebacks — for first-time setup debugging.

    blender -b -P studio/blender/aniforge_build_debug.py -- \
        --project data/projects/demo --out data/projects/demo/blender

Differences from build_scene.py: never swallows exceptions per shot, prints the
Blender/Python versions and the failing line, and exits non-zero on error so CI
can catch it.
"""
import os
import sys
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

if __name__ == "__main__":
    try:
        import bpy

        print(f"[debug] Blender {bpy.app.version_string} · Python {sys.version.split()[0]}")
        import build_scene

        build_scene._DEBUG_STRICT = True
        build_scene.main()
        print("[debug] build completed without exceptions")
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        sys.exit(1)
