"""CLI: python -m src.sandbox.generate --profile small --total-gb 1 --output-dir ..."""

import argparse
import json

from .generator import generate_synthetic_dataset, verify_synthetic_dataset


parser = argparse.ArgumentParser(description="Generate approved-size synthetic recovery exercise data")
parser.add_argument("--profile", choices=["small", "medium"], required=True)
parser.add_argument("--total-gb", type=int, required=True)
parser.add_argument("--seed", type=int, default=42)
parser.add_argument("--output-dir", required=True)
args = parser.parse_args()
limits = {"small": range(1, 6), "medium": range(20, 51)}
if args.total_gb not in limits[args.profile]:
    parser.error("small requires 1-5 GB; medium requires 20-50 GB")
manifest = generate_synthetic_dataset(args.output_dir, total_mb=args.total_gb * 1024, seed=args.seed)
verification = verify_synthetic_dataset(args.output_dir)
print(json.dumps({"manifest": manifest, "verification": verification}, indent=2))
