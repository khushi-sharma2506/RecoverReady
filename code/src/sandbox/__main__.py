import argparse
import json

from . import run_controlled_restores


parser = argparse.ArgumentParser(description="Run two isolated synthetic recovery proofs")
parser.add_argument("--output-dir", help="Optional directory for retained evidence JSON")
args = parser.parse_args()
result = run_controlled_restores(args.output_dir)
print(json.dumps(result, indent=2))
raise SystemExit(0 if result["all_passed"] else 1)
