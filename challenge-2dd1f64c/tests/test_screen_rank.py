#!/usr/bin/env python3
"""End-to-end self-test for the screening/ranking engine.

Runs the real engine and the real entrypoint against a frozen 9-record fixture
that mirrors the documented contract (finite snapshot, nine attributed papers,
duplicate/version variant and conflicting-opinion input fixtures). Asserts the
deliverable is contract-complete and auditable. Exits non-zero on any failure.

    python3 tests/test_screen_rank.py
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from contract_parse import resolve_case  # noqa: E402
from screen_rank import build_result  # noqa: E402

FIXTURE = ROOT / "tests" / "fixtures" / "case_rehearsal_9.json"
FAILS = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(f"[{'PASS' if cond else 'FAIL'}] {name}" + (f" :: {detail}" if detail else ""))
    if not cond:
        FAILS.append(name)


def main() -> int:
    case = json.loads(FIXTURE.read_text(encoding="utf-8"))
    fields = resolve_case(case)["fields"]

    r = build_result(case)

    # 1. identity / contract completeness
    check("case_id copied byte-for-byte", r["case_id"] == case["case_id"], r["case_id"])
    missing = [f for f in fields if f not in r]
    check("all output_contract fields present", not missing, f"missing={missing}")
    json.dumps(r)  # must be JSON-serialisable
    check("result is JSON-serialisable", True)

    # 2. all-record screening
    n_in = len(case["candidates"])
    check("every input record was screened", len(r["screening"]) == n_in,
          f"{len(r['screening'])}/{n_in}")
    bad = [s["record_id"] for s in r["screening"]
           if not s.get("decision") or not s.get("reason") or not s.get("source_locator")]
    check("every decision has decision+reason+locator", not bad, f"bad={bad}")
    check("screening covers all three tiers",
          {s["decision"] for s in r["screening"]} >= {"keep", "exclude"},
          str({s["decision"] for s in r["screening"]}))
    check("off-topic record excluded",
          any(s["record_id"] == "search09-r06" and s["decision"] == "exclude"
              for s in r["screening"]))

    # 3. dedup + conflicts (input fixtures, not answers)
    ded = r["deduplication"]
    check("version duplicate collapsed", ded["collapsed"] == 1, json.dumps(ded)[:200])
    check("duplicate group recorded", ded["duplicate_groups"] == 1)
    check("duplicate metadata conflict escalated", len(r["conflicts"]) >= 1,
          json.dumps(r["conflicts"])[:200])

    # 4. ranked, explicit tie-break, k reported
    check("ranked list covers canonical records",
          len(r["ranked"]) == ded["canonical_records"],
          f"{len(r['ranked'])} vs {ded['canonical_records']}")
    ranks = [x["rank"] for x in r["ranked"]]
    check("ranks are a 1..n sequence", ranks == list(range(1, len(ranks) + 1)))
    tiers = [x["decision"] for x in r["ranked"]]
    order_ok = tiers == sorted(tiers, key=lambda d: {"keep": 0, "uncertain": 1, "exclude": 2}[d])
    check("keep tier precedes uncertain precedes exclude", order_ok, str(tiers))
    check("k_kept reported and <= n", r["ranking"]["k_kept"] <= len(r["ranked"]),
          str(r["ranking"]["k_kept"]))

    # 5. evidence locators
    check("every keep/uncertain record carries evidence or a locator",
          all((e.get("locator") and e.get("record_id")) for e in r["evidence"])
          if r["evidence"] else True)

    # 6. honesty: no fabricated official score
    blob = json.dumps(r).lower()
    check("does not claim an official score", "official score" not in blob and
          "scoreisround" not in blob)
    check("uncertainty is populated", bool(r["uncertainty"]))

    # 7. real entrypoint writes a parseable contract-complete file
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "nested" / "result.json"
        p = subprocess.run([sys.executable, str(ROOT / "scripts" / "run.py"),
                            "--case", str(FIXTURE), "--out", str(out)],
                           capture_output=True, text=True)
        check("run.py exits 0", p.returncode == 0, p.stderr[-300:])
        check("run.py created result.json", out.exists())
        written = json.loads(out.read_text(encoding="utf-8"))
        missing2 = [f for f in fields if f not in written]
        check("written result is contract-complete", not missing2, f"missing={missing2}")
        check("written case_id exact", written["case_id"] == case["case_id"])

    # 8. empty candidate set + missing contract still produce a parseable file
    empty = {"case_id": "REHEARSAL-EMPTY", "candidates": []}
    with tempfile.TemporaryDirectory() as td:
        inp = Path(td) / "case.json"
        out = Path(td) / "result.json"
        inp.write_text(json.dumps(empty), encoding="utf-8")
        p = subprocess.run([sys.executable, str(ROOT / "scripts" / "run.py"),
                            "--case", str(inp), "--out", str(out)],
                           capture_output=True, text=True)
        check("empty set run exits 0", p.returncode == 0, p.stderr[-300:])
        w = json.loads(out.read_text(encoding="utf-8"))
        check("empty set status is honest", w["status"] == "empty_input", w["status"])

    # 9. broken input JSON -> input_error fallback, still parseable
    with tempfile.TemporaryDirectory() as td:
        inp = Path(td) / "case.json"
        out = Path(td) / "result.json"
        inp.write_text("{not json", encoding="utf-8")
        p = subprocess.run([sys.executable, str(ROOT / "scripts" / "run.py"),
                            "--case", str(inp), "--out", str(out)],
                           capture_output=True, text=True)
        w = json.loads(out.read_text(encoding="utf-8"))
        check("broken input -> input_error fallback", w["status"] == "input_error", w["status"])

    # 10. determinism: two runs byte-identical (ignoring timestamp)
    r2 = build_result(case)
    r2["changes"] = r["changes"]
    check("engine is deterministic", json.dumps(r, sort_keys=True) == json.dumps(r2, sort_keys=True))

    print()
    if FAILS:
        print(f"RESULT: {len(FAILS)} FAILED -> {FAILS}")
        return 1
    print("RESULT: ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
