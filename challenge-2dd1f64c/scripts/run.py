#!/usr/bin/env python3
"""Runnable Skill entrypoint.

Opening move (never skipped): read the runtime contract and write a
contract-complete `/app/output/result.json` *before* any screening work, so the
deliverable exists early and always stays parseable. Then run the real
screening/dedup/ranking engine and rewrite the file with the full result.

Local dry-run (no platform):
    python3 scripts/run.py --case /path/case.json --out /tmp/out/result.json
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any, Dict

sys.path.insert(0, str(Path(__file__).resolve().parent))
from contract_parse import resolve_case  # noqa: E402
from screen_rank import build_result  # noqa: E402


def build_skeleton(case: Dict[str, Any]) -> Dict[str, Any]:
    """First-pass file: contract-complete shells, no fabricated results."""
    info = resolve_case(case)
    case_id = case.get("case_id")
    result: Dict[str, Any] = {field: "unknown" for field in info["fields"]}
    result["case_id"] = case_id if case_id is not None else "input_error"
    result["status"] = "partial" if info["shape"] != "missing" else "input_error"
    result["sources"] = []
    result["uncertainty"] = list(info["warnings"]) or ["screening not run yet"]
    result["changes"] = [{
        "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "change": "wrote contract-complete result.json skeleton before screening",
        "contract_shape": info["shape"],
        "field_count": info["field_count"],
    }]
    result["_contract"] = info
    return result


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", default="/input/case.json")
    ap.add_argument("--out", default="/app/output/result.json")
    args = ap.parse_args()

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    try:
        with open(args.case, "r", encoding="utf-8") as fh:
            case = json.load(fh)
    except Exception as exc:
        fallback = {"case_id": "input_error", "status": "input_error",
                    "sources": [], "uncertainty": [f"{type(exc).__name__}: {exc}"],
                    "changes": [{"change": "input_error fallback written"}]}
        out_path.write_text(json.dumps(fallback, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"out": str(out_path), "case_id": "input_error",
                          "status": "input_error"}, ensure_ascii=False))
        return 0

    # 1) skeleton first, so the contract is satisfied from the first step
    out_path.write_text(json.dumps(build_skeleton(case), ensure_ascii=False, indent=2),
                        encoding="utf-8")
    # 2) real work
    try:
        result = build_result(case)
    except Exception as exc:
        result = build_skeleton(case)
        result["status"] = "partial_engine_error"
        result["uncertainty"] = list(result.get("uncertainty", [])) + [
            f"engine error: {type(exc).__name__}: {exc}"]
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"out": str(out_path), "case_id": result.get("case_id"),
                      "status": result.get("status")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
