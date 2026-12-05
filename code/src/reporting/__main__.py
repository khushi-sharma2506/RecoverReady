"""Generate reviewable technical and management report files."""

import argparse
import json
from pathlib import Path

from ..sandbox import run_controlled_restores

from . import generate_reports


parser = argparse.ArgumentParser(description="Generate synthetic recovery reports")
parser.add_argument("--plan-file", required=True, help="JSON plan produced by the shared simulation engine")
parser.add_argument("--evidence-file", help="Optional controlled_restores.json; runs restores if omitted")
parser.add_argument("--output-dir", required=True)
args = parser.parse_args()

plan = json.loads(Path(args.plan_file).read_text(encoding="utf-8"))
evidence = (json.loads(Path(args.evidence_file).read_text(encoding="utf-8"))
            if args.evidence_file else run_controlled_restores())
reports = generate_reports(plan, evidence)
output = Path(args.output_dir)
output.mkdir(parents=True, exist_ok=True)
for name, value in reports.items():
    suffix = name.rsplit("_", 1)[1]
    extension = "md" if suffix == "markdown" else suffix
    path = output / f"{name.rsplit('_', 1)[0]}.{extension}"
    path.write_text(json.dumps(value, indent=2) if suffix == "json" else value, encoding="utf-8")
print(f"Wrote six reports to {output}")
