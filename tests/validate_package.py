import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
required = [
    ROOT / ".agents/plugins/marketplace.json",
    ROOT / "plugins/offline-compute-node/.codex-plugin/plugin.json",
    ROOT / "plugins/offline-compute-node/skills/offline-compute-node/SKILL.md",
    ROOT / "plugins/offline-compute-node/skills/offline-compute-node/scripts/offline_compute_node.py",
]
for path in required:
    if not path.exists():
        raise SystemExit(f"missing required file: {path}")

for path in [
    ROOT / ".agents/plugins/marketplace.json",
    ROOT / "plugins/offline-compute-node/.codex-plugin/plugin.json",
    ROOT / "plugins/offline-compute-node/skills/offline-compute-node/assets/server.example.json",
    ROOT / "plugins/offline-compute-node/skills/offline-compute-node/assets/job.example.json",
]:
    json.loads(path.read_text(encoding="utf-8"))

skill = (ROOT / "plugins/offline-compute-node/skills/offline-compute-node/SKILL.md").read_text(encoding="utf-8")
if not skill.startswith("---\n") or "name: offline-compute-node" not in skill or "description:" not in skill:
    raise SystemExit("invalid SKILL.md frontmatter")

print("package validation passed")
