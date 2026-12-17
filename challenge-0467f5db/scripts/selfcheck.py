#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selfcheck.py -- independent verifier for one coverage_analysis.py run.

Recomputes every headline number from result.json (and from the case file when
given) and fails loudly on mismatch. Exit 0 = all checks pass.

Usage:
    python3 selfcheck.py --result /app/output/result.json [--case /input/case.json]
"""
import argparse
import json
import os
import re
import sys
from collections import Counter

CANONICAL = ["case_id", "status", "reference_set", "retrieved", "coverage",
             "gaps", "supplementary_search", "coverage_matrix", "evidence",
             "uncertainty"]
GAP_REASONS = {
    "record_unusable", "source_not_indexed", "time_window_truncation",
    "identifier_anomaly", "field_limitation", "term_variant_miss",
    "source_or_log_incompleteness",
}
STATUSES = {
    "strict_hit", "fuzzy_hit_needs_adjudication", "missed", "record_unusable",
    "not_evaluated_retrieval_set_missing",
}


def fail(msg, errors):
    errors.append(msg)


def _iter_scopes(raw):
    scopes = [raw]
    seen = {id(raw)}

    def add(d):
        if isinstance(d, dict) and id(d) not in seen:
            seen.add(id(d))
            scopes.append(d)

    for key in ("input", "case", "task", "data", "payload", "materials",
                "artifacts", "search", "retrieval"):
        if isinstance(raw.get(key), dict):
            add(raw[key])
    return scopes


def _case_id_from_case(case):
    scopes = _iter_scopes(case)
    for name in ("case_id", "caseId", "caseID", "example_id", "task_id"):
        for sc in scopes:
            if isinstance(sc, dict) and sc.get(name) not in (None, ""):
                return str(sc[name])
    for sc in scopes:
        if isinstance(sc, dict) and sc.get("id") not in (None, ""):
            return str(sc["id"])
    return None


def _contract_type_hint(desc):
    if isinstance(desc, dict):
        t = str(desc.get("type") or "").lower()
        if t in ("array", "list"):
            return "list"
        if t in ("number", "numeric", "integer", "float"):
            return "number"
        if t in ("string", "text"):
            return "string"
        desc = desc.get("description") or ""
    text = str(desc).strip().lower()
    if re.match(r"^(list|array)\b|^\[", text) or "list of" in text or \
            "array of" in text or re.match(r"^(列表|数组)", text):
        return "list"
    if re.match(r"^(number|numeric|float|integer|int|ratio)\b|^(数值|数字)", text) and \
            not re.search(r"\b(list|array|string)\b", text):
        return "number"
    if re.match(r"^(string|text|str)\b|^(字符串|文本)", text) and \
            not re.search(r"\b(list|array|number|object)\b", text):
        return "string"
    return None


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--result", required=True)
    ap.add_argument("--case", default=None)
    args = ap.parse_args(argv)
    errors, checks = [], []

    if not os.path.isfile(args.result):
        print("FAIL: result.json not found at %s" % args.result)
        return 2
    with open(args.result, "r", encoding="utf-8") as fh:
        res = json.load(fh)
    checks.append("result.json parses as JSON")

    # ---- case_id
    cid = str(res.get("case_id") or "")
    if not cid:
        fail("case_id is empty", errors)
    if cid.startswith("EXAMPLE-") or cid in ("runtime-assigned", "unknown", "TODO"):
        fail("case_id %r is a placeholder" % cid, errors)
    checks.append("case_id present and not a placeholder: %s" % cid)

    # ---- canonical sections
    for k in CANONICAL:
        if k not in res:
            fail("missing canonical section %r" % k, errors)
    for k in ("skill", "matching_rules_version", "closed_loop_review",
              "artifacts", "contract_check"):
        if k not in res:
            fail("missing section %r" % k, errors)
    checks.append("all %d canonical sections present" % len(CANONICAL))

    status = res.get("status") or {}
    if not isinstance(status.get("completed"), list) or \
            not isinstance(status.get("not_completed"), list) or \
            not isinstance(status.get("errors"), list):
        fail("status.completed/not_completed/errors must be lists", errors)

    # ---- coverage arithmetic
    cov = res["coverage"]
    per = cov.get("per_reference")
    if not isinstance(per, list):
        fail("coverage.per_reference must be a list", errors)
        per = []
    denom = cov.get("denominator")
    if denom != len(per):
        fail("per_reference length %d != denominator %s" % (len(per), denom), errors)
    if denom != (res.get("reference_set") or {}).get("frozen_count"):
        fail("reference_set.frozen_count != coverage.denominator", errors)
    if len((res.get("reference_set") or {}).get("items") or []) != denom:
        fail("reference_set.items length != denominator", errors)
    computable = cov.get("computable")
    if computable is False:
        if cov.get("coverage_rate") is not None:
            fail("coverage_rate must be null when computable=false", errors)
        if not status.get("errors"):
            fail("computable=false requires status.errors explaining why", errors)
        checks.append("coverage explicitly marked not computable with errors")
    else:
        for p in per:
            if p.get("status") not in STATUSES:
                fail("unknown per_reference status %r" % p.get("status"), errors)
            for k in ("reference_id", "status", "cluster", "year_bucket",
                      "reference_source"):
                if k not in p:
                    fail("per_reference entry missing %s" % k, errors)
        strict = sum(1 for p in per if p["status"] == "strict_hit")
        fuzzy = sum(1 for p in per
                    if p["status"] == "fuzzy_hit_needs_adjudication")
        missed = sum(1 for p in per if p["status"] == "missed")
        unusable_n = sum(1 for p in per if p["status"] == "record_unusable")
        if strict != cov.get("strict_hits"):
            fail("recounted strict hits %d != stated %s" % (strict, cov.get("strict_hits")), errors)
        if fuzzy != cov.get("fuzzy_hits"):
            fail("recounted fuzzy %d != stated %s" % (fuzzy, cov.get("fuzzy_hits")), errors)
        if missed != cov.get("missed_count"):
            fail("recounted missed %d != stated %s" % (missed, cov.get("missed_count")), errors)
        if unusable_n != cov.get("unusable_count"):
            fail("recounted unusable %d != stated %s" % (unusable_n, cov.get("unusable_count")), errors)
        if strict + fuzzy + missed + unusable_n != denom:
            fail("statuses sum to %d != denominator %d" %
                 (strict + fuzzy + missed + unusable_n, denom), errors)
        if denom and abs(cov.get("coverage_rate", -1) -
                         round(strict / float(denom), 4)) > 1e-9:
            fail("coverage_rate %s != strict/denominator" % cov.get("coverage_rate"), errors)
        usable_n = sum(1 for p in per if p.get("eligible"))
        if usable_n != cov.get("eligible_denominator"):
            fail("eligible_denominator %s != recounted %d" %
                 (cov.get("eligible_denominator"), usable_n), errors)
        if usable_n:
            if abs(cov.get("coverage_rate_usable_only", -1) -
                   round(strict / float(usable_n), 4)) > 1e-9:
                fail("coverage_rate_usable_only %s != strict/usable %d" %
                     (cov.get("coverage_rate_usable_only"), usable_n), errors)
        if strict > denom:
            fail("strict hits exceed denominator", errors)
        for p in per:
            if p["status"] == "strict_hit" and not p.get("eligible", True):
                fail("unusable record %s counted as strict hit" %
                     p.get("reference_id"), errors)
            if p["status"] == "record_unusable" and p.get("eligible"):
                fail("record_unusable %s marked eligible" % p.get("reference_id"), errors)
        checks.append("coverage arithmetic consistent (%d/%d strict, %d fuzzy, "
                      "%d missed, %d unusable)" %
                      (strict, denom, fuzzy, missed, unusable_n))

        # ---- gap taxonomy vs items
        counts = cov.get("gap_taxonomy_counts") or {}
        items = (res.get("gaps") or {}).get("items") or []
        rec = Counter()
        for g in items:
            if g.get("reason") not in GAP_REASONS:
                fail("unknown gap reason %r" % g.get("reason"), errors)
            rec[g["reason"]] += 1
            if not g.get("evidence"):
                fail("gap %s (%s) has empty evidence" %
                     (g.get("reference_id"), g.get("reason")), errors)
        if dict(rec) != counts:
            fail("gap taxonomy counts %s != recounted %s" % (counts, dict(rec)), errors)
        if len(items) != missed + unusable_n:
            fail("gap items %d != missed+unusable %d" %
                 (len(items), missed + unusable_n), errors)
        gap_ids = {g["reference_id"] for g in items}
        per_gap_ids = {p["reference_id"] for p in per
                       if p["status"] in ("missed", "record_unusable")}
        if gap_ids != per_gap_ids:
            fail("gap item ids do not match missed/unusable per_reference ids", errors)
        declared_unusable = set((res.get("reference_set") or {}).get("unusable_ids") or [])
        if declared_unusable != {p["reference_id"] for p in per
                                 if p["status"] == "record_unusable"}:
            fail("reference_set.unusable_ids do not match record_unusable statuses", errors)
        checks.append("gap taxonomy recounted and every classified miss cites evidence")

        # ---- supplementary consistency
        sup = res.get("supplementary_search") or {}
        rounds = sup.get("rounds") or []
        gain = sum(r.get("marginal_gain", 0) for r in rounds)
        if gain != sup.get("total_marginal_gain"):
            fail("supplementary gain %s != sum of rounds %d" %
                 (sup.get("total_marginal_gain"), gain), errors)
        if denom and abs(round((strict + gain) / float(denom), 4) -
                         sup.get("coverage_after_offline_upper_bound", -1)) > 1e-9:
            fail("coverage_after_offline_upper_bound mismatch", errors)
        if not sup.get("stop_reason"):
            fail("supplementary_search has no stop_reason", errors)
        all_gap_ids = {g["reference_id"] for g in items}
        seen_new, seen_actions = set(), {}
        for i, r in enumerate(rounds):
            if r.get("round") != i + 1:
                fail("round numbering not sequential at %s" % r.get("round"), errors)
            nq = r.get("new_query") or {}
            for k in ("query_id", "database", "expression", "fields"):
                if k not in nq:
                    fail("round %s new_query missing %s" % (r.get("round"), k), errors)
            if not str(nq.get("expression", "")).strip():
                fail("round %s new_query expression empty" % r.get("round"), errors)
            newly = r.get("newly_retrieved") or []
            if r.get("marginal_gain") != len(newly):
                fail("round %s marginal_gain != len(newly_retrieved)" % r.get("round"), errors)
            if len(set(newly)) != len(newly):
                fail("round %s duplicated newly_retrieved ids" % r.get("round"), errors)
            for rid in newly:
                if rid in seen_new:
                    fail("reference %s counted as new twice" % rid, errors)
                if rid not in all_gap_ids:
                    fail("newly_retrieved %s is not a gap reference" % rid, errors)
                if rid not in (r.get("affected_misses") or []):
                    fail("newly_retrieved %s not in affected_misses" % rid, errors)
                seen_new.add(rid)
            excluded_ids = {e.get("reference_id") for e in
                            (r.get("excluded_targets") or [])}
            affected = set(r.get("affected_misses") or [])
            if set(newly) | excluded_ids != affected:
                fail("round %s newly+excluded != affected_misses" % r.get("round"), errors)
            expected_remaining = sorted(all_gap_ids - seen_new)
            if sorted(r.get("cumulative_missed_remaining") or []) != expected_remaining:
                fail("round %s cumulative_missed_remaining mismatch" % r.get("round"), errors)
            action_key = (r.get("trigger_gap_class"), nq.get("database"),
                          nq.get("expression"), json.dumps(nq.get("fields")),
                          nq.get("year_from"), nq.get("year_to"))
            if r.get("marginal_gain", 0) == 0 and action_key in seen_actions:
                fail("zero-gain action repeated: %s" % (action_key,), errors)
            seen_actions[action_key] = True
        if sorted(sup.get("newly_retrieved_ids") or []) != sorted(seen_new):
            fail("newly_retrieved_ids != union of rounds", errors)
        residual = sorted(all_gap_ids - seen_new)
        if sorted(sup.get("residual_missed") or []) != residual:
            fail("residual_missed mismatch", errors)
        unusable_ids = {p["reference_id"] for p in per
                        if p["status"] == "record_unusable"}
        if sorted(sup.get("residual_unusable") or []) != \
                sorted(set(residual) & unusable_ids):
            fail("residual_unusable mismatch", errors)
        if sorted(sup.get("residual_actionable") or []) != \
                sorted(set(residual) - unusable_ids):
            fail("residual_actionable mismatch", errors)
        checks.append("supplementary gain/coverage/stop-reason/verification consistent (gain=%d)" % gain)

    # ---- matrix consistency
    m = res["coverage_matrix"]
    axes = m.get("axes") or {}
    for k in ("databases", "year_buckets", "topic_clusters"):
        if not isinstance(axes.get(k), list):
            fail("coverage_matrix.axes.%s must be a list" % k, errors)
    cells = m.get("cells") or []
    exp_rec, hit_rec = Counter(), Counter()
    for p in per:
        key = (p.get("reference_source") or "unspecified",
               p.get("year_bucket"), p.get("cluster"))
        exp_rec[key] += 1
        if p.get("status") == "strict_hit":
            hit_rec[key] += 1
    cell_map = {}
    for c in cells:
        key = (c.get("database"), c.get("year_bucket"), c.get("topic_cluster"))
        cell_map[key] = c
        if c.get("expected", 0) != exp_rec.get(key, 0):
            fail("matrix cell expected mismatch: %s" % (key,), errors)
        if c.get("strict_hits", 0) != hit_rec.get(key, 0):
            fail("matrix cell strict_hits mismatch: %s" % (key,), errors)
        if c.get("expected", 0) < c.get("strict_hits", 0):
            fail("cell hits exceed expected: %s" % (c,), errors)
    if set(cell_map) != set(exp_rec):
        fail("matrix cells do not cover all reference cells", errors)
    empt = m.get("empty_cells_expected_nonzero") or []
    for c in empt:
        if not (c.get("expected", 0) > 0 and c.get("strict_hits") == 0):
            fail("empty cell inconsistent: %s" % c, errors)
    expected_empty = {k for k, v in exp_rec.items()
                      if v > 0 and hit_rec.get(k, 0) == 0}
    if {tuple(c.get(k) for k in ("database", "year_bucket", "topic_cluster"))
            for c in empt} != expected_empty:
        fail("empty_cells_expected_nonzero mismatch", errors)
    checks.append("coverage matrix recounted exactly (%d cells, %d expected-empty)" %
                  (len(cells), len(empt)))

    # ---- artifacts really exist and are real formats
    arts = res.get("artifacts") or {}
    completed = status.get("completed") or []
    png = arts.get("coverage_matrix_png")
    png_ok = False
    if not png or not os.path.isfile(png):
        fail("coverage_matrix_png missing on disk", errors)
    else:
        with open(png, "rb") as fh:
            sig = fh.read(8)
        if sig != b"\x89PNG\r\n\x1a\n":
            fail("coverage_matrix_png is not a real PNG (bad signature)", errors)
        else:
            size = os.path.getsize(png)
            if size < 200:
                fail("coverage_matrix_png suspiciously small (%d bytes)" % size, errors)
            else:
                png_ok = True
                checks.append("PNG preview is a real PNG (%d bytes)" % size)
    pdf = arts.get("coverage_report_pdf")
    pdf_ok = False
    if not pdf or not os.path.isfile(pdf):
        fail("coverage_report_pdf missing on disk", errors)
    else:
        with open(pdf, "rb") as fh:
            head = fh.read(5)
            body = fh.read()
        if head != b"%PDF-":
            fail("coverage_report_pdf is not a real PDF", errors)
        else:
            pages = len(re.findall(rb"/Type\s*/Page[^s]", body))
            if pages < 1:
                fail("PDF has no page objects", errors)
            else:
                pdf_ok = True
                checks.append("PDF preview is a real PDF with %d page object(s)" % pages)
    if "previews_rendered" in completed and not (png_ok and pdf_ok):
        fail("status claims previews_rendered but preview files are not valid", errors)
    for key in ("coverage_per_reference_csv", "gap_classification_csv",
                "coverage_matrix_csv"):
        p = arts.get(key)
        if not p or not os.path.isfile(p):
            fail("%s missing on disk" % key, errors)
    checks.append("CSV artifacts present")

    # ---- case-level checks: case_id match + output_contract + type hints
    if args.case:
        with open(args.case, "r", encoding="utf-8") as fh:
            case = json.load(fh)
        expected_cid = _case_id_from_case(case)
        if expected_cid is not None and expected_cid != cid:
            fail("result case_id %r != case case_id %r" % (cid, expected_cid), errors)
        checks.append("result case_id matches case input (%s)" % cid)
        contract = None
        for scope in [case] + [case.get(k) for k in ("input", "case", "task", "data")
                               if isinstance(case.get(k), dict)]:
            if isinstance(scope, dict) and scope.get("output_contract") is not None:
                contract = scope["output_contract"]
                break
        if contract is not None:
            keys = list(contract.keys()) if isinstance(contract, dict) \
                else [str(k) for k in contract]
            for k in keys:
                if k not in res:
                    fail("case output_contract key %r missing from result.json" % k, errors)
                desc = contract.get(k) if isinstance(contract, dict) else None
                hint = _contract_type_hint(desc)
                v = res.get(k)
                if hint == "list" and not isinstance(v, list):
                    fail("contract field %r should be a list per description, got %s" %
                         (k, type(v).__name__), errors)
                elif hint == "number" and (isinstance(v, bool) or
                                           not isinstance(v, (int, float))):
                    nullable_unknown = (
                        v is None and
                        (res.get("coverage") or {}).get("computable") is False and
                        bool((res.get("status") or {}).get("errors")))
                    if not nullable_unknown:
                        fail("contract field %r should be numeric per description, got %s" %
                             (k, type(v).__name__), errors)
                elif hint == "string" and not isinstance(v, str):
                    fail("contract field %r should be a string per description, got %s" %
                         (k, type(v).__name__), errors)
            checks.append("all %d keys from the case's own output_contract present" % len(keys))

    print("checks passed: %d" % len(checks))
    for c in checks:
        print("  [ok] %s" % c)
    if errors:
        print("\nFAILED: %d" % len(errors))
        for e in errors:
            print("  [!!] %s" % e)
        return 1
    print("\nSELFCHECK PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
