#!/usr/bin/env bash
set -euo pipefail

mkdir -p outputs checkpoints

if [[ "${1:-}" == "--resume" && -f checkpoints/step1.done ]]; then
  printf 'checkpoint already present; continuing\n'
else
  printf 'running step 1\n'
  date -u +%Y-%m-%dT%H:%M:%SZ > checkpoints/step1.done
fi

python3 - <<'PY'
import json
from datetime import datetime, timezone
from pathlib import Path

payload = {
    "status": "ok",
    "completed_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
}
Path("outputs/summary.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
PY
