"""AniForge 3D Studio — a self-hosted 3D anime production studio.

The package is organised in four layers:

* ``studio.core``         — project store, shot/task data model, LLM-free planning engine.
* ``studio.integrations`` — honest wrappers around the real open-source projects
                            (Index-AniSora, Goo Engine, Blender, LivePortrait,
                            LatentSync, Piper, Kitsu, ...). Every wrapper reports
                            ``available`` and falls back to a deterministic
                            local implementation so the studio always runs.
* ``studio.pipeline``     — the renderers (preview cinematics + Blender job builder)
                            and the ffmpeg assembly/encode stage.
* ``studio.blender``      — Blender-side assets: the advanced scene builder script,
                            the Goo Engine toon shader node group and the add-on.
"""

__version__ = "1.0.0"
