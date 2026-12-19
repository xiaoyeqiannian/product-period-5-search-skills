"""Entry point for the multi-database literature search Skill.

Run:  python3 scripts/joinsearch.py --input /input/case.json --out /app/output --work /app/work

Contract (task.md §"Harbor 技术提交约定"):
  * read the ACTUAL case file and task.md -- never assume the topic from a label;
  * work under /app/work, final deliverables under /app/output;
  * result.json must satisfy EVERY field of the case's own output_contract and
    carry a real case_id (never runtime-assigned / EXAMPLE-*);
  * keep honest status, sources, uncertainty and a change log;
  * produce real PDF/PNG previews for inspection.

The Skill is deliberately source-agnostic about *names*: it reads `databases`
from the case when present, otherwise uses its default three, and reports any
database it could not reach as a coverage gap instead of silently dropping it.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import linker  # noqa: E402
import sources  # noqa: E402


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# --------------------------------------------------------------------------- #
# Case input
# --------------------------------------------------------------------------- #

TOPIC_KEYS = ["research_question", "question", "topic", "objective", "task",
              "description", "prompt", "title", "query"]
QUERY_KEYS = ["queries", "search_queries", "query_variants"]
DB_KEYS = ["databases", "sources", "databases_required", "required_databases"]
LIMIT_KEYS = ["max_results", "per_page", "limit", "top_k"]


def _first(case: Dict[str, Any], keys: List[str]) -> Any:
    for key in keys:
        if key in case and case[key]:
            return case[key]
    return None


def _as_list(value: Any) -> List[Any]:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return list(value)
    return [value]


def load_case(path: str) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def read_task_md(input_dir: str) -> str:
    for name in ("task.md", "TASK.md"):
        candidate = os.path.join(input_dir, name)
        if os.path.exists(candidate):
            with open(candidate, "r", encoding="utf-8") as handle:
                return handle.read()
    return ""


def resolve_topic(case: Dict[str, Any], task_text: str) -> str:
    topic = _first(case, TOPIC_KEYS)
    if isinstance(topic, dict):
        topic = _first(topic, TOPIC_KEYS)
    if topic:
        return " ".join(str(topic).split())
    # Fall back to the first heading of task.md rather than inventing a subject.
    for line in task_text.splitlines():
        line = line.strip()
        if line.startswith("#"):
            return line.lstrip("#").strip()
    return ""


def resolve_databases(case: Dict[str, Any]) -> List[str]:
    requested = _as_list(_first(case, DB_KEYS))
    names = []
    for item in requested:
        if isinstance(item, dict):
            item = item.get("name") or item.get("id") or item.get("source")
        if not item:
            continue
        name = str(item).strip().lower()
        aliases = {"europe pmc": "europepmc", "europe-pmc": "europepmc",
                   "pmc": "europepmc", "medline": "pubmed", "ncbi": "pubmed",
                   "open-alex": "openalex"}
        name = aliases.get(name, name)
        # Keep every requested source name (normalized). Non-adapter names matter
        # in source-bound mode, where a case may declare a publisher source
        # ("nature", "ieee", ...) whose local material is bucketed by that name;
        # in live mode an unknown name becomes a reported "no adapter" gap.
        names.append(name)
    if not names:
        names = list(sources.DEFAULT_SOURCES)
    # de-duplicate, preserve order
    seen = set()
    return [n for n in names if not (n in seen or seen.add(n))]


# --------------------------------------------------------------------------- #
# Relevance evidence (transparent, not a black box)
# --------------------------------------------------------------------------- #

def relevance(paper: Dict[str, Any], topic: str) -> Dict[str, Any]:
    terms = set((linker.norm_title(topic) or "").split())
    terms = {t for t in terms if len(t) > 2}
    title_tokens = linker.title_tokens(paper.get("title"))
    abstract_tokens = set((linker.norm_title(paper.get("abstract")) or "").split())
    mesh_tokens = {t for term in (paper.get("mesh") or [])
                   for t in (linker.norm_title(term) or "").split()}
    title_hits = sorted(terms & title_tokens)
    abstract_hits = sorted(terms & abstract_tokens)
    mesh_hits = sorted(terms & mesh_tokens)
    score = 3 * len(title_hits) + 2 * len(mesh_hits) + 1 * len(abstract_hits)
    score += min(len(paper.get("sources") or []), 3)  # cross-source agreement bonus
    year = paper.get("year") or 0
    recency = max(0, min(3, (year - 2005) // 5)) if isinstance(year, int) else 0
    score += recency * 0.5
    return {
        "relevance_score": round(score, 3),
        "title_term_hits": title_hits,
        "abstract_term_hits": abstract_hits[:10],
        "mesh_term_hits": mesh_hits[:10],
        "recency_bonus": round(recency * 0.5, 3),
        "source_agreement_bonus": min(len(paper.get("sources") or []), 3),
        "method": "transparent term overlap (title x3, MeSH x2, abstract x1) + "
                  "cross-source agreement + coarse recency; no learned ranker and no "
                  "gold labels, so this is a screening aid, not a validated IR metric",
    }


# --------------------------------------------------------------------------- #
# Query execution
# --------------------------------------------------------------------------- #

def run_queries(databases: List[str], query_plan: List[str], per_page: int,
                mailto: Optional[str], openalex_key: Optional[str],
                pubmed_key: Optional[str], retrieved_at: str,
                budget_seconds: float = 240.0) -> Dict[str, Any]:
    envelopes: List[sources.SourceEnvelope] = []
    records: List[Dict[str, Any]] = []
    started = time.time()
    # One request in flight per database. Europe PMC and OpenAlex both degrade
    # sharply under a burst from one client (measured 2026-11-20: two concurrent
    # 45 s free-text calls both timed out, while the same call run alone returned
    # in 48 s). Different sources still run in parallel with each other.
    locks = {db: threading.Lock() for db in databases}

    def task(db: str, query: str):
        if time.time() - started > budget_seconds:
            return sources.SourceEnvelope(
                source=db, ok=False, status="skipped", query=query, request_url="",
                error=f"skipped: {budget_seconds:.0f}s time budget exhausted")
        with locks[db]:
            if db == "openalex":
                return sources.search_openalex(query, per_page=per_page, mailto=mailto, api_key=openalex_key)
            if db == "crossref":
                return sources.search_crossref(query, rows=per_page, mailto=mailto)
            if db == "europepmc":
                return sources.search_europepmc(query, page_size=per_page)
            if db == "pubmed":
                return sources.search_pubmed(query, retmax=per_page, api_key=pubmed_key)
            return sources.SourceEnvelope(source=db, ok=False, status="failed", query=query,
                                          request_url="", error=f"no adapter for '{db}'")

    jobs = [(db, query) for query in query_plan for db in databases]
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = {pool.submit(task, db, query): (db, query) for db, query in jobs}
        for future in as_completed(futures):
            db, query = futures[future]
            try:
                envelope = future.result()
            except Exception as exc:  # noqa: BLE001 - a crash is a reported gap
                envelope = sources.SourceEnvelope(source=db, ok=False, status="failed",
                                                  query=query, request_url="",
                                                  error=f"adapter crashed: {exc}")
            envelopes.append(envelope)
            for raw in envelope.records:
                records.append(linker.normalize_record(raw, envelope.query, retrieved_at))

    order = {(db, q): i for i, (db, q) in enumerate(jobs)}
    envelopes.sort(key=lambda e: order.get((e.source, e.query), 999))
    return {"envelopes": envelopes, "records": records}


def cross_link_dois(records: List[Dict[str, Any]], databases: List[str],
                    mailto: Optional[str], cap: int = 12,
                    retrieved_at: str = "") -> List[Dict[str, Any]]:
    """Resolve DOIs reported by other databases in Crossref (bounded).

    Identifier cross-linking is what lets DOI-priority entity resolution fire on
    the records the relevance rankings do NOT share. Capped so one extra pass
    cannot dominate the request budget.
    """
    if "crossref" not in databases:
        return []
    seen = set()
    targets: List[str] = []
    for record in records:
        doi = record.get("doi")
        if not doi or record.get("source") == "crossref" or doi in seen:
            continue
        seen.add(doi)
        targets.append(doi)
        if len(targets) >= cap:
            break
    if not targets:
        return []
    extra_raw: List[Dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = {pool.submit(sources.fetch_crossref_by_doi, doi, mailto): doi
                   for doi in targets}
        for future in as_completed(futures):
            try:
                envelope = future.result()
            except Exception as exc:  # noqa: BLE001
                continue
            for raw in envelope.records:
                extra_raw.append((raw, envelope.query))
    normalized = []
    for raw, query in extra_raw:
        normalized.append(linker.normalize_record(raw, query, retrieved_at))
    return normalized


# --------------------------------------------------------------------------- #
# Contract adapter
# --------------------------------------------------------------------------- #

def _type_default(schema: Dict[str, Any]) -> Any:
    kind = schema.get("type")
    if isinstance(kind, list):
        kind = next((k for k in kind if k != "null"), kind[0] if kind else None)
    return {"object": {}, "array": [], "string": "", "integer": 0,
            "number": 0, "boolean": False, "null": None}.get(kind)


# Semantic aliases: contract field name -> key(s) in our rich payload.
CONTRACT_ALIASES: Dict[str, List[str]] = {
    "records": ["records", "merged_records", "papers", "candidates"],
    "papers": ["records", "merged_records", "papers"],
    "results": ["records", "merged_records", "results"],
    "candidates": ["records", "merged_records", "candidates"],
    "merged_records": ["records", "merged_records"],
    "queries": ["queries", "query_log"],
    "query_log": ["query_log", "queries"],
    "sources": ["sources", "source_status", "databases"],
    "databases": ["sources", "source_status"],
    "source_status": ["source_status", "sources"],
    "coverage": ["coverage", "coverage_report"],
    "dedup": ["deduplication", "dedup"],
    "deduplication": ["deduplication", "dedup"],
    "duplicates": ["deduplication", "dedup"],
    "conflicts": ["conflicts", "field_conflicts"],
    "uncertainties": ["uncertainties"],
    "missing": ["missing_material", "gaps"],
    "missing_material": ["missing_material", "gaps"],
    "gaps": ["gaps", "missing_material"],
    "status": ["status"],
    "changes": ["changes"],
    "change_log": ["changes"],
    "case_id": ["case_id"],
    "evidence": ["evidence", "queries"],
    "evidence_refs": ["evidence_refs", "evidence"],
    "review_queue": ["review_queue", "review_queue_"],
    "notes": ["notes", "uncertainties"],
    "limitations": ["uncertainties", "limitations"],
    "run": ["run", "run_metadata"],
    "metrics": ["metrics", "summary"],
    "summary": ["summary", "metrics"],
    "topic": ["topic"],
    "research_question": ["topic"],
    "previews": ["previews", "artifacts"],
    "artifacts": ["artifacts", "previews"],
}


def _default_for_hint(hint: Any) -> Any:
    """Type-correct empty value for a flat-contract entry."""
    if isinstance(hint, list):
        return hint
    if isinstance(hint, dict):
        return _type_default(hint)
    if isinstance(hint, str):
        lowered = hint.lower()
        if lowered in ("array", "list"):
            return []
        if lowered in ("object", "dict", "map"):
            return {}
        if lowered in ("integer", "int", "number", "float"):
            return 0
        if lowered in ("boolean", "bool"):
            return False
    return None


def apply_contract(payload: Dict[str, Any], contract: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Guarantee every contract field exists, with a type-compatible value.

    Three contract shapes are recognized, because case files have arrived in more
    than one form:
      * JSON Schema     {"type":"object","required":[...],"properties":{...}}
      * flat field map  {"case_id":"string","records":"array", ...}
      * list of names   ["case_id","records", ...]
    """
    if not contract:
        return payload
    if isinstance(contract, list):
        required = [str(name) for name in contract]
        properties: Dict[str, Any] = {}
    elif isinstance(contract, dict) and ("properties" in contract or contract.get("type") == "object"):
        properties = contract.get("properties") or {}
        required = contract.get("required") or list(properties)
    elif isinstance(contract, dict):
        # Flat form: keys are the field names, values are type hints.
        properties = dict(contract)
        required = list(contract.keys())
    else:
        return payload

    out = dict(payload)
    for name in required:
        if name in out and out[name] is not None:
            continue
        for alias in CONTRACT_ALIASES.get(name, []):
            if alias in payload and payload[alias] is not None:
                out[name] = payload[alias]
                break
        else:
            hint = properties.get(name, {})
            out[name] = _default_for_hint(hint)
            out.setdefault("_contract_defaults", []).append(name)
    return out


def _looks_like_json_schema(contract: Any) -> bool:
    return isinstance(contract, dict) and (
        "properties" in contract or "$schema" in contract
        or contract.get("type") == "object")


def _required_names(contract: Any) -> List[str]:
    if isinstance(contract, list):
        return [str(name) for name in contract]
    if isinstance(contract, dict):
        if _looks_like_json_schema(contract):
            return [str(n) for n in (contract.get("required") or list(contract.get("properties") or {}))]
        return [str(n) for n in contract.keys()]
    return []


def validate_contract(result: Dict[str, Any], contract: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not contract:
        return {"available": False, "valid": None, "detail": "case supplied no output_contract"}
    required = _required_names(contract)
    if not _looks_like_json_schema(contract):
        # A flat field map / name list is not a JSON Schema; check presence only.
        missing = [name for name in required if name not in result]
        return {"available": False, "valid": not missing,
                "detail": f"contract is not a JSON Schema (flat/list form); checked required "
                          f"keys only (missing={missing})"}
    try:
        import jsonschema
    except ImportError:
        missing = [name for name in required if name not in result]
        return {"available": False, "valid": not missing,
                "detail": f"jsonschema unavailable; checked required keys only (missing={missing})"}
    try:
        jsonschema.validate(instance=result, schema=contract)
        return {"available": True, "valid": True, "detail": "jsonschema validation passed"}
    except Exception as exc:  # noqa: BLE001
        return {"available": True, "valid": False, "detail": str(exc)[:1200]}


# --------------------------------------------------------------------------- #
# Previews (real PDF + PNG)
# --------------------------------------------------------------------------- #

def write_previews(out_dir: str, summary: Dict[str, Any], papers: List[Dict[str, Any]],
                   coverage: Dict[str, Any], source_audit: List[Dict[str, Any]]) -> Dict[str, Any]:
    previews: Dict[str, Any] = {"pdf": None, "png": None, "rendered": False}
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib.backends.backend_pdf import PdfPages
    except Exception as exc:  # noqa: BLE001
        previews["error"] = f"matplotlib unavailable: {exc}"
        return previews

    os.makedirs(out_dir, exist_ok=True)
    pdf_path = os.path.join(out_dir, "search-report.pdf")
    png_path = os.path.join(out_dir, "coverage-preview.png")

    try:
        with PdfPages(pdf_path) as pdf:
            # Page 1: overview table of merged papers.
            fig, ax = plt.subplots(figsize=(11.7, 8.3))
            ax.axis("off")
            figure_title = f"Multi-database search: {summary.get('case_id')}"
            ax.set_title(figure_title, fontsize=13, fontweight="bold", loc="left")
            lines = [
                f"topic: {str(summary.get('topic'))[:110]}",
                f"status: {summary.get('status')}   merged unique papers: {len(papers)}",
                f"raw records: {summary.get('raw_record_count')}   "
                f"duplicate reduction: {summary.get('duplicate_reduction_pct')}%",
                "",
            ]
            for idx, paper in enumerate(papers[:12], start=1):
                title = (paper.get("title") or "(no title)")[:82]
                lines.append(f"{idx:>2}. {title}")
                lines.append(f"     {paper.get('year')} | {', '.join(paper.get('sources') or [])} | "
                             f"{paper.get('journal') or 'journal n/a'} | doi:{paper.get('doi') or '-'}")
            if len(papers) > 12:
                lines.append(f"... {len(papers) - 12} more in result.json")
            ax.text(0.01, 0.95, "\n".join(lines), va="top", family="monospace", fontsize=8)
            pdf.savefig(fig, bbox_inches="tight")
            plt.close(fig)

            # Page 2: source coverage chart.
            fig, axes = plt.subplots(1, 2, figsize=(11.7, 4.2))
            names = [row["source"] for row in source_audit]
            raw_counts = [row["returned"] for row in source_audit]
            axes[0].bar(names, raw_counts, color="#3b6fa0")
            axes[0].set_title("records returned per database")
            axes[0].set_ylabel("records")
            for i, v in enumerate(raw_counts):
                axes[0].text(i, v, str(v), ha="center", va="bottom", fontsize=8)

            single = coverage.get("single_source_only", {}).get("by_source", {})
            keys = list(single) or ["none"]
            axes[1].bar(keys, [single.get(k, 0) for k in keys], color="#b4693a")
            axes[1].set_title("papers found by exactly one database")
            axes[1].set_ylabel("papers")
            fig.tight_layout()
            pdf.savefig(fig, bbox_inches="tight")
            plt.close(fig)

        # Standalone PNG of the coverage chart for quick inspection.
        fig, ax = plt.subplots(figsize=(7.2, 4.2))
        merged_counts = [next((p for p in papers if True), None) is not None] if papers else []
        per = coverage.get("per_source", {})
        labels = list(per)
        raw = [per[k].get("raw_records", 0) for k in labels]
        ax.bar(labels, raw, color="#3b6fa0")
        ax.set_title("raw records per database (before dedup)")
        for i, v in enumerate(raw):
            ax.text(i, v, str(v), ha="center", va="bottom", fontsize=9)
        fig.tight_layout()
        fig.savefig(png_path, dpi=140)
        plt.close(fig)
        previews.update({"pdf": os.path.relpath(pdf_path, os.path.dirname(out_dir)) if False else pdf_path,
                         "png": png_path, "rendered": True})
    except Exception as exc:  # noqa: BLE001
        previews["error"] = f"preview rendering failed: {exc}"
    return previews


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #

def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Multi-database literature search")
    parser.add_argument("--input", default="/input/case.json")
    parser.add_argument("--out", default="/app/output")
    parser.add_argument("--work", default="/app/work")
    parser.add_argument("--per-page", type=int, default=25)
    parser.add_argument("--mailto", default=os.environ.get("SEARCH_CONTACT_EMAIL"))
    parser.add_argument("--offline", action="store_true", help="use a local fixture instead of the network")
    parser.add_argument("--fixture", default=None,
                        help="canonical fixture path for --offline (default: examples/offline-fixture.json)")
    parser.add_argument("--source-responses", default=None,
                        help="directory or JSON file of organizer-provided RAW database responses "
                             "(Crossref / Europe PMC / OpenAlex / publisher); runs network-free on "
                             "this material instead of issuing live queries")
    parser.add_argument("--no-crosslink", action="store_true", help="disable DOI cross-linking")
    parser.add_argument("--crosslink-cap", type=int, default=12,
                        help="max DOIs to resolve in Crossref for cross-source merging")
    args = parser.parse_args(argv)

    started_at = utc_now()
    os.makedirs(args.out, exist_ok=True)
    os.makedirs(args.work, exist_ok=True)

    if not os.path.exists(args.input):
        result = {"case_id": "missing-case-input", "status": "failed",
                  "error": f"case file not found: {args.input}"}
        with open(os.path.join(args.out, "result.json"), "w", encoding="utf-8") as handle:
            json.dump(result, handle, ensure_ascii=False, indent=2)
        print(json.dumps({"status": "failed", "error": result["error"]}))
        return 2

    case = load_case(args.input)
    task_text = read_task_md(os.path.dirname(os.path.abspath(args.input)) or "/input")
    case_id = str(case.get("case_id") or case.get("id") or "").strip()
    if not case_id:
        case_id = "case-" + hashlib.sha256(json.dumps(case, sort_keys=True).encode()).hexdigest()[:12]

    contract = case.get("output_contract")
    topic = resolve_topic(case, task_text) or "multi-database literature search"
    databases = resolve_databases(case)
    per_page = int(_first(case, LIMIT_KEYS) or args.per_page)
    per_page = max(1, min(per_page, 100))
    query_plan = sources.build_query_plan(topic, _as_list(_first(case, QUERY_KEYS)))

    retrieved_at = utc_now()
    source_bound = False
    source_bound_origin = ""
    material: Dict[str, Any] = {}
    if args.source_responses:
        try:
            import import_responses  # noqa: F401
        except ImportError:
            import_responses = None  # type: ignore
        if import_responses is None:
            result = {"case_id": case_id, "status": "failed",
                      "error": "import_responses module not found; cannot run source-bound"}
            with open(os.path.join(args.out, "result.json"), "w", encoding="utf-8") as handle:
                json.dump(result, handle, ensure_ascii=False, indent=2)
            print(json.dumps({"status": "failed", "error": result["error"]}))
            return 2
        run = run_source_bound(args.source_responses, query_plan, databases, retrieved_at)
        source_bound = True
        source_bound_origin = args.source_responses
    elif args.offline:
        fixture = args.fixture or os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                               "..", "examples", "offline-fixture.json")
        run = _offline_run(fixture, query_plan, databases, retrieved_at)
    else:
        # Source-bound cases ship local raw responses; when the case file declares
        # them, or they are discoverable under the input directory / the
        # environment/resources.yaml manifest, prefer them over a live query.
        material = {}
        hits: List[str] = []
        import import_responses
        declared = import_responses.declares_material(case)
        try:
            material, hits = import_responses.ingest_case(
                case, os.path.dirname(os.path.abspath(args.input)))
        except Exception as exc:
            declared = True
            material = {"_errors": {"provenance": [
                {"file": "local input", "error": type(exc).__name__}]}}
        discovered = any(h.startswith(("local-discovered:", "resources.yaml(")) for h in hits)
        if declared or discovered or any(entry.get("records") for name, entry in material.items()
                                          if name != "_errors"):
            run = run_source_bound_material(material, query_plan, databases, retrieved_at)
            source_bound = True
            source_bound_origin = ("local /input material (network-free)" if discovered
                                   else "case-declared material (network-free)")
        else:
            run = run_queries(databases, query_plan, per_page, args.mailto,
                              os.environ.get("OPENALEX_API_KEY"),
                              os.environ.get("NCBI_API_KEY"), retrieved_at)

    envelopes = run["envelopes"]
    records = run["records"]

    # Source-bound material can carry publisher/other buckets beyond the resolved
    # adapter list; make them first-class sources for coverage and provenance.
    if source_bound:
        for env in envelopes:
            if env.source not in databases and env.status in ("ok", "partial") and env.records:
                databases.append(env.source)

    unavailable = case.get("unavailable")
    if source_bound and isinstance(unavailable, dict):
        for name, reason in unavailable.items():
            # Case declarations are evidence, never pretend we made a request.
            prior = next((e for e in envelopes if e.source == name and not e.ok), None)
            if prior is None:
                prior = sources.SourceEnvelope(source=name, ok=False, status="failed",
                                               query="", request_url="local:case/unavailable")
                envelopes.append(prior)
            prior.request_url = "local:case/unavailable"
            prior.error = f"Declared unavailable in case: {reason}"
            code = re.search(r"\b[45]\d{2}\b", str(reason))
            if code:
                prior.http_status = int(code.group())

    cross_linked: List[Dict[str, Any]] = []
    if not args.offline and not source_bound and not args.no_crosslink:
        cross_linked = cross_link_dois(records, databases, args.mailto,
                                       cap=args.crosslink_cap, retrieved_at=retrieved_at)
        records = records + cross_linked

    source_audit = []
    for env in envelopes:
        if env.request_url == "local:case/unavailable":
            origin = "case_declaration"
        elif source_bound or args.offline:
            origin = "local_import" if env.records else "local_missing"
        else:
            origin = "network" if env.attempts else "unattempted"
        source_audit.append(dict(env.to_audit(), origin=origin))
    search_attempts = sum(a["attempts"] for a in source_audit)
    imports = sum(a["origin"] == "local_import" for a in source_audit)
    declarations = sum(a["origin"] == "case_declaration" for a in source_audit)

    evidence_path = os.path.join(args.out, "evidence.jsonl")
    with open(evidence_path, "w", encoding="utf-8") as handle:
        for envelope, audit in zip(envelopes, source_audit):
            for raw in envelope.records:
                handle.write(json.dumps({"type": "record", "record": raw},
                                        ensure_ascii=False) + "\n")
            handle.write(json.dumps({"type": "request" if audit["origin"] == "network" else audit["origin"], "audit": audit},
                                    ensure_ascii=False) + "\n")
        for raw in cross_linked:
            handle.write(json.dumps({"type": "cross_link_record", "record": raw},
                                    ensure_ascii=False) + "\n")

    clusters, edges, review_queue = linker.resolve(records)
    merged = [linker.merge_cluster(cluster, records) for cluster in clusters]
    for paper in merged:
        paper["relevance"] = relevance(paper, topic)
    merged.sort(key=lambda p: (-p["relevance"]["relevance_score"],
                               str(p.get("title") or "")))

    primary_first = re.search(
        r"\bprimary (?:research|studies|articles) (?:first|before reviews?|over reviews?)\b"
        r"|(?:优先.{0,4}原始研究|原始研究优先|综述置后)", topic, re.I)
    if primary_first:
        for paper in merged:
            review = bool(re.search(r"\breviews?\b|综述", paper.get("type") or "", re.I)
                          or re.search(r"\breview (?:of|on)\b|\bsystematic review\b|综述",
                                       paper.get("title") or "", re.I))
            paper["relevance"]["review_deprioritized"] = review
        merged.sort(key=lambda p: p["relevance"]["review_deprioritized"])

    coverage = linker.coverage_report(records, merged, databases)
    failed = [a for a in source_audit if a["status"] in ("failed", "skipped")]
    responded = {a["source"] for a in source_audit if a["status"] in ("ok", "partial")}
    missing_dbs = [db for db in databases if db not in responded]

    raw_count = len(records)
    duplicate_reduction = round(100 * (1 - len(merged) / raw_count), 2) if raw_count else 0.0

    if not merged:
        status = "empty_result"
    elif failed or missing_dbs or run.get("material_errors"):
        status = "partial"
    else:
        status = "success"

    uncertainties: List[Dict[str, Any]] = []
    for problem in run.get("material_errors", []):
        uncertainties.append({"kind": "material_unavailable", "source": problem["source"],
                              "detail": problem["error"], "impact": "local input incomplete"})
    for audit in failed:
        uncertainties.append({
            "kind": "source_unavailable",
            "source": audit["source"],
            "detail": audit.get("error") or "no response",
            "http_status": audit.get("http_status"),
            "impact": "coverage for this database is absent; recall for its exclusive holdings is unknown",
        })
    for name, reason in coverage.get("systematic_field_gaps", {}).items():
        uncertainties.append({"kind": "systematic_field_gap", "field": name, "detail": reason})
    if review_queue:
        uncertainties.append({
            "kind": "merge_needs_review",
            "count": len(review_queue),
            "detail": "clusters merged on fuzzy title+year evidence require human arbitration",
        })
    if not (case.get("output_contract")):
        uncertainties.append({
            "kind": "contract_missing",
            "detail": "the case supplied no output_contract; result.json uses the canonical "
                      "schema and cannot be validated against an external contract",
        })

    merged_records = []
    for index, paper in enumerate(merged, start=1):
        merged_records.append({
            "rank": index,
            "record_id": f"rec-{index:03d}",
            **paper,
        })

    summary = {
        "case_id": case_id,
        "status": status,
        "topic": topic,
        "source_bound": source_bound,
        "search_network_attempts": search_attempts,
        "source_bound_origin": source_bound_origin or None,
        "databases_requested": databases,
        "databases_responded": sorted(responded),
        "databases_missing": missing_dbs,
        "query_plan": query_plan,
        "raw_record_count": raw_count,
        "merged_record_count": len(merged),
        "duplicate_reduction_pct": duplicate_reduction,
        "duplicates_merged": raw_count - len(merged),
        "started_at": started_at,
        "finished_at": utc_now(),
    }
    import_state_meta = material.get("_import_state") or {}
    if import_state_meta:
        summary["incremental_import"] = {
            "states": import_state_meta.get("hits") or [],
            "existing_records": import_state_meta.get("existing_records", 0),
            "imported_records": import_state_meta.get("new_records", 0),
            "merged_records": len(merged),
            "state_merged_records": sum(
                1 for paper in merged
                if "import_state" in (paper.get("ingest_origins") or [])),
        }

    payload: Dict[str, Any] = {
        "case_id": case_id,
        "status": status,
        "topic": topic,
        "summary": summary,
        "records": merged_records,
        "queries": [{"source": e.source, "query": e.query, "request_url": e.request_url,
                     "status": e.status, "http_status": e.http_status,
                     "returned": len(e.records), "origin": a["origin"]} for e, a in zip(envelopes, source_audit)],
        "query_log": source_audit,
        "source_status": source_audit,
        "sources": source_audit,
        "cross_linking": {
            "enabled": not args.no_crosslink and not args.offline and not source_bound,
            "provider": "crossref",
            "records_resolved": len(cross_linked),
            "cap": args.crosslink_cap,
            "purpose": "resolve DOIs reported by other databases so DOI-priority entity "
                       "resolution fires even when relevance rankings do not overlap",
        },
        "coverage": coverage,
        "deduplication": {
            "strategy": "union-find over DOI > PMID > PMCID > OpenAlex ID > normalized "
                        "title+year fuzzy (>=0.90 similarity, +/-1 year)",
            "keys": ["doi", "pmid", "pmcid", "openalex_id", "title+year"],
            "raw_records": raw_count,
            "merged_records": len(merged),
            "clusters_with_multiple_sources": sum(1 for p in merged if len(p.get("sources") or []) > 1),
            "edges": [edge.__dict__ for edge in edges],
            "review_queue": review_queue,
        },
        "duplicates": [p for p in merged if (p.get("duplicate_count") or 0) > 1],
        "conflicts": [{"record_id": p.get("record_id"), "title": p.get("title"),
                       "conflicts": p.get("field_conflicts")}
                      for p in merged_records if p.get("field_conflicts")],
        "review_queue": review_queue,
        "uncertainties": uncertainties,
        "missing_material": [{"source": a["source"], "error": a.get("error")} for a in failed] + run.get("material_errors", []),
        "gaps": [{"source": a["source"], "status": a["status"], "error": a.get("error")}
                 for a in source_audit if a["status"] != "ok"] + [
                     {"record_id": p["record_id"], "status": "missing_metadata",
                      "fields": missing}
                     for p in merged_records
                     for missing in [[f for f in ("doi", "journal", "abstract", "authors", "year")
                                      if not p.get(f)]] if missing],
        "metrics": {
            "raw_records": raw_count,
            "merged_records": len(merged),
            "duplicate_reduction_pct": duplicate_reduction,
            "source_count": len(responded),
            "single_source_only": coverage["single_source_only"]["count"],
            "records_with_doi": sum(1 for p in merged if p.get("doi")),
            "records_with_abstract": sum(1 for p in merged if p.get("abstract")),
        },
        "changes": [
            f"Read actual case file {os.path.basename(args.input)}." + (" Read task.md." if task_text else ""),
            f"Planned {len(query_plan)} query variant(s) per database "
            f"({len(databases)} databases), each with its own syntax.",
            f"Search network attempts (excluding DOI enrichment): {search_attempts}. Local imports: {imports}. Case declarations: {declarations}. Failed or skipped entries: {len(failed)}.",
            "Normalized every source record into one canonical schema before comparison.",
            f"Resolved {raw_count} raw records into {len(merged)} unique papers "
            f"({duplicate_reduction}% duplicate reduction).",
            "Recorded per-field winning source and every conflicting alternative.",
            f"Cross-linked {len(cross_linked)} DOI(s) from other databases in Crossref "
            f"to make identifier-based merging fire across relevance rankings.",
            "Wrote evidence.jsonl with one audit line per source entry and per raw record.",
        ],
        "run": {
            "started_at": started_at,
            "finished_at": utc_now(),
            "budget": {"max_seconds": 900, "per_page": per_page,
                       "databases": databases, "query_variants": len(query_plan)},
            "contract_source": "input/case.json output_contract" if contract else "none",
        },
        "limitations": [
            "Without a curated gold set, ranking is a transparent screening aid, not a "
            "validated recall/precision estimate; no nDCG is claimed.",
            "Databases that failed are reported as coverage gaps; their exclusive holdings "
            "are unknown rather than assumed absent.",
            "Only metadata/abstracts are compared; no full text is downloaded or parsed.",
        ],
    }

    payload["previews"] = write_previews(args.out, summary, merged_records, coverage, source_audit)
    payload["artifacts"] = {
        "result_json": os.path.join(args.out, "result.json"),
        "evidence_jsonl": evidence_path,
        "pdf_preview": payload["previews"].get("pdf"),
        "png_preview": payload["previews"].get("png"),
    }

    final = apply_contract(payload, contract)
    validation = validate_contract(final, contract)
    final["validation"] = validation
    if contract and validation.get("valid") is False:
        final["status"] = "partial" if final.get("records") else "contract_invalid"

    with open(os.path.join(args.out, "result.json"), "w", encoding="utf-8") as handle:
        json.dump(final, handle, ensure_ascii=False, indent=2)

    # A compact, human-readable companion report.
    with open(os.path.join(args.out, "report.md"), "w", encoding="utf-8") as handle:
        handle.write(f"# Multi-database search report — {case_id}\n\n")
        handle.write(f"- status: **{final['status']}**\n- topic: {topic}\n")
        handle.write(f"- databases requested: {', '.join(databases)}\n")
        handle.write(f"- sources with results: {', '.join(sorted(responded)) or 'none'}\n")
        handle.write(f"- raw records: {raw_count}; unique papers: {len(merged)} "
                     f"({duplicate_reduction}% duplicate reduction)\n\n")
        handle.write(f"- Search network attempts (excluding DOI enrichment): {search_attempts}\n\n")
        handle.write("## Source status\n\n| source | origin | status | http | returned | error |\n|-|-|-|-|-|-|\n")
        for audit in source_audit:
            handle.write(f"| {audit['source']} | {audit['origin']} | {audit['status']} | {audit['http_status']} | "
                         f"{audit['returned']} | {(audit.get('error') or '')[:80]} |\n")
        handle.write("\n## Top records\n\n")
        for paper in merged_records[:15]:
            handle.write(f"{paper['rank']}. **{paper.get('title')}** ({paper.get('year')}) — "
                         f"{', '.join(paper.get('sources') or [])}\n")
            handle.write(f"   - doi: {paper.get('doi')}; pmid: {paper.get('pmid')}; "
                         f"identity: {paper.get('identity_key')}\n")
        handle.write("\n## Honest gaps\n\n")
        for item in uncertainties:
            handle.write(f"- {item.get('kind')}: {item.get('detail')}\n")
        handle.write("\n## Validation\n\n")
        handle.write(f"- {validation.get('detail')}\n")

    print(json.dumps({"status": final["status"], "case_id": case_id,
                      "raw": raw_count, "merged": len(merged),
                      "sources": sorted(responded), "validation": validation},
                     ensure_ascii=False))
    return 0 if final["status"] in ("success", "partial", "empty_result") else 1


def _offline_run(fixture_path: str, query_plan: List[str], databases: List[str],
                 retrieved_at: str) -> Dict[str, Any]:
    """Deterministic replay used by the offline self-test (no network)."""
    with open(fixture_path, "r", encoding="utf-8") as handle:
        fixture = json.load(handle)
    envelopes = []
    records = []
    for source in databases:
        entry = fixture.get(source)
        if not entry:
            envelopes.append(sources.SourceEnvelope(
                source=source, ok=False, status="failed", query=query_plan[0],
                request_url="offline:fixture", error="no fixture entry for this source"))
            continue
        envelope = sources.SourceEnvelope(
            source=source, ok=True, status="ok", query=query_plan[0],
            request_url=f"offline:fixture/{source}", http_status=None,
            attempts=0, hit_count=len(entry["records"]))
        for raw in entry["records"]:
            envelope.records.append({**raw, "source": source})
        envelopes.append(envelope)
        for raw in envelope.records:
            records.append(linker.normalize_record(raw, query_plan[0], retrieved_at))
    return {"envelopes": envelopes, "records": records}


def run_source_bound(path: str, query_plan: List[str], databases: List[str],
                     retrieved_at: str) -> Dict[str, Any]:
    """Ingest organizer-provided RAW responses from a file/dir and run network-free.

    This is the 2026-12 "source-bound" path: the case ships actual Crossref /
    Europe PMC / publisher responses locally, and no live remote coverage is
    claimed. import_responses normalizes the raw shapes into the same canonical
    records the live adapters produce, then the shared linker pipeline runs
    unchanged.
    """
    import import_responses
    material = import_responses.ingest_path(path)
    return _source_bound_material(material, query_plan, databases, retrieved_at, path)


def run_source_bound_material(material: Dict[str, Any], query_plan: List[str],
                              databases: List[str], retrieved_at: str) -> Dict[str, Any]:
    """Variant of run_source_bound for material already extracted from the case."""
    return _source_bound_material(material, query_plan, databases, retrieved_at,
                                  "case-declared material")


def _source_bound_material(material: Dict[str, Any], query_plan: List[str],
                           databases: List[str], retrieved_at: str,
                           origin: str) -> Dict[str, Any]:
    envelopes: List[sources.SourceEnvelope] = []
    records: List[Dict[str, Any]] = []
    errors = material.get("_errors", {})
    error_notes = errors.get("provenance", [])
    # Join every material bucket that actually carries records — Crossref, Europe
    # PMC, OpenAlex *and* any publisher/other source — then append the requested
    # databases that have no local material so they surface as explicit gaps.
    present_sources = [s for s, entry in material.items()
                       if s != "_errors" and entry.get("records")]
    sources_for_run = list(databases)
    for s in present_sources:
        if s not in sources_for_run:
            sources_for_run.append(s)
    for source in sources_for_run:
        entry = material.get(source)
        if not entry or not (entry.get("records") or entry.get("provenance")):
            detail = "no usable local records for this source"
            if error_notes:
                detail += "; ingest errors: " + "; ".join(
                    str(e.get("file")) + ":" + str(e.get("error")) for e in error_notes)
            envelopes.append(sources.SourceEnvelope(
                source=source, ok=False, status="failed", query=query_plan[0],
                request_url=f"local:{origin}", error=detail))
            continue
        envelope = sources.SourceEnvelope(
            source=source, ok=True, status="ok", query=query_plan[0],
            request_url=f"local:{origin}/{source}", http_status=None,
            attempts=0, hit_count=len(entry["records"]),
            notes=[f"imported {p.get('records')} records from {p.get('file')}"
                   for p in entry.get("provenance", []) if p.get("file")])
        for raw in entry["records"]:
            envelope.records.append({**raw, "source": source})
        envelopes.append(envelope)
        for raw in envelope.records:
            records.append(linker.normalize_record(raw, query_plan[0], retrieved_at))
    return {"envelopes": envelopes, "records": records,
            "material_errors": [{"source": e.get("file") or origin, "error": e.get("error")}
                                for e in error_notes]}


if __name__ == "__main__":
    raise SystemExit(main())
