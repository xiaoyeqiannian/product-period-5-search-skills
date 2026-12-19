"""Offline ingestion of organizer-provided "source-bound" database responses.

The 2026-12 edition of challenge-5c918ff0 ships the fixed cases with *actual*
Crossref / Europe PMC / publisher responses as local material (task.md
"Actual source-bound search cases": "actual Crossref/EuropePMC/publisher
responses ... organizer-local incremental import states ... No live remote
coverage"). The live adapters in sources.py do HTTP + parsing in one step, and
the only offline path (joinsearch._offline_run) reads an already-normalized
canonical fixture, so a case that supplies RAW responses cannot be consumed by
either path as-is.

This module turns local raw response files into the SAME canonical record shape
the live adapters emit, so linker.py (normalize -> dedup -> merge -> provenance)
runs unchanged and network-free. It never invents data: a shape it cannot
recognize is reported in the provenance notes and skipped, not guessed.

Canonical record fields (mirrors sources.search_* output, which linker
normalize_record() then consumes): source, source_id, doi, pmid, pmcid, title,
authors, journal, year, date, type, volume, issue, pages, abstract, cited_by,
references, mesh, is_open_access, in_pubmed, raw_ref.
"""

from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, List, Optional, Tuple


# --------------------------------------------------------------------------- #
# Small parsers shared with sources.py semantics (kept identical on purpose)
# --------------------------------------------------------------------------- #

def _strip_jats(text: Optional[str]) -> Optional[str]:
    if not text:
        return None
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text)).strip() or None


def _invert_abstract(index: Optional[Dict[str, List[int]]]) -> Optional[str]:
    """OpenAlex ships abstracts as an inverted index; rebuild the text."""
    if not index:
        return None
    slots: List[Tuple[int, str]] = []
    for word, positions in index.items():
        for pos in positions or []:
            slots.append((pos, word))
    if not slots:
        return None
    slots.sort(key=lambda pair: pair[0])
    return " ".join(word for _, word in slots)


def _join_pages(biblio: Dict[str, Any]) -> Optional[str]:
    first, last = biblio.get("first_page"), biblio.get("last_page")
    if first and last:
        return f"{first}-{last}"
    return first or last or None


def _epmc_type(item: Dict[str, Any]) -> Optional[str]:
    types = (item.get("pubTypeList") or {}).get("pubType") or []
    if isinstance(types, str):
        types = [types]
    if not types and isinstance(item.get("pubType"), str):
        types = [item.get("pubType")]
    if types:
        return str(types[0]).lower().replace(" ", "_")
    return item.get("source")


def _reference_strings(value: Any) -> List[str]:
    """Coerce any reference-list shape into a de-duplicated list of strings.

    The 2026-12 source-bound cases ship a "real retained reference graph"
    (task.md); the outbound citation/reference lists must survive the import.
    Reference objects keep their DOI/PMID/id first, then an unstructured citation
    or a title, so the edge survives even when the provider carries no identifier
    on the reference. Missing stays [], never invented.
    """
    if value is None:
        return []
    if isinstance(value, dict):
        for key in ("reference", "references", "citations", "cited_references"):
            if isinstance(value.get(key), list):
                value = value[key]
                break
        else:
            value = [value]
    if isinstance(value, str):
        parts = re.split(r"[\r\n;]+", value)
        value = [p.strip() for p in parts if p.strip()]
    if not isinstance(value, (list, tuple)):
        return []
    out: List[str] = []
    for entry in value:
        s = None
        if isinstance(entry, str):
            s = entry.strip()
        elif isinstance(entry, dict):
            s = _scalar(entry.get("doi") or entry.get("DOI") or entry.get("pmid")
                        or entry.get("id") or entry.get("url")
                        or entry.get("unstructured") or entry.get("title")
                        or entry.get("key"))
        if s and s not in out:
            out.append(s)
    return out


def _crossref_references(item: Dict[str, Any]) -> List[str]:
    refs: List[str] = []
    for r in item.get("reference", []) or []:
        if not isinstance(r, dict):
            continue
        doi = r.get("DOI")
        unstructured = _strip_jats(r.get("unstructured"))
        title = r.get("article-title")
        year = r.get("year")
        key = r.get("key")
        s = doi or unstructured or ((f"{title} ({year})".strip()) if (title or year) else None) or key
        if s and s not in refs:
            refs.append(s)
    return refs


def _epmc_references(item: Dict[str, Any]) -> List[str]:
    refs: List[str] = []
    for r in ((item.get("referenceList") or {}).get("reference")) or []:
        if not isinstance(r, dict):
            continue
        cit = r.get("citation") if isinstance(r.get("citation"), dict) else r
        # The reference-list entry `id` here is the list index ("B1", "1", …), not
        # an identifier of the referenced work, so it ranks LAST. A citation's own
        # DOI/PMID/title/authorString is the real bibliographic edge.
        s = (cit.get("doi") or cit.get("pmid") or cit.get("title")
             or cit.get("unstructured") or cit.get("authorString") or r.get("id"))
        if s and str(s).strip() not in refs:
            refs.append(str(s).strip())
    return refs


# --------------------------------------------------------------------------- #
# First-class raw-shape parsers (network-free equivalents of sources.search_*)
# --------------------------------------------------------------------------- #

def records_from_openalex(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for work in payload.get("results", []) or []:
        authors = []
        author_details = []
        for authorship in work.get("authorships", []) or []:
            author = authorship.get("author") or {}
            name = (author.get("display_name") if isinstance(author, dict) else None) \
                or authorship.get("raw_author_name") \
                or (author.get("name") if isinstance(author, dict) else None)
            if name:
                clean = str(name).strip()
                details = _author_identity_ids(author) if isinstance(author, dict) else {}
                authors.append(clean)
                author_details.append({"name": clean, "ids": details})
        loc = work.get("primary_location") or {}
        src = (loc.get("source") or {}) if isinstance(loc, dict) else {}
        ids = work.get("ids") or {}
        biblio = (work.get("biblio") if isinstance(work.get("biblio"), dict) else None) \
            or (loc.get("biblio") if isinstance(loc, dict) and isinstance(loc.get("biblio"), dict) else {})
        oa = work.get("open_access")
        is_oa = oa.get("is_oa") if isinstance(oa, dict) else None
        if is_oa is None:
            is_oa = work.get("is_oa")
        out.append({
            "source": "openalex",
            "source_id": work.get("id"),
            "doi": work.get("doi") or ids.get("doi"),
            "pmid": ids.get("pmid"),
            "pmcid": ids.get("pmcid"),
            "title": work.get("title") or work.get("display_name"),
            "authors": authors,
            "author_details": author_details,
            "journal": src.get("display_name") or (work.get("host_venue") or {}).get("display_name"),
            "year": work.get("publication_year"),
            "date": work.get("publication_date"),
            "type": work.get("type"),
            "volume": biblio.get("volume"),
            "issue": biblio.get("issue"),
            "pages": _join_pages(biblio),
            "abstract": _invert_abstract(work.get("abstract_inverted_index")),
            "cited_by": work.get("cited_by_count"),
            "is_open_access": is_oa,
            "references": [str(w) for w in (work.get("referenced_works") or [])],
            "raw_ref": f"openalex:works/{str(work.get('id', '')).rsplit('/', 1)[-1]}",
        })
    return out


def _crossref_date_parts(item: Dict[str, Any]) -> List[Any]:
    for key in ("issued", "published-print", "published-online", "published", "created"):
        block = item.get(key)
        if isinstance(block, dict):
            parts = (block.get("date-parts") or [[None]])[0]
            if parts and parts[0]:
                return parts
    return [None]


def _crossref_title(item: Dict[str, Any]) -> Optional[str]:
    titles = item.get("title") or []
    main = _scalar(titles[0]) if titles else None
    subtitles = item.get("subtitle") or []
    if isinstance(subtitles, str):
        subtitles = [subtitles]
    extras = [str(s).strip() for s in subtitles if _scalar(s) not in (None, "")]
    if not main:
        return extras[0] if extras else None
    main_text = str(main).strip()
    for extra in extras:
        if extra and extra.lower() not in main_text.lower():
            main_text = f"{main_text}: {extra}"
    return main_text or None


def records_from_crossref(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    message = payload.get("message") or {}
    items: List[Dict[str, Any]] = message.get("items") or payload.get("items") or []
    out: List[Dict[str, Any]] = []
    for item in items:
        authors, author_details = _author_names_and_details(item.get("author"))
        parts = _crossref_date_parts(item)
        year = parts[0] if parts else None
        out.append({
            "source": "crossref",
            "source_id": item.get("DOI"),
            "doi": item.get("DOI"),
            "pmid": None,
            "pmcid": None,
            "title": _crossref_title(item),
            "authors": authors,
            "author_details": author_details,
            "journal": (item.get("container-title") or [None])[0],
            "year": year,
            "date": "-".join(str(p).zfill(2) for p in parts) if parts and parts[0] else None,
            "type": item.get("type"),
            "volume": item.get("volume"),
            "issue": item.get("issue"),
            "pages": item.get("page") or item.get("article-number"),
            "abstract": _strip_jats(item.get("abstract")),
            "cited_by": item.get("is-referenced-by-count"),
            "references": _crossref_references(item),
            "raw_ref": f"crossref:works/{item.get('DOI')}",
        })
    return out


def records_from_europepmc(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    items = (payload.get("resultList") or {}).get("result", []) or payload.get("result", []) or []
    out: List[Dict[str, Any]] = []
    for item in items:
        journal_info = item.get("journalInfo") or {}
        jinfo_journal = journal_info.get("journal") or {}
        top_journal = item.get("journal") if isinstance(item.get("journal"), dict) else {}
        journal = (jinfo_journal.get("title") if isinstance(jinfo_journal, dict) else None) \
            or (jinfo_journal.get("medlineAbbreviation") if isinstance(jinfo_journal, dict) else None) \
            or _scalar(item.get("journalTitle")) \
            or _scalar(top_journal.get("title")) \
            or _scalar(top_journal.get("medlineAbbreviation")) \
            or _scalar(item.get("journal"))
        authors = []
        raw_authors = (item.get("authorList") or {}).get("author", []) or []
        if isinstance(raw_authors, dict):
            raw_authors = [raw_authors]
        for author in raw_authors:
            if not isinstance(author, dict):
                continue
            name = author.get("fullName") or " ".join(
                p for p in [author.get("firstName"), author.get("lastName")] if p)
            if name:
                authors.append(name.strip())
        if not authors and item.get("authorString"):
            authors = [name.rstrip(".").strip() for name in
                       _split_author_string(str(item.get("authorString")))
                       if name.rstrip(".").strip()]
        pmid = item.get("pmid")
        if pmid in (None, "") and item.get("source") == "MED":
            id_text = str(item.get("id") or "").strip()
            if id_text.isdigit():
                pmid = id_text
        year = item.get("pubYear")
        if year in (None, ""):
            date_text = item.get("firstPublicationDate") or item.get("electronicPublicationDate")
            match = re.search(r"(1[6-9]\d{2}|20\d{2}|21\d{2})", str(date_text or ""))
            year = match.group(1) if match else None
        out.append({
            "source": "europepmc",
            "source_id": item.get("id"),
            "doi": item.get("doi"),
            "pmid": pmid,
            "pmcid": item.get("pmcid"),
            "title": item.get("title"),
            "authors": authors,
            "journal": journal,
            "year": year,
            "date": item.get("firstPublicationDate"),
            "type": _epmc_type(item),
            "volume": journal_info.get("volume") if isinstance(journal_info, dict) else None,
            "issue": journal_info.get("issue") if isinstance(journal_info, dict) else None,
            "pages": item.get("pageInfo"),
            "abstract": item.get("abstractText"),
            "cited_by": item.get("citedByCount"),
            "mesh": [m.get("descriptorName") for m in
                     (item.get("meshHeadingList") or {}).get("meshHeading", []) or []
                     if m.get("descriptorName")],
            "is_open_access": item.get("isOpenAccess"),
            "in_pubmed": item.get("source") == "MED",
            "references": _epmc_references(item),
            "raw_ref": f"europepmc:{item.get('source')}/{item.get('id')}",
        })
        if out and out[-1]["volume"] in (None, ""):
            out[-1]["volume"] = item.get("volume")
        if out and out[-1]["issue"] in (None, ""):
            out[-1]["issue"] = item.get("issue")
    return out


# --------------------------------------------------------------------------- #
# Generic / publisher records (best-effort, honest about uncertainty)
# --------------------------------------------------------------------------- #
#
# The 2026-12 source-bound cases ship "actual Crossref/EuropePMC/publisher
# responses" (task.md). Crossref / Europe PMC / OpenAlex have dedicated parsers
# above; anything else (IEEE, Elsevier ScienceDirect/Scopus, Springer Nature,
# PLOS, Semantic Scholar, arXiv, PubMed esummary, OA aggregators, Elasticsearch-
# style doc stores) reaches this block. Real publishers vary widely, so this
# block maps each shape by NAMED alias only and never invents a value: a field
# that is absent stays None, and anything without at least one identifier or a
# title is not a record.

_DOI_RE = re.compile(r"10\.\d{4,9}/\S+", re.IGNORECASE)


def _looks_like_doi(value: Any) -> bool:
    return isinstance(value, str) and bool(_DOI_RE.match(value.strip()))


def _scalar(value: Any) -> Any:
    """Collapse {'#text':...}/{'value':...}/single-item-list wrappers to a scalar."""
    if isinstance(value, (list, tuple)):
        for item in value:
            got = _scalar(item)
            if got not in (None, ""):
                return got
        return None
    if isinstance(value, dict):
        if value.get("#text") not in (None, ""):
            return value["#text"]
        # value/_value/text are the explicit scalar wrappers; title/name/label are
        # the object-valued scalar carriers used by Dimensions (`journal: {"title":
        # ..., "id": ...}`), Lens, OpenCitations and other providers that model a
        # field as an object rather than a string. Unwrap them recursively so a
        # journal/title that arrives as `{"title": "Nature"}` is not silently lost
        # (the old behaviour returned None because only the wrapper keys were
        # checked). Nothing is invented from an unrelated key: the key must be named.
        for key in ("value", "_value", "text", "title", "name", "label"):
            if key in value and value[key] not in (None, ""):
                return _scalar(value[key])
        return None
    if value == "":
        return None
    return value


_GENERIC_KEYS = {
    "doi": ("doi", "DOI", "article_doi", "paper_doi", "prism:doi", "prismDOI"),
    "pmid": ("pmid", "PMID", "pubmed_id"),
    "pmcid": ("pmcid", "PMCID", "pmc_id"),
    "title": ("title", "name", "display_name", "article_title", "articleTitle",
              "dc:title", "headline", "document_title"),
    "journal": ("journal", "journal_name", "journalName", "venue", "source_title",
                "publicationName", "prism:publicationName",
                "dc:source", "container_title", "container-title", "source",
                "booktitle", "journal_title"),
    "year": ("year", "publication_year", "pubYear", "pub_year"),
    "abstract": ("abstract", "summary", "description", "abstractText", "abstract_text",
                 "prism:abstract", "dc:description"),
    "type": ("type", "doc_type", "publication_type", "document_type", "genre",
             "prism:aggregationType", "aggregation_type"),
}

_DATE_KEYS = ("date", "publication_date", "publicationDate", "coverDate",
              "prism:coverDate", "pubdate", "published", "issued")


def _pick(doc: Dict[str, Any], keys: Tuple[str, ...]) -> Any:
    for key in keys:
        if key in doc and doc[key] not in (None, ""):
            return doc[key]
    return None


def _present(doc: Dict[str, Any], keys: Tuple[str, ...]) -> Any:
    """Like _pick but preserves explicit falsy values (0, False)."""
    for key in keys:
        if key in doc and doc[key] is not None and doc[key] != "":
            return doc[key]
    return None


def _author_from_dict(author: Dict[str, Any]) -> Optional[str]:
    """One author entry -> a single name string (never concatenates silently)."""
    if not isinstance(author, dict):
        return None
    for key in ("name", "full_name", "fullName", "display_name", "creator",
                "indexedName"):
        value = _scalar(author.get(key))
        if value not in (None, ""):
            return str(value).strip()
    given = _scalar(author.get("given_name") or author.get("givenName")
                    or author.get("given") or author.get("given-name")
                    or author.get("first") or author.get("firstName")
                    or author.get("forename") or author.get("first_name")
                    or author.get("given_names"))
    family = _scalar(author.get("family_name") or author.get("familyName")
                     or author.get("family") or author.get("surname")
                     or author.get("last") or author.get("lastName")
                     or author.get("last_name") or author.get("second_name"))
    suffix = _scalar(author.get("suffix") or author.get("name_suffix")
                     or author.get("suffix_name"))
    if given and family:
        base = f"{given} {family}".strip()
    elif family:
        base = str(family).strip()
    elif given:
        base = str(given).strip()
    else:
        return None
    if suffix:
        suffix_text = str(suffix).strip()
        if suffix_text and suffix_text.lower() not in base.lower().split():
            base = f"{base} {suffix_text}"
    return base


_ORCID_RE = re.compile(r"\b(\d{4}-\d{4}-\d{4}-\d{3}[\dXx])\b")
_AUTHOR_PARTICLES = {
    "van", "von", "de", "del", "della", "der", "den", "di", "da", "das", "dos",
    "du", "la", "le", "el", "al", "bin", "ibn", "ter", "ten", "op", "zu", "zur",
}


def _author_identity_ids(author: Dict[str, Any]) -> Dict[str, str]:
    """Collect stable author identifiers from a publisher/contributor object.

    Identifiers only come from named keys (or an OpenAlex-style A-id under a
    generic id key); a bare numeric id is never guessed to be an ORCID/Scopus
    id. Values are preserved verbatim (ORCID normalised to the bare 16-char
    form, upper-cased check digit).
    """
    ids: Dict[str, str] = {}
    containers: List[Dict[str, Any]] = [author]
    for key in ("ids", "identifiers", "externalIds", "external_ids"):
        nested = author.get(key)
        if isinstance(nested, dict):
            containers.append(nested)

    def put(kind: str, raw: Any) -> None:
        value = _scalar(raw)
        if value in (None, ""):
            return
        text = str(value).strip()
        if text and kind not in ids:
            ids[kind] = text

    for container in containers:
        for key in ("orcid", "ORCID", "orcid_id", "orcidId", "orcid-id"):
            raw = container.get(key)
            if raw in (None, ""):
                continue
            text = str(_scalar(raw) or "").strip()
            if not text:
                continue
            match = _ORCID_RE.search(text)
            ids.setdefault("orcid", match.group(1).upper() if match else text)
        for key in ("scopus", "scopus_authid", "scopusAuthId", "scopus_author_id",
                    "scopusId", "scopus_id", "authid", "authId"):
            put("scopus", container.get(key))
        for key in ("researcher_id", "researcherId", "researcherID"):
            put("researcher_id", container.get(key))
        for key in ("dimensions_id", "dimensionsId", "dimensions_author_id"):
            put("dimensions", container.get(key))
        for key in ("openalex_id", "openalexId", "openalex_author_id"):
            put("openalex", container.get(key))
        generic_author_id = None
        for key in ("id", "author_id", "authorId"):
            raw = _scalar(container.get(key))
            if not isinstance(raw, str):
                continue
            text = raw.strip()
            if "openalex.org/A" in text or re.fullmatch(r"A[1-9]\d*", text):
                ids.setdefault("openalex", text)
                if key == "authorId":
                    generic_author_id = text
        if "semantic_scholar" not in ids:
            for key in ("semantic_scholar_author_id", "semanticScholarAuthorId",
                        "s2_author_id", "authorId"):
                raw = _scalar(container.get(key))
                if raw in (None, "") or str(raw).strip() == generic_author_id:
                    continue
                put("semantic_scholar", raw)
                break
    return ids


def _looks_inverted_name(text: str) -> bool:
    """True for 'Family, Given' (single comma), false for 'A. Author, B. Author'."""
    if text.count(",") != 1:
        return False
    family, given = [part.strip() for part in text.split(",", 1)]
    if not family or not given:
        return False
    family_tokens = family.split()
    given_tokens = given.split()
    if not family_tokens or not given_tokens or len(given_tokens) > 3:
        return False
    if family_tokens[0].endswith("."):
        return False  # "A. Author" is a full name, not a surname
    if len(family_tokens) == 1:
        return True
    if len(family_tokens) <= 3 and family_tokens[0].lower() in _AUTHOR_PARTICLES:
        return True
    return False


def _split_author_string(value: str) -> List[str]:
    text = value.strip()
    if not text:
        return []
    if ";" in text:
        pieces = [piece.strip() for piece in text.split(";") if piece.strip()]
    elif "," in text:
        if _looks_inverted_name(text):
            pieces = [text]
        else:
            pieces = [piece.strip() for piece in re.split(r",\s*", text) if piece.strip()]
    elif "\n" in text:
        pieces = [piece.strip() for piece in text.splitlines() if piece.strip()]
    else:
        pieces = [text]
    out: List[str] = []
    for piece in pieces:
        if _looks_inverted_name(piece):
            family, given = [part.strip() for part in piece.split(",", 1)]
            piece = f"{given} {family}".strip()
        out.append(piece)
    return out


def _author_items(value: Any) -> List[Any]:
    if value is None:
        return []
    if isinstance(value, dict):
        for key in ("author", "authors", "authorList", "author_list", "creator",
                    "creators", "contributors", "contributor"):
            nested = value.get(key)
            if isinstance(nested, (list, dict, str)):
                return _author_items(nested)
        return [value]
    if isinstance(value, str):
        return _split_author_string(value)
    if isinstance(value, (list, tuple)):
        out: List[Any] = []
        for entry in value:
            if isinstance(entry, str):
                out.extend(_split_author_string(entry))
            elif isinstance(entry, dict) and _author_from_dict(entry) is None:
                wrapped = None
                for key in ("author", "authors", "authorList", "author_list",
                            "creator", "creators", "contributors", "contributor"):
                    nested = entry.get(key)
                    if isinstance(nested, (list, dict, str)):
                        wrapped = nested
                        break
                if wrapped is not None:
                    out.extend(_author_items(wrapped))
                else:
                    out.append(entry)
            else:
                out.append(entry)
        return out
    return [value]


def _author_names_and_details(value: Any) -> Tuple[List[str], List[Dict[str, Any]]]:
    """Extract ordered author names plus their identifiers.

    Order is the source's signature order. An identical name is collapsed only
    when it carries no distinguishing identifier or repeats a known identity;
    two homonyms with different ORCID/Scopus/S2/OpenAlex ids are both kept.
    """
    names: List[str] = []
    details: List[Dict[str, Any]] = []
    seen_ids: Dict[str, set] = {}
    for entry in _author_items(value):
        name = None
        ids: Dict[str, str] = {}
        if isinstance(entry, str):
            name = entry.strip()
        elif isinstance(entry, dict):
            name = _author_from_dict(entry)
            ids = _author_identity_ids(entry)
        if not name:
            continue
        key = re.sub(r"\s+", " ", name).strip()
        fresh = {f"{kind}:{val}" for kind, val in ids.items()}
        if key in names:
            prior = seen_ids.get(key) or set()
            if not fresh:
                continue
            if prior and (fresh & prior):
                continue
        names.append(key)
        details.append({"name": key, "ids": ids})
        seen_ids.setdefault(key, set()).update(fresh)
    return names, details


def _author_names(value: Any) -> List[str]:
    """Extract ordered author name strings from any common shape.

    Accepts a single string ("A. Author, B. Author" / "A. Author; B. Author" /
    "Family, Given"), a list of strings, a list of dicts (IEEE full_name,
    Elsevier given-name/surname, Springer creator, Crossref/Semantic-Scholar
    given+family), or {authorList: {author: [...]}}.
    """
    return _author_names_and_details(value)[0]


def _ids_from_doc(doc: Dict[str, Any]) -> Dict[str, Optional[str]]:
    """DOI/PMID/PMCID from flat keys, externalIds and articleids in priority order."""
    ids = {
        "doi": _scalar(_pick(doc, _GENERIC_KEYS["doi"])),
        "pmid": _scalar(_pick(doc, _GENERIC_KEYS["pmid"])),
        "pmcid": _scalar(_pick(doc, _GENERIC_KEYS["pmcid"])),
    }
    ext = doc.get("externalIds") or doc.get("external_ids")
    if isinstance(ext, dict):
        ids["doi"] = ids["doi"] or _scalar(ext.get("DOI") or ext.get("doi"))
        ids["pmid"] = ids["pmid"] or _scalar(ext.get("PubMed") or ext.get("PMID"))
        ids["pmcid"] = ids["pmcid"] or _scalar(ext.get("PubMedCentral") or ext.get("PMCID"))
    articleids = doc.get("articleids") or doc.get("articleIds")
    if isinstance(articleids, list):
        for aid in articleids:
            if not isinstance(aid, dict):
                continue
            idtype = str(aid.get("idtype") or aid.get("idType") or "").strip().lower()
            val = aid.get("value") or aid.get("id")
            if not val:
                continue
            if idtype == "doi" and not ids["doi"]:
                ids["doi"] = val
            elif idtype in ("pubmed", "pmid") and not ids["pmid"]:
                ids["pmid"] = val
            elif idtype in ("pmc", "pmcid", "pubmedcentral") and not ids["pmcid"]:
                ids["pmcid"] = val
    ident = doc.get("identifier") or doc.get("identifiers")
    if isinstance(ident, dict):
        ids["doi"] = ids["doi"] or _pick(ident, ("doi", "DOI", "value", "id"))
    elif _looks_like_doi(ident):
        ids["doi"] = ids["doi"] or ident
    return ids


def _year_value(doc: Dict[str, Any]) -> Any:
    year = _scalar(_pick(doc, _GENERIC_KEYS["year"]))
    if year is not None:
        return year
    issued = doc.get("issued")
    if isinstance(issued, dict):
        parts = issued.get("date-parts") or [[None]]
        if parts and parts[0]:
            return parts[0][0]
    if isinstance(issued, str):
        return issued
    return _scalar(_pick(doc, _DATE_KEYS))  # e.g. "2016-01-01": linker.norm_year parses it


def _date_value(doc: Dict[str, Any]) -> Optional[str]:
    direct = _scalar(_pick(doc, _DATE_KEYS))
    if direct is None:
        return None
    text = _scalar(direct)
    return str(text) if text is not None else None


def _pages_value(doc: Dict[str, Any]) -> Any:
    for key in ("pages", "page", "prism:pageRange", "pageRange", "page_range"):
        if doc.get(key) not in (None, ""):
            return _scalar(doc[key])
    start = _scalar(doc.get("start_page") or doc.get("startPage")
                    or doc.get("startingPage") or doc.get("first_page"))
    end = _scalar(doc.get("end_page") or doc.get("endPage")
                  or doc.get("endingPage") or doc.get("last_page"))
    if start and end:
        return f"{start}-{end}"
    return start or end or None


# `publication_title` is provider-specific and is therefore NOT a blanket alias for
# either title or journal: Elsevier/ScienceDirect uses it as the ARTICLE title
# (with `publicationName` as the journal), while IEEE Xplore uses it as the VENUE
# (with `article_title`/`title` as the article). The old behaviour copied it into
# both fields, so an Elsevier record ended up with the article title written into
# `journal` and the true container name silently dropped. Resolve it by the
# provider's other specific keys instead; the value is never dropped, and the
# assignment is deterministic.
_TITLE_ONLY_KEYS = ("title", "name", "display_name", "article_title", "articleTitle",
                    "dc:title", "headline", "document_title")
_JOURNAL_ONLY_KEYS = ("journal", "journal_name", "journalName", "venue", "source_title",
                      "publicationName", "prism:publicationName", "dc:source",
                      "container_title", "container-title", "booktitle", "journal_title")


def _resolve_publication_title(data: Dict[str, Any], title: Any, journal: Any) -> Tuple[Any, Any]:
    pub_title = _scalar(data.get("publication_title"))
    if pub_title in (None, ""):
        return title, journal
    title_set = _scalar(_pick(data, _TITLE_ONLY_KEYS)) not in (None, "")
    journal_set = _scalar(_pick(data, _JOURNAL_ONLY_KEYS)) not in (None, "")
    if title_set and not journal_set:
        # IEEE Xplore shape: a specific article-title key exists, so the venue is
        # carried by publication_title.
        return title, journal if journal not in (None, "") else pub_title
    if not title_set and journal_set:
        # Elsevier/ScienceDirect shape: a specific journal key exists, so the
        # article title is carried by publication_title.
        return title if title not in (None, "") else pub_title, journal
    if not title_set and not journal_set:
        # Lone publication_title: its most common single-value meaning is the
        # article/document title, so it is kept as title and never duplicated into
        # journal.
        return title if title not in (None, "") else pub_title, journal
    # Both specific keys present: publication_title is a redundant alias. Keep the
    # specific keys (they are strictly more precise); nothing is lost.
    return title, journal


def records_from_generic(doc: Any, source: str) -> List[Dict[str, Any]]:
    """Best-effort mapping of a publisher/unknown record into canonical shape.

    Never invents identifiers: fields that are absent stay None. A bare metadata
    dict with neither an identifier nor a title is not a record (skipped, not
    guessed).
    """
    if isinstance(doc, list):
        records: List[Dict[str, Any]] = []
        for entry in doc:
            records.extend(records_from_generic(entry, source))
        return records
    if not isinstance(doc, dict):
        return []
    doc = _unwrap(doc)
    if not isinstance(doc, dict):
        return []
    data = dict(doc)

    authors_value = None
    for key in ("authors", "author", "creators", "dc:creator", "contributors",
                "contributor", "authorList"):
        if key in data and data[key] not in (None, ""):
            authors_value = data[key]
            break
    authors, author_details = _author_names_and_details(authors_value)
    supplied_details = data.get("author_details")
    if isinstance(supplied_details, list) and any(
            isinstance(detail, dict) and detail.get("ids") for detail in supplied_details):
        # State/persisted records may already carry parsed author identifiers.
        author_details = supplied_details

    ids = _ids_from_doc(data)
    year = _year_value(data)
    title = _scalar(_pick(data, _GENERIC_KEYS["title"]))
    journal = _scalar(_pick(data, _GENERIC_KEYS["journal"]))
    if isinstance(journal, (list, tuple)):
        journal = _scalar(journal)
    title, journal = _resolve_publication_title(data, title, journal)
    volume = _scalar(data.get("volume") or data.get("prism:volume"))
    issue = _scalar(data.get("issue") or data.get("prism:issueIdentifier")
                    or data.get("issueIdentifier"))
    source_id = data.get("source_id") or data.get("paperId") or data.get("id") \
        or data.get("eid") or ids["doi"]

    record = {
        "source": source,
        "source_id": _scalar(source_id),
        "doi": ids["doi"],
        "pmid": ids["pmid"],
        "pmcid": ids["pmcid"],
        "title": title,
        "authors": authors,
        "author_details": author_details,
        "journal": journal,
        "year": year,
        "date": _date_value(data),
        "type": _scalar(_pick(data, _GENERIC_KEYS["type"])),
        "volume": volume,
        "issue": issue,
        "pages": _pages_value(data),
        "abstract": _scalar(_pick(data, _GENERIC_KEYS["abstract"])),
        "cited_by": _scalar(_present(data, ("cited_by", "citedByCount", "citationCount",
                                            "is-referenced-by-count"))),
        "references": _reference_strings(data.get("references") or data.get("reference")
                                         or data.get("citations") or data.get("cited_references")
                                         or data.get("reference_list") or data.get("references_list")),
        "mesh": data.get("mesh") or [],
        "is_open_access": _scalar(_present(data, ("is_open_access", "isOpenAccess",
                                                  "is_oa", "openAccess"))),
        "in_pubmed": data.get("in_pubmed"),
        "raw_ref": data.get("raw_ref") or f"{source}:{_scalar(source_id) or ids['doi'] or title}",
    }
    # A bare metadata dict with neither an identifier nor a title is not a record.
    if record["doi"] is None and record["title"] is None and record["pmid"] is None \
            and record["pmcid"] is None:
        return []
    return [record]


def _unwrap(doc: Any) -> Any:
    """Unwrap document-store wrappers ({"_source": {...}} / {"_doc": {...}})."""
    if isinstance(doc, dict):
        for key in ("_source", "_doc", "fields"):
            if isinstance(doc.get(key), dict):
                return doc[key]
    return doc


def _looks_like_openalex(doc: Dict[str, Any]) -> bool:
    results = doc.get("results")
    if not isinstance(results, list) or not results:
        return False
    first = results[0] if results else None
    if not isinstance(first, dict):
        return False
    return ("authorships" in first or "abstract_inverted_index" in first
            or str(first.get("id") or "").startswith("https://openalex.org/"))


def _container_list(doc: Dict[str, Any]) -> Optional[List[Any]]:
    """Find the record list inside common wrapper envelopes (pagination/API/doc-store)."""
    for key in ("records", "articles", "entries", "documents", "entry",
                "publications", "works", "papers"):
        if isinstance(doc.get(key), list):
            return doc[key]
    sr = doc.get("search-results") or doc.get("searchResults")
    if isinstance(sr, dict) and isinstance(sr.get("entry"), list):
        return sr["entry"]
    data = doc.get("data")
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in ("documents", "records", "items", "entries", "results"):
            if isinstance(data.get(key), list):
                return data[key]
    hits = doc.get("hits")
    if isinstance(hits, dict) and isinstance(hits.get("hits"), list):
        return hits["hits"]
    if isinstance(hits, list):
        return hits
    # PubMed esummary: {"result": {"uids": [...], "<pmid>": {...}}}
    result = doc.get("result")
    if isinstance(result, dict) and isinstance(result.get("uids"), list):
        return [result[x] for x in result["uids"] if isinstance(result.get(x), dict)]
    return None


def _value_looks_like_container(value: Any) -> bool:
    if isinstance(value, list):
        return True
    if isinstance(value, dict):
        return _container_list(value) is not None
    return False


def _envelope_sources(doc: Dict[str, Any], allow_paths=False) -> List[str]:
    """Detect a {source_name: response} envelope without mistaking a record for one.

    A map is an envelope only when it has no direct title/DOI/abstract keys AND
    either (a) carries a known source name, or (b) has >=2 source-like values.
    This lets arbitrary source names (publisher/nature/elsevier/springer/ieee/
    scopus/semantic_scholar/...) be ingested without dropping single records.
    """
    if not isinstance(doc, dict) or not doc:
        return []
    _KNOWN = {"crossref", "europepmc", "europe_pmc", "epmc", "openalex", "pubmed",
              "pubmed_esummary", "publisher"}
    if any(k in doc for k in ("title", "doi", "DOI", "abstract", "abstractText",
                              "summary", "authors", "author", "creators",
                              "articleTitle", "dc:title", "headline")):
        return []
    out: List[str] = []
    for key, value in doc.items():
        if key in _KNOWN and allow_paths and isinstance(value, str) and "://" not in value and (
                value.lower().endswith((".json", ".jsonl", ".ndjson"))):
            out.append(key)
        elif key in _KNOWN and isinstance(value, (dict, list)):
            out.append(key)
        elif isinstance(value, (dict, list)) and _value_looks_like_container(value):
            out.append(key)
    if len(out) >= 2 or (len(out) == 1 and out[0] in _KNOWN):
        return out
    return []


# --------------------------------------------------------------------------- #
# Shape classification
# --------------------------------------------------------------------------- #

def classify(doc: Any, source_hint: Optional[str] = None) -> Tuple[Optional[str], List[Dict[str, Any]]]:
    """Classify one parsed JSON document into (source, canonical records)."""
    if isinstance(doc, list):
        # A list of raw records: route by hint or generic.
        merged: List[Dict[str, Any]] = []
        for entry in doc:
            merged.extend(records_from_generic(entry, source_hint or "publisher"))
        return (source_hint or "publisher"), merged
    if not isinstance(doc, dict):
        return None, []

    has_message_items = isinstance(doc.get("message"), dict) and isinstance(doc["message"].get("items"), list)
    has_items = isinstance(doc.get("items"), list)
    has_results = isinstance(doc.get("results"), list)
    has_result_list = isinstance(doc.get("resultList"), dict) and isinstance(doc["resultList"].get("result"), list)
    has_result = isinstance(doc.get("result"), list)

    if has_result_list or has_result:
        return "europepmc", records_from_europepmc(doc)
    if has_results and _looks_like_openalex(doc):
        return "openalex", records_from_openalex(doc)
    if has_message_items or has_items:
        return "crossref", records_from_crossref(doc)

    # Publisher / doc-store containers and pagination envelopes.
    container = _container_list(doc)
    if container is not None:
        source = source_hint or "publisher"
        merged: List[Dict[str, Any]] = []
        for entry in container:
            merged.extend(records_from_generic(entry, source))
        return source, merged

    # Generic single/dict record.
    source = source_hint or "publisher"
    return source, records_from_generic(doc, source)


def _source_from_filename(name: str) -> Optional[str]:
    lowered = name.lower()
    if "crossref" in lowered or "cr_" in lowered or lowered.startswith("cross"):
        return "crossref"
    if "europepmc" in lowered or "europe_pmc" in lowered or "epmc" in lowered:
        return "europepmc"
    if "openalex" in lowered or "open_alex" in lowered:
        return "openalex"
    if "pubmed" in lowered or "pub_med" in lowered:
        return "pubmed"
    if "publisher" in lowered or "pub_" in lowered:
        return "publisher"
    return None


def _load_json(path: str) -> Any:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def _merge_into(bucket: Dict[str, Dict[str, Any]], source: str, records: List[Dict[str, Any]],
                origin: str, *, allow_empty=False) -> int:
    if not records and not allow_empty:
        return 0
    entry = bucket.setdefault(source, {"records": [], "provenance": []})
    entry["records"].extend(records)
    entry["provenance"].append({"file": origin, "records": len(records)})
    return len(records)


def ingest_path(path: str, source_hint: Optional[str] = None) -> Dict[str, Dict[str, Any]]:
    """Read declared files with the same line handling as local discovery."""
    bucket: Dict[str, Dict[str, Any]] = {}
    if os.path.isdir(path):
        for name in sorted(os.listdir(path)):
            if not name.startswith(".") and name.lower().endswith((".json", ".jsonl", ".ndjson")):
                _ingest_local_file(os.path.join(path, name), name, bucket, source_hint)
    elif os.path.isfile(path):
        _ingest_local_file(path, os.path.basename(path), bucket, source_hint)
    return bucket


def _empty_response(doc):
    if isinstance(doc, list):
        return not doc
    if not isinstance(doc, dict) or doc.get("error") or doc.get("errors"):
        return False
    for key, items in (("message", "items"), ("resultList", "result")):
        if isinstance(doc.get(key), dict) and doc[key].get(items) == []:
            return True
    return any(doc.get(k) == [] for k in ("results", "items", "result", "records"))


def _ingest_doc(bucket: Dict[str, Dict[str, Any]], doc: Any, source_hint: Optional[str],
                origin: str) -> None:
    """Handle both envelope documents ({source: {...}}) and single-response documents."""
    if isinstance(doc, dict):
        envelope_keys = _envelope_sources(doc)
        if envelope_keys:
            for key in envelope_keys:
                canonical_source = {"europe_pmc": "europepmc", "epmc": "europepmc",
                                    "pubmed_esummary": "pubmed"}.get(key, key)
                sub = doc[key]
                if _empty_response(sub):
                    _merge_into(bucket, canonical_source, [], origin, allow_empty=True)
                    continue
                # Each envelope value may carry {"records":[...]} (canonical) or a raw shape.
                if isinstance(sub, dict):
                    if "records" in sub and isinstance(sub["records"], list):
                        _merge_into(bucket, canonical_source, sub["records"], origin)
                    else:
                        _, recs = classify(sub, canonical_source)
                        _merge_into(bucket, canonical_source, recs, origin)
                else:
                    _, recs = classify(sub, canonical_source)
                    _merge_into(bucket, canonical_source, recs, origin)
            return
    source, records = classify(doc, source_hint)
    if source and (records or (_empty_response(doc) and (source_hint or source != "publisher"))):
        _merge_into(bucket, source, records, origin, allow_empty=True)


_DISCOVERY_CASE_KEYS = ("materials", "resources", "files", "inputs", "documents",
                        "attachments", "local_responses", "raw_responses",
                        "responses_dir", "response_files", "material", "artifacts",
                        "data_files", "local_files")

_RESOURCE_YAML_BASENAMES = ("environment/resources.yaml", "environment/resources.yml",
                            "resources.yaml", "resources.yml")

_SKIP_JSON_NAMES = {"case.json", "task.json", "task.jsonl", "result.json",
                    "evidence.jsonl", "manifest.json", "resources.yaml",
                    "resources.yml", "index.json", "metadata.json"}

_SKIP_DIR_NAMES = {"__pycache__", "output", "outputs", "work", "node_modules",
                   ".git", "skills"}


def _resource_yaml_paths(input_dir: Optional[str]) -> List[str]:
    bases: List[str] = []
    if input_dir:
        bases.extend([input_dir, os.path.dirname(input_dir)])
    bases.append(os.getcwd())
    found: List[str] = []
    for base in bases:
        if not base:
            continue
        for rel in _RESOURCE_YAML_BASENAMES:
            path = os.path.normpath(os.path.join(base, rel))
            if path not in found and os.path.isfile(path):
                found.append(path)
    return found


def _yaml_scalar_pairs(text: str) -> List[Tuple[str, str]]:
    """Extract (key, scalar) pairs from YAML-ish text without requiring PyYAML.

    Covers `key: value`, nested indented maps, and `- item` lists, which is all
    the resource manifest needs (paths, file names, kinds). Values containing
    only a list/map opener (`:` with nothing after) are skipped.
    """
    pairs: List[Tuple[str, str]] = []
    response_indent = None
    for raw_line in text.splitlines():
        line = raw_line.split("#", 1)[0].rstrip()
        stripped = line.strip()
        if not stripped or stripped in ("---", "..."):
            continue
        indent = len(line) - len(line.lstrip())
        if response_indent is not None and indent <= response_indent and not stripped.startswith("- "):
            response_indent = None
        if stripped.startswith("- "):
            stripped = stripped[2:].strip()
        elif stripped == "-":
            continue
        if ":" in stripped:
            key, _, value = stripped.partition(":")
            key = key.strip().strip("'\"")
            value = value.strip().strip("'\"")
            if key in MATERIAL_KEYS and not value:
                response_indent = indent
            if value:
                pairs.append(("response_path" if response_indent is not None and key in _PATH_FIELDS else key, value))
        else:
            pairs.append(("response_path" if response_indent is not None else "", stripped.strip("'\"")))
    return pairs


_PATH_FIELDS = {"path", "file", "filename", "file_path", "filepath", "location", "local_path", "src"}


def _resource_candidates(yaml_path: str) -> List[Tuple[str, str]]:
    """Parse resources.yaml (PyYAML if present, tolerant key:value scan otherwise)."""
    try:
        text = open(yaml_path, "r", encoding="utf-8", errors="replace").read()
    except OSError:
        return []
    try:
        import yaml  # type: ignore
        loaded = yaml.safe_load(text)
        pairs: List[Tuple[str, str]] = []
        path_keys = {"path", "file", "filename", "file_path", "filepath", "location",
                     "local_path", "uri", "url", "href", "source", "src", "name", ""}

        def walk(node: Any, key_hint: str = "", response=False) -> None:
            if isinstance(node, dict):
                for key, value in node.items():
                    walk(value, str(key), response or key in MATERIAL_KEYS)
            elif isinstance(node, list):
                for item in node:
                    walk(item, key_hint, response)
            elif isinstance(node, (str, int, float)):
                if response and key_hint in _PATH_FIELDS | set(MATERIAL_KEYS):
                    pairs.append(("response_path", str(node)))
                elif key_hint.lower() in path_keys or "/" in str(node) or str(node).endswith(".json"):
                    pairs.append((key_hint, str(node)))

        walk(loaded)
        return pairs
    except Exception:  # noqa: BLE001 - PyYAML missing or manifest not strict YAML
        return _yaml_scalar_pairs(text)


def _resolve_local_candidate(value: str, bases: List[str]) -> Optional[str]:
    text = value.strip().strip("'\"")
    if not text:
        return None
    if text.startswith("file://"):
        text = text[len("file://"):]
    if text.startswith(("http://", "https://", "ftp://", "mailto:")):
        return None
    if os.path.isabs(text):
        return os.path.normpath(text) if os.path.exists(text) else None
    for base in bases:
        target = os.path.normpath(os.path.join(base, text))
        if os.path.exists(target):
            return target
    return None


def _collect_json_files(target: str, input_dir: str, seen: set, depth: int = 0) -> List[Tuple[str, str]]:
    """Return (absolute path, provenance label) for JSON/JSONL material files."""
    out: List[Tuple[str, str]] = []
    if os.path.isfile(target):
        if target in seen:
            return out
        base = os.path.basename(target).lower()
        if base in _SKIP_JSON_NAMES:
            return out
        if not base.endswith((".json", ".jsonl", ".ndjson")):
            return out
        seen.add(target)
        try:
            label = os.path.relpath(target, input_dir)
        except ValueError:
            label = target
        out.append((target, label))
        return out
    if os.path.isdir(target) and depth <= 3:
        try:
            entries = sorted(os.listdir(target))
        except OSError:
            return out
        for name in entries:
            if name.startswith(".") or name in _SKIP_DIR_NAMES:
                continue
            path = os.path.join(target, name)
            if os.path.islink(path):
                continue
            if os.path.isdir(path):
                out.extend(_collect_json_files(path, input_dir, seen, depth + 1))
            elif os.path.isfile(path):
                out.extend(_collect_json_files(path, input_dir, seen))
    return out


def _ingest_local_file(path: str, label: str, bucket: Dict[str, Dict[str, Any]],
                       source_hint: Optional[str] = None) -> int:
    before = sum(len(entry.get("records") or [])
                 for name, entry in bucket.items() if name != "_errors")
    if path.lower().endswith((".jsonl", ".ndjson")):
        try:
            with open(path, "rb") as stream:
                lines = stream.readlines()
        except OSError as exc:
            bucket.setdefault("_errors", {"records": [], "provenance": []})["provenance"] \
                  .append({"file": label, "error": str(exc)})
            return 0
        for number, line in enumerate(lines, 1):
            line = line.strip()
            if not line:
                continue
            try:
                doc = json.loads(line)
            except Exception as exc:  # noqa: BLE001
                bucket.setdefault("_errors", {"records": [], "provenance": []})["provenance"] \
                      .append({"file": f"{label}:{number}", "error": str(exc)})
                continue
            _ingest_doc(bucket, doc, source_hint or _source_from_filename(os.path.basename(path)),
                        f"{label}:{number}")
    else:
        try:
            doc = _load_json(path)
        except Exception as exc:  # noqa: BLE001
            bucket.setdefault("_errors", {"records": [], "provenance": []})["provenance"] \
                  .append({"file": label, "error": str(exc)})
            return 0
        _ingest_doc(bucket, doc, source_hint or _source_from_filename(os.path.basename(path)), label)
    after = sum(len(entry.get("records") or [])
                for name, entry in bucket.items() if name != "_errors")
    return after - before


def discover_local_material(case: Dict[str, Any], input_dir: Optional[str] = None
                            ) -> Tuple[Dict[str, Dict[str, Any]], List[str]]:
    """Find source-bound material when the case does not declare the six keys.

    Two independent, network-free discovery paths mirror task.md
    ("original input is /input/case.json and task.md ... Provided resources ...
    environment/resources.yaml"):
      1. resolve explicit/generic case keys (`materials`, `resources`, `files`,
         `inputs`, `documents`, `local_responses`, ...) as paths relative to
         the input directory;
      2. parse the resource manifest `environment/resources.yaml` and resolve
         every referenced local file/directory;
      3. as a last resort, scan the input directory tree for JSON/JSONL files
         that classify into known response shapes (`case.json`/`task.json`
         and output artifacts are skipped).
    Only documents that actually classify into records are kept; unreadable or
    unrecognised files are reported in `_errors`, never fabricated.
    """
    bucket: Dict[str, Dict[str, Any]] = {}
    hits: List[str] = []
    seen: set = set()
    bases: List[str] = []
    if input_dir:
        bases.extend([os.path.abspath(input_dir),
                      os.path.join(os.path.abspath(input_dir), "environment"),
                      os.path.dirname(os.path.abspath(input_dir))])
    bases.append(os.getcwd())

    # 1. Generic case keys (paths only; embedded dicts/lists without paths are
    #    still handled by the six-key path above).
    def handle_value(value: Any, label: str) -> None:
        if isinstance(value, str):
            target = _resolve_local_candidate(value, bases)
            if target:
                for path, rel in _collect_json_files(target, input_dir or os.getcwd(), seen):
                    if _ingest_local_file(path, rel, bucket) > 0:
                        hits.append(f"local-discovered: {label} -> {rel}")
        elif isinstance(value, list):
            for item in value:
                handle_value(item, label)
        elif isinstance(value, dict):
            for key, item in value.items():
                handle_value(item, f"{label}.{key}")

    for key in _DISCOVERY_CASE_KEYS:
        if key in case and case[key] is not None:
            handle_value(case[key], key)

    # 2. environment/resources.yaml manifest.
    for yaml_path in _resource_yaml_paths(input_dir):
        yaml_bases = [os.path.dirname(yaml_path)]
        if os.path.basename(os.path.dirname(yaml_path)) == "environment":
            yaml_bases.append(os.path.dirname(os.path.dirname(yaml_path)))
        yaml_bases.extend(bases)
        for key, value in _resource_candidates(yaml_path):
            if key and key.lower() not in {
                "path", "file", "filename", "file_path", "filepath", "location",
                "local_path", "uri", "url", "href", "source", "src", "name", "dir",
                "directory", "response_path", ""}:
                continue
            bound = (key == "response_path" and value.lower().endswith((".json", ".jsonl", ".ndjson"))
                     and ("://" not in value or value.startswith("file://")))
            target = _resolve_local_candidate(value, yaml_bases)
            if bound:
                hits.append(f"resources.yaml(response): {value}")
                if not target:
                    bucket.setdefault("_errors", {"records": [], "provenance": []})["provenance"].append(
                        {"file": value, "error": "declared local file missing"})
            if not target:
                continue
            for path, rel in _collect_json_files(target, input_dir or os.getcwd(), seen):
                if _ingest_local_file(path, rel, bucket) > 0:
                    hits.append(f"resources.yaml({os.path.basename(yaml_path)}): "
                                f"{rel}")

    # A manifest response defines the search scope even if empty or unreadable.
    if any(hit.startswith("resources.yaml(response):") for hit in hits):
        return bucket, hits
    # 3. Last-resort directory scan of the input tree.
    if input_dir and os.path.isdir(input_dir):
        for path, rel in _collect_json_files(input_dir, input_dir, seen):
            if _ingest_local_file(path, rel, bucket) > 0:
                hits.append(f"local-discovered: input-scan -> {rel}")
    return bucket, hits


MATERIAL_KEYS = ("source_responses", "responses", "local_sources",
                 "provided_responses", "database_responses", "source_bound")


def declares_material(case):
    return any(isinstance(case.get(key), (dict, list, str)) or case.get(key) is True
               for key in MATERIAL_KEYS + _IMPORT_STATE_KEYS)


def ingest_case(case: Dict[str, Any], input_dir: Optional[str] = None) -> Tuple[Dict[str, Dict[str, Any]], List[str]]:
    """Detect source-bound material declared by the case file.

    Recognised case keys (each may be a directory path, a file path, a list of
    paths, or an embedded dict/list of raw responses):
      source_responses, responses, local_sources, provided_responses,
      database_responses, source_bound

    Without a concrete response declaration, fall back to network-free local
    discovery (`discover_local_material`): generic material keys, the
    environment/resources.yaml manifest, and a JSON/JSONL scan of the input
    directory.
    """
    hits: List[str] = []
    bucket: Dict[str, Dict[str, Any]] = {}
    for key in MATERIAL_KEYS:
        value = case.get(key)
        if value is None:
            continue
        _ingest_case_value(bucket, value, input_dir, hits, key)
    # Empty responses and missing paths must not be filled from unrelated files.
    # A boolean source_bound flag alone still needs discovery.
    if not bucket and not hits:
        discovered, discovery_hits = discover_local_material(case, input_dir)
        if discovery_hits:
            _merge_into_bucket(bucket, discovered)
            hits.extend(discovery_hits)
    new_count = _bucket_record_count(bucket)
    state_bucket, state_hits = ingest_import_state(case, input_dir)
    existing_count = _bucket_record_count(state_bucket)
    if existing_count or "_errors" in state_bucket:
        _merge_into_bucket(bucket, state_bucket)
        hits.extend(state_hits)
    if existing_count:
        bucket["_import_state"] = {
            "hits": state_hits,
            "existing_records": existing_count,
            "new_records": new_count,
        }
    return bucket, hits


# --------------------------------------------------------------------------- #
# Organizer-local incremental import state (batch/state semantics)
# --------------------------------------------------------------------------- #

_IMPORT_STATE_KEYS = (
    "import_state", "import_states", "incremental_import_state",
    "incremental_import_states", "incremental_import", "incremental_imports",
    "organizer_import_state", "organizer_local_import_state",
    "organizer_local_incremental_import_states", "local_import_state",
    "prior_import_state", "previous_import_state", "previous_import",
    "previous_imports", "previous_state", "existing_state", "existing_records",
    "prior_records", "prior_state", "imported_state", "delta", "delta_records",
)

_STATE_META_KEYS = {
    "provenance", "metadata", "meta", "counts", "summary", "version", "schema",
    "created_at", "updated_at", "exported_at", "imported_at", "cursor", "next",
    "total", "page", "limit", "status", "count", "batch_id", "id", "query",
    "timestamp", "generated_at", "format", "type",
}

_STATE_RECORD_LIST_KEYS = (
    "records", "documents", "papers", "entries", "works", "publications",
    "articles", "existing", "prior", "imported", "batches", "imports",
    "items", "responses", "response",
)

_STATE_CONTAINER_KEYS = {
    "buckets", "sources", "databases", "material", "materials", "results",
    "data", "state", "delta", "records", "responses", "response",
}

_SOURCE_ALIASES = {
    "europe_pmc": "europepmc", "europe pmc": "europepmc", "epmc": "europepmc",
    "pubmed_esummary": "pubmed", "pubmed": "pubmed", "open_alex": "openalex",
    "crossref_api": "crossref", "publisher_response": "publisher",
    "publisher_responses": "publisher", "publishers": "publisher",
    "elsevier": "publisher", "springer": "publisher", "ieee": "publisher",
    "dimensions": "publisher", "semantic_scholar": "publisher",
    "semanticscholar": "publisher", "scopus": "publisher", "arxiv": "publisher",
    "nature": "publisher", "wiley": "publisher", "taylor_francis": "publisher",
}

_STATE_RECORD_KEYS = ("title", "doi", "DOI", "pmid", "PMID", "pmcid", "PMCID",
                      "source_id", "raw_ref", "articleTitle", "dc:title",
                      "display_name")


def _bucket_record_count(bucket: Dict[str, Dict[str, Any]]) -> int:
    return sum(len(entry.get("records") or []) for name, entry in bucket.items()
               if name not in ("_errors", "_import_state"))


def _normalize_state_source(name: Any) -> Optional[str]:
    if name in (None, ""):
        return None
    key = str(name).strip().lower().replace("-", "_")
    if key in _STATE_CONTAINER_KEYS:
        return None
    return _SOURCE_ALIASES.get(key, _SOURCE_ALIASES.get(key.replace("_", " "), key))


def _ingest_one_state_record(bucket: Dict[str, Dict[str, Any]], rec: Dict[str, Any],
                             hint: Optional[str], label: str) -> None:
    src = _normalize_state_source(rec.get("source") or rec.get("database") or hint) \
        or "publisher"
    # A previous result represents multiple source records. Keep the
    # evidence attached to one state item without inventing extra hits.
    origins = rec.get("sources")
    refs = rec.get("source_record_refs")
    if (isinstance(origins, list) and origins and isinstance(refs, list) and refs
            and all(isinstance(x, str) and x for x in origins + refs)
            and isinstance(rec.get("field_sources"), dict)):
        src = rec["field_sources"].get("title")
        if src not in origins:
            src = origins[0]
        item = dict(rec, source=src, raw_ref=refs[0], _prior=rec)
        _merge_into(bucket, src, [item], label)
        return
    # In a state row source identifies the database, not the venue.
    metadata = dict(rec)
    if isinstance(metadata.get("source"), str):
        metadata.pop("source")
    raws = records_from_generic([metadata], src)
    if raws:
        _merge_into(bucket, src, raws, label)
        return
    # Not a generic record? Let the raw-shape classifier try once.
    try:
        cls_src, recs = classify(rec, src)
    except Exception:  # noqa: BLE001
        cls_src, recs = None, []
    if recs:
        _merge_into(bucket, cls_src or src, recs, label)


def _ingest_state_payload(bucket: Dict[str, Dict[str, Any]], value: Any,
                          input_dir: Optional[str], hits: List[str], label: str,
                          source_hint: Optional[str] = None) -> None:
    if value is None or isinstance(value, (int, float, bool)):
        return
    if isinstance(value, str):
        bases = [os.path.abspath(input_dir)] if input_dir else []
        if input_dir:
            bases.append(os.path.dirname(os.path.abspath(input_dir)))
        bases.append(os.getcwd())
        target = _resolve_local_candidate(value, bases)
        if target:
            rel = target
            try:
                rel = os.path.relpath(target, input_dir) if input_dir else target
            except ValueError:
                pass
            hits.append(f"{label} -> {rel}")
            _merge_into_bucket(bucket, ingest_path(target))
        elif value.strip():
            bucket.setdefault("_errors", {"records": [], "provenance": []})["provenance"].append(
                {"file": value, "error": f"{label}: declared state file missing"})
        return
    if isinstance(value, list):
        for entry in value:
            _ingest_state_payload(bucket, entry, input_dir, hits, label, source_hint)
        return
    if not isinstance(value, dict):
        return
    hint = _normalize_state_source(source_hint)

    record_like = any(key in value for key in _STATE_RECORD_KEYS)
    list_keys = [key for key in _STATE_RECORD_LIST_KEYS if key in value
                 and isinstance(value[key], (list, dict))]
    raw_envelope = ("message" in value and isinstance(value.get("message"), dict)) \
        or "resultList" in value \
        or ("result" in value and isinstance(value.get("result"), list))
    if record_like and not list_keys and not raw_envelope:
        _ingest_one_state_record(bucket, value, hint, label)
        return
    if list_keys and not raw_envelope:
        for key in list_keys:
            _ingest_state_payload(bucket, value[key], input_dir, hits, label, hint)
        return
    # Raw response envelope / publisher container.
    try:
        src, recs = classify(value, hint)
    except Exception:  # noqa: BLE001
        src, recs = None, []
    if recs:
        _merge_into(bucket, src or hint or "publisher", recs, label)
        return
    # Bucket/source map: {source: raw_or_records}.
    children = [(key, child) for key, child in value.items()
                if key not in _STATE_META_KEYS and isinstance(child, (dict, list))]
    if children:
        for key, child in children:
            _ingest_state_payload(bucket, child, input_dir, hits, label,
                                  _normalize_state_source(key) or hint)
        return
    if record_like:
        _ingest_one_state_record(bucket, value, hint, label)


def ingest_import_state(case: Dict[str, Any], input_dir: Optional[str] = None
                        ) -> Tuple[Dict[str, Dict[str, Any]], List[str]]:
    """Load organizer-local incremental import state before merging new batches.

    Recognised keys cover singular/plural state names (`import_state`,
    `import_states`, `incremental_import_state`, `previous_import`, ...). A
    state may be a path, a list of records, a bucket map, a raw response
    envelope, or a container with `records`/`documents`/`batches`. Loaded
    records are tagged `ingest_origin=import_state` so the merge layer can keep
    state/batch provenance explicit; the ordinary linker resolves duplicates
    between the state and the new batch, making a repeated import idempotent.
    """
    bucket: Dict[str, Dict[str, Any]] = {}
    hits: List[str] = []
    for key in _IMPORT_STATE_KEYS:
        value = case.get(key)
        if value is None:
            continue
        before = _bucket_record_count(bucket)
        _ingest_state_payload(bucket, value, input_dir, hits, key)
        after = _bucket_record_count(bucket)
        if after > before:
            hits.append(f"{key}: {after - before} state records")
    for name, entry in bucket.items():
        if name in ("_errors", "_import_state"):
            continue
        for rec in entry.get("records") or []:
            rec["ingest_origin"] = "import_state"
        for provenance in entry.get("provenance") or []:
            provenance["origin"] = "import_state"
    return bucket, hits


def _ingest_case_value(bucket: Dict[str, Dict[str, Any]], value: Any, input_dir: Optional[str],
                       hits: List[str], label: str, source_hint=None) -> None:
    if isinstance(value, str):
        target = value
        if input_dir and not os.path.isabs(target):
            target = os.path.join(input_dir, target)
        if os.path.exists(target):
            hits.append(f"{label} -> {target}")
            _merge_into_bucket(bucket, ingest_path(target, source_hint))
        elif target:
            bucket.setdefault("_errors", {"records": [], "provenance": []})["provenance"].append(
                {"file": value, "error": "declared local file missing"})
    elif isinstance(value, list):
        if any(isinstance(item, str) or (isinstance(item, dict) and _envelope_sources(item))
               for item in value):
            for index, item in enumerate(value):
                _ingest_case_value(bucket, item, input_dir, hits, f"{label}[{index}]")
        else:
            _ingest_doc(bucket, value, None, label)
            hits.append(f"{label} (embedded list)")
    elif isinstance(value, dict):
        # Resolve file-valued source entries before classifying inline siblings.
        paths = {k: value[k] for k in _envelope_sources(value, allow_paths=True)
                 if isinstance(value[k], str)}
        if paths:
            for key, path in paths.items():
                source = {"epmc": "europepmc", "europe_pmc": "europepmc",
                          "pubmed_esummary": "pubmed"}.get(key, key)
                _ingest_case_value(bucket, path, input_dir, hits, f"{label}.{key}", source)
            value = {k: v for k, v in value.items() if k not in paths}
            if not value:
                return
        # Embedded raw responses, either {source: {...}} or a single source doc.
        _ingest_doc(bucket, value, None, label)
        hits.append(f"{label} (embedded dict)")


def _merge_into_bucket(bucket: Dict[str, Dict[str, Any]], other: Dict[str, Dict[str, Any]]) -> None:
    for source, entry in other.items():
        if source == "_errors":
            err = bucket.setdefault("_errors", {"records": [], "provenance": []})
            err["provenance"].extend(entry["provenance"])
            continue
        merged = bucket.setdefault(source, {"records": [], "provenance": []})
        merged["records"].extend(entry["records"])
        merged["provenance"].extend(entry["provenance"])


if __name__ == "__main__":
    import sys
    target = sys.argv[1] if len(sys.argv) > 1 else "."
    result = ingest_path(target)
    summary = {s: {"records": len(e["records"]),
                   "provenance": [(p.get("file"), p.get("records"), p.get("error")) for p in e["provenance"]]}
               for s, e in result.items()}
    print(json.dumps(summary, ensure_ascii=False, indent=2))
