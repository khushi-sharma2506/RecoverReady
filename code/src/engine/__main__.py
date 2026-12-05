"""Run the engine from the command line (from the code/ folder).

    python -m src.engine --scenario SCN001                      # whole scenario, SimulationResult JSON
    python -m src.engine --scenario SCN001 --workload WL003 --out plan.json
    python -m src.reporting --plan-file plan.json --output-dir ../artifacts/reports

With --workload the output is that workload's plan in the shape src.reporting reads.
"""
import argparse
import json
import sys
from pathlib import Path

from src.models import SimulationRequest

from .dataset import load_dataset
from .report_plan import report_plan
from .simulate import run_engine

parser = argparse.ArgumentParser(prog="python -m src.engine", description="RecoverReady simulation (no real restores)")
parser.add_argument("--scenario", required=True, help="scenario_id from scenarios.json")
parser.add_argument("--workload", help="print one workload's report plan instead of the whole result")
parser.add_argument("--flag", action="append", default=[], help="condition flag such as target_down:<target_id> (repeatable)")
parser.add_argument("--target", help="limit recovery to this target_id")
parser.add_argument("--bandwidth", type=int, help="bandwidth override in Mbps")
parser.add_argument("--slots", type=int, help="concurrent recoveries override")
parser.add_argument("--seed", type=int, default=42)
parser.add_argument("--data", help="data.zip or data folder (default: APP_DATA_DIR or docs/Data and FAQs/data.zip)")
parser.add_argument("--out", help="write JSON here instead of stdout")
args = parser.parse_args()

dataset = load_dataset(args.data)
scenario = dataset.scenarios.get(args.scenario)
if scenario is None:
    sys.exit(f"error: Unknown scenario '{args.scenario}'")
# Run the whole scenario so the workload competes for slots and bandwidth as it would in the incident.
workloads = list(scenario.affected_workloads)
if args.workload and args.workload not in workloads:
    workloads.append(args.workload)
request = SimulationRequest(
    scenario_id=args.scenario,
    workload_ids=workloads,
    target_id=args.target,
    bandwidth_mbps_override=args.bandwidth,
    concurrency_override=args.slots,
    condition_flags=args.flag,
    seed=args.seed,
)
try:
    run = run_engine(dataset, request)
except ValueError as exc:
    sys.exit(f"error: {exc}")
payload = report_plan(run, args.workload) if args.workload else run.to_result().model_dump(mode="json")
text = json.dumps(payload, indent=2, default=str)
if args.out:
    Path(args.out).write_text(text, encoding="utf-8")
    print(f"Wrote {args.out}")
else:
    print(text)
