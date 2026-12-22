#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selfcheck.py -- independent verifier for one coverage_analysis.py run.

Recomputes every headline number from result.json (and from the case file when
given) and fails loudly on mismatch. Exit 0 = all checks pass.

Usage:
    python3 selfcheck.py --result /app/output/result.json [--case /input/case.json]
"""
import argparse
import csv
import json
import os
import re
import sys
from collections import Counter

CANONICAL = ["case_id", "status", "reference_set", "retrieved", "coverage",
             "gaps", "supplementary_search", "coverage_matrix", "evidence",
             "uncertainty", "identity_conflicts"]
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
        seen_new, seen_log, seen_actions = set(), set(), {}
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
            log_entries = r.get("log_verification") or []
            log_ids = [e.get("reference_id") for e in log_entries]
            if sorted(r.get("log_verification_ids") or []) != sorted(log_ids):
                fail("round %s log_verification_ids != log_verification entries" %
                     r.get("round"), errors)
            if len(set(log_ids)) != len(log_ids):
                fail("round %s duplicated log_verification ids" % r.get("round"), errors)
            if r.get("marginal_gain") != len(newly):
                fail("round %s marginal_gain != len(newly_retrieved)" % r.get("round"), errors)
            if len(set(newly)) != len(newly):
                fail("round %s duplicated newly_retrieved ids" % r.get("round"), errors)
            if set(newly) & set(log_ids):
                fail("round %s id counted as both new and log-verified" %
                     r.get("round"), errors)
            for rid in newly:
                if rid in seen_new:
                    fail("reference %s counted as new twice" % rid, errors)
                if rid in seen_log:
                    fail("reference %s counted as new after log-verified" % rid, errors)
                if rid not in all_gap_ids:
                    fail("newly_retrieved %s is not a gap reference" % rid, errors)
                if rid not in (r.get("affected_misses") or []):
                    fail("newly_retrieved %s not in affected_misses" % rid, errors)
                seen_new.add(rid)
            for rid in log_ids:
                if rid in seen_log:
                    fail("reference %s log-verified twice" % rid, errors)
                if rid in seen_new:
                    fail("reference %s log-verified after new" % rid, errors)
                if rid not in all_gap_ids:
                    fail("log_verification %s is not a gap reference" % rid, errors)
                if rid not in (r.get("affected_misses") or []):
                    fail("log_verification %s not in affected_misses" % rid, errors)
                seen_log.add(rid)
            excluded_ids = {e.get("reference_id") for e in
                            (r.get("excluded_targets") or [])}
            affected = set(r.get("affected_misses") or [])
            if set(newly) | excluded_ids | set(log_ids) != affected:
                fail("round %s newly+excluded+log_verification != affected_misses" %
                     r.get("round"), errors)
            expected_remaining = sorted(all_gap_ids - seen_new - seen_log)
            if sorted(r.get("cumulative_missed_remaining") or []) != expected_remaining:
                fail("round %s cumulative_missed_remaining mismatch" % r.get("round"), errors)
            action_key = (r.get("trigger_gap_class"), nq.get("database"),
                          nq.get("expression"), json.dumps(nq.get("fields")),
                          nq.get("year_from"), nq.get("year_to"),
                          json.dumps(nq.get("years")))
            if r.get("marginal_gain", 0) == 0 and action_key in seen_actions:
                fail("zero-gain action repeated: %s" % (action_key,), errors)
            seen_actions[action_key] = True
        if sorted(sup.get("newly_retrieved_ids") or []) != sorted(seen_new):
            fail("newly_retrieved_ids != union of rounds", errors)
        if len(seen_new) != gain:
            fail("total_marginal_gain %s != |newly_retrieved_ids| %d" %
                 (gain, len(seen_new)), errors)
        if sorted(sup.get("log_verification_ids") or []) != sorted(seen_log):
            fail("log_verification_ids != union of round log checks", errors)
        attribution = sup.get("newly_retrieved_attribution") or {}
        if set(attribution) != seen_new:
            fail("newly_retrieved_attribution ids != newly_retrieved_ids", errors)
        for rid, owner in attribution.items():
            if owner.get("round") is None or not owner.get("query_id"):
                fail("attribution for %s lacks round/query_id" % rid, errors)
        flat_log = {e.get("reference_id") for e in
                    (sup.get("log_verification") or [])}
        if flat_log != seen_log:
            fail("flat log_verification ids != union of round log checks", errors)
        residual = sorted(all_gap_ids - seen_new - seen_log)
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
        rem_classes = sorted({g["reason"] for g in items
                              if g["reference_id"] in set(residual) - unusable_ids})
        if sorted(sup.get("residual_actionable_classes") or []) != rem_classes:
            fail("residual_actionable_classes mismatch", errors)
        code = sup.get("stop_reason_code")
        stop_reason = str(sup.get("stop_reason") or "")
        rem_actionable = sorted(set(residual) - unusable_ids)
        if code == "no_actionable_residual":
            if rem_actionable:
                fail("stop_reason_code says no actionable residual but %s remain" %
                     rem_actionable, errors)
            if not stop_reason.startswith("no actionable"):
                fail("stop_reason text contradicts no_actionable_residual", errors)
        elif code == "actionable_residual_unresolved":
            if not rem_actionable:
                fail("stop_reason_code says unresolved but residual_actionable empty",
                     errors)
            if not stop_reason.startswith("remaining actionable"):
                fail("stop_reason text contradicts unresolved code", errors)
        else:
            fail("unknown stop_reason_code %r" % code, errors)
        if "coverage_after_log_verification_upper_bound" in sup and denom:
            expected_log_bound = round(
                (strict + gain + len(seen_log)) / float(denom), 4)
            if abs(sup.get("coverage_after_log_verification_upper_bound") -
                   expected_log_bound) > 1e-9:
                fail("coverage_after_log_verification_upper_bound mismatch", errors)
        checks.append("supplementary gain/coverage/stop-reason/verification consistent (gain=%d, log_checks=%d)" %
                      (gain, len(seen_log)))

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

    # ---- complete identity-conflict export / review queue consistency
    arts = res.get("artifacts") or {}
    ic = res.get("identity_conflicts")
    if not isinstance(ic, dict):
        fail("identity_conflicts must be an object", errors)
        ic = {}
    ic_items = ic.get("items") if isinstance(ic.get("items"), list) else []
    if ic.get("count") != len(ic_items):
        fail("identity_conflicts.count %s != len(items) %d" %
             (ic.get("count"), len(ic_items)), errors)
    per_by_id = {p.get("reference_id"): p for p in per}
    seen_ic_ids, ic_candidate_rows, ref_conflict_map = set(), {}, {}
    for item in ic_items:
        ic_id = item.get("conflict_id")
        if not ic_id or ic_id in seen_ic_ids:
            fail("identity conflict id missing/duplicate: %r" % ic_id, errors)
        seen_ic_ids.add(ic_id)
        refs_ids = item.get("reference_ids") or []
        cands = item.get("candidates") or []
        if not refs_ids or not cands:
            fail("conflict %s missing reference_ids or candidates" % ic_id, errors)
        if not item.get("conflict_fields"):
            fail("conflict %s has no conflict_fields" % ic_id, errors)
        if not item.get("requires_human_adjudication"):
            fail("conflict %s not marked requires_human_adjudication" % ic_id, errors)
        if item.get("coverage_effect") != "none":
            fail("conflict %s coverage_effect must be none" % ic_id, errors)
        for rid in refs_ids:
            ref_conflict_map.setdefault(rid, set()).add(ic_id)
        sides, rows = set(), []
        for cand in cands:
            side = cand.get("side")
            sides.add(side)
            rec_id = cand.get("record_id")
            if not rec_id:
                fail("conflict %s candidate missing record_id" % ic_id, errors)
            if side == "retrieved":
                if not cand.get("database") or not cand.get("query_id"):
                    fail("conflict %s retrieved candidate %s missing database/query_id" %
                         (ic_id, rec_id), errors)
            elif side != "reference":
                fail("conflict %s candidate has unknown side %r" %
                     (ic_id, side), errors)
            rows.append((ic_id, side, str(rec_id)))
        if item.get("kind") == "reference_vs_retrieved" and \
                ("reference" not in sides or "retrieved" not in sides):
            fail("conflict %s needs both reference and retrieved candidates" %
                 ic_id, errors)
        if item.get("kind") == "reference_pair" and \
                len([c for c in cands if c.get("side") == "reference"]) < 2:
            fail("reference_pair conflict %s needs both reference candidates" %
                 ic_id, errors)
        strict_refs = [rid for rid in refs_ids
                       if per_by_id.get(rid, {}).get("status") == "strict_hit"]
        if item.get("strict_hit_preserved") and not strict_refs:
            fail("conflict %s claims strict_hit_preserved without a strict reference" %
                 ic_id, errors)
        if item.get("strict_hit_preserved") and \
                not item.get("strict_match_record_id"):
            fail("conflict %s strict_hit_preserved lacks strict_match_record_id" %
                 ic_id, errors)
        if item.get("kind") == "reference_vs_retrieved":
            for rid in refs_ids:
                p = per_by_id.get(rid)
                if p is None:
                    continue
                if item.get("strict_hit_preserved") and \
                        p.get("status") != "strict_hit":
                    fail("conflict %s claims strict_hit_preserved but %s is %s" %
                         (ic_id, rid, p.get("status")), errors)
                ev = p.get("match") or {}
                ev_cands = list(ev.get("conflicting_candidates_ignored") or []) + \
                    list(ev.get("conflict_candidates") or [])
                cand_ids = {c.get("record_id") for c in cands
                            if c.get("side") == "retrieved"}
                ev_ids = {c.get("record_id") for c in ev_cands}
                if ev_ids - cand_ids:
                    fail("conflict %s misses per_reference conflict candidates %s" %
                         (ic_id, sorted(str(x) for x in (ev_ids - cand_ids))), errors)
        for rid in refs_ids:
            p = per_by_id.get(rid)
            if p is None:
                continue
            if ic_id not in (p.get("identity_conflict_ids") or []):
                fail("per_reference %s missing identity_conflict_ids entry %s" %
                     (rid, ic_id), errors)
        ic_candidate_rows[ic_id] = rows
    for p in per:
        rid = p.get("reference_id")
        ev = p.get("match") or {}
        if set(p.get("identity_conflict_ids") or []) != \
                ref_conflict_map.get(rid, set()):
            fail("per_reference %s identity_conflict_ids != export map" % rid, errors)
        ev_cands = list(ev.get("conflicting_candidates_ignored") or []) + \
            list(ev.get("conflict_candidates") or [])
        if ev_cands and not p.get("identity_conflict_ids"):
            fail("per_reference %s has conflict candidates but no export id" % rid, errors)
        if p.get("status") == "fuzzy_hit_needs_adjudication" and \
                not ev.get("requires_human_adjudication"):
            fail("fuzzy reference %s not marked requires_human_adjudication" % rid, errors)
    rev = res.get("closed_loop_review") or {}
    rq = rev.get("review_queue")
    if not isinstance(rq, list):
        fail("closed_loop_review.review_queue must be a list", errors)
        rq = []
    if rev.get("review_queue_size") != len(rq):
        fail("closed_loop_review.review_queue_size mismatch", errors)
    rq_ids = [x.get("reference_id") for x in rq]
    if len(rq_ids) != len(set(rq_ids)):
        fail("review_queue has duplicate reference ids", errors)
    expected_queue = set(ref_conflict_map) | {
        p.get("reference_id") for p in per
        if p.get("status") == "fuzzy_hit_needs_adjudication"}
    if set(rq_ids) != expected_queue:
        fail("review_queue ids %s != expected %s" %
             (sorted(str(x) for x in set(rq_ids)),
              sorted(str(x) for x in expected_queue)), errors)
    for item in rq:
        rid = item.get("reference_id")
        if set(item.get("identity_conflict_ids") or []) != \
                ref_conflict_map.get(rid, set()):
            fail("review_queue %s identity_conflict_ids mismatch" % rid, errors)
        if not item.get("requires_human_adjudication"):
            fail("review_queue %s not marked requires_human_adjudication" % rid, errors)
        p = per_by_id.get(rid)
        if p is not None and item.get("reference_status") != p.get("status"):
            fail("review_queue %s status mismatch" % rid, errors)
        if p is not None and not item.get("in_coverage_reference_set"):
            fail("review_queue %s marked out of reference set but present" % rid, errors)
        if p is None and item.get("in_coverage_reference_set"):
            fail("review_queue %s marked in reference set but absent" % rid, errors)
    sup_chk = res.get("supplementary_search") or {}
    new_ids = set(sup_chk.get("newly_retrieved_ids") or [])
    for p in per:
        rid = p.get("reference_id")
        if p.get("identity_conflict_ids") and \
                p.get("status") == "fuzzy_hit_needs_adjudication" and \
                rid in new_ids:
            fail("fuzzy conflict reference %s counted as supplementary new" % rid, errors)
        if (p.get("match") or {}).get("conflict_candidates") and \
                p.get("status") == "strict_hit":
            fail("reference %s has unresolved conflict_candidates yet strict_hit" %
                 rid, errors)
    checks.append("identity conflicts / review queue / per-reference consistent "
                  "(%d conflicts, %d queued)" % (len(ic_items), len(rq)))
    ic_csv_path = arts.get("identity_conflicts_csv")
    if not ic_csv_path or not os.path.isfile(ic_csv_path):
        fail("identity_conflicts_csv missing on disk", errors)
    else:
        with open(ic_csv_path, newline="", encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
        expected_rows = []
        for ic_id in sorted(ic_candidate_rows):
            expected_rows.extend(ic_candidate_rows[ic_id])
        actual_rows = [(r.get("conflict_id"), r.get("candidate_side"),
                        str(r.get("record_id"))) for r in rows]
        if sorted(actual_rows) != sorted(expected_rows):
            fail("identity_conflicts_csv rows do not match export candidates", errors)
        if not ic_items and rows:
            fail("identity_conflicts_csv should be header-only when no conflicts", errors)
        checks.append("identity_conflicts_csv matches export exactly (%d rows)" %
                      len(actual_rows))

    # ---- artifacts really exist and are real formats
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
