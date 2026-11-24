"""CLI:  python main.py [--data data] [--out output] [--today 2026-11-23] [--no-faults] [--quiet]"""
import argparse
from pathlib import Path

from duco.agent import DuCOAgent
from duco.mock_data import generate_all


def main():
    ap = argparse.ArgumentParser(description="DuCO-Agent - dual-coverage coordination-of-benefits agent")
    ap.add_argument("--data", default="data", help="folder with the 4 input files (generated if missing)")
    ap.add_argument("--out", default="output")
    ap.add_argument("--today", default="2026-11-23", help="'today' for deadline maths (ISO date)")
    ap.add_argument("--no-faults", action="store_true", help="disable the simulated insurer API timeout")
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args()
    data = Path(a.data)
    if not all((data / f).exists() for f in ("priya_pt_invoice.png", "aarav_mri_report.pdf", "surgeon_estimate.jpg", "user_query.txt")):
        generate_all(data)
        print(f"(generated mock inputs in {data}/)")
    agent = DuCOAgent(data, a.out, today=a.today, inject_faults=not a.no_faults, verbose=not a.quiet)
    state = agent.run()
    if "outputs" in state.facts:
        best = state.facts["optimization"]["best"]
        print(f"\nDone. Out-of-pocket estimate: {best.total_oop}  |  files in {a.out}/")
    else:
        raise SystemExit("Agent did not finish - see trace above")


if __name__ == "__main__":
    main()
