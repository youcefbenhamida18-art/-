#!/usr/bin/env bash
# Package the rendered demo into docs/demo/ so it ships with the repo.
set -euo pipefail
cd "$(dirname "$0")/.."
SLUG=${1:-snow-moon-demo}
mkdir -p docs/demo
if [ -f "data/projects/$SLUG/renders/episode.mp4" ]; then
  cp "data/projects/$SLUG/renders/episode.mp4" docs/demo/episode.mp4
fi
# storyboard contact sheet from shot posters
.venv/bin/python - <<PY
import sys, glob
sys.path.insert(0, '.')
from pathlib import Path
from studio.pipeline.edit import make_contact_sheet
clips = sorted(Path('data/projects/$SLUG/renders').glob('SH*/shot_final.mp4'))
if clips:
    out = make_contact_sheet(clips, Path('docs/demo/storyboard.png'), cols=4)
    print('storyboard →', out)
PY
ls -la docs/demo/
