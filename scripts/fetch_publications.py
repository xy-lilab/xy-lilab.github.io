#!/usr/bin/env python3
"""
Refresh publication metadata and fetch new PubMed papers for the Li Lab.

Before the new-paper search, missing abstracts on existing public entries are
backfilled from PubMed, PMC, OpenAlex, then Semantic Scholar. Abstracts are
never generated.

Filters:
  1. Affiliation: Xiangya Hospital OR Central South University
  2. Verify team correspondence or first-listed membership before display
  3. Only papers from 2020 onwards
  4. Skips duplicate PMIDs and DOIs

Output:
  - Backfills authoritative abstracts on existing BibTeX entries
  - Appends new BibTeX entries to _bibliography/papers.bib
  - Prints a summary of new papers found
  - Success exits zero. CI uses the bibliography diff to detect changes.
"""

import argparse
import html
import json
import re
import sys
import tempfile
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

from classify_paper import (
    classify as classify_paper,
    classify_type,
    classify_clinical_basic,
)

import jcr_lookup


def lookup_journal_metrics(issn, eissn, journal_name, journal_abbrev):
    """Resolve JCR impact factor + quartile from the committed Clarivate JCR
    data (scripts/data/jcr_2025.json, 2025 JIF), matching by ISSN then by
    journal name / abbreviation. Returns {} when the journal is not in JCR.
    """
    return jcr_lookup.lookup(issn, eissn, journal_name, journal_abbrev)

# ── Configuration ──

REPO_ROOT = Path(__file__).resolve().parent.parent
BIB_FILE = REPO_ROOT / "_bibliography" / "papers.bib"
MEMBERS_FILE = REPO_ROOT / "_data" / "members.yml"

PUBMED_ESEARCH = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi"
PUBMED_EFETCH = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
DOI_BIBTEX_URL = "https://doi.org/"
OPENALEX_WORKS = "https://api.openalex.org/works"
OPENALEX_EMAIL = "liji_xy@csu.edu.cn"
SEMANTIC_SCHOLAR_BATCH = "https://api.semanticscholar.org/graph/v1/paper/batch"

# Affiliation terms to match
AFFILIATIONS = [
    "Xiangya Hospital",
    "Central South University",
    "Hunan Key Laboratory of Aging Biology",
]

WEB_MIN_YEAR = 2020
MIN_YEAR = WEB_MIN_YEAR
SECONDARY_INDEX_EXCLUDED_PUBLICATION_TYPES = {
    "case_report",
    "correction",
    "editorial",
    "letter",
}
INVALID_ABSTRACT_PUBLICATION_TYPES = {"correction", "editorial", "letter"}
INVALID_ABSTRACT_PATTERNS = (
    ("correction notice", r"^\[?(?:this )?(?:corrects?|correction|erratum|corrigendum)\b"),
    ("letter body", r"^(?:dear editor|to the editor|dear sir)\b"),
    ("editorial body", r"^editorial on\b"),
    ("data-availability statement", r"^(?:data availability|the data (?:that )?support|data (?:are|is) available)\b"),
    ("publisher disclaimer", r"publisher is not responsible for the content or functionality"),
)


# ── Helpers ──

def load_member_names():
    """Load lab member English names from members.yml (simple YAML parse)."""
    text = MEMBERS_FILE.read_text(encoding="utf-8")
    names = []
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("name_en:"):
            name = line.split(":", 1)[1].strip().strip('"').strip("'")
            if name:
                names.append(name)
    return names


def load_existing_ids(text):
    """Extract all PMIDs and DOIs already in the .bib file."""
    pmids = set(re.findall(r"(?im)^\s*pmid\s*=\s*\{(\d+)\}", text))
    dois = {d.strip().lower() for d in re.findall(r"(?im)^\s*doi\s*=\s*\{([^}]+)\}", text)}
    return pmids, dois


def build_pubmed_query(members):
    """Search roster authors across the complete public publication window."""
    if not members:
        raise ValueError("No lab members loaded; refusing an unscoped search")
    author_terms = []
    for name in members:
        given, surname = name.rsplit(" ", 1)
        author_terms.append(f'"{surname} {given}"[Author]')
    authors = " OR ".join(author_terms)
    affiliations = " OR ".join(f'"{a}"[Affiliation]' for a in AFFILIATIONS)
    # Include students and other departmental groups outside the public roster.
    department = '("Xiangya Hospital"[Affiliation] AND dermatology[Affiliation])'
    aging = '("Hunan Key Laboratory of Aging Biology"[Affiliation] OR "Key Laboratory of Aging Biology of Hunan Province"[Affiliation])'
    return (f"((({authors}) AND ({affiliations})) OR {department} OR {aging}) "
            f"AND ({MIN_YEAR}:3000[Date - Publication])")


def pubmed_search(query, retmax=2000):
    """Return all matching PMIDs; retmax is a page size, not a total cap."""
    if not 1 <= retmax <= 10000:
        raise ValueError("PubMed page size must be between 1 and 10000")
    pmids = []
    total = None
    while total is None or len(pmids) < total:
        params = urllib.parse.urlencode({
            "db": "pubmed",
            "term": query,
            "retstart": len(pmids),
            "retmax": retmax,
            "retmode": "json",
            "sort": "pub date",
        })
        with urllib.request.urlopen(f"{PUBMED_ESEARCH}?{params}", timeout=30) as resp:
            data = json.loads(resp.read())
        result = data["esearchresult"]
        count = int(result["count"])
        if count > 10000:
            raise RuntimeError("PubMed search exceeds its 10000-ID limit; narrow the query")
        if total is not None and count != total:
            raise RuntimeError("PubMed result count changed during pagination; retry the search")
        total = count
        batch = result["idlist"]
        if len(batch) != min(retmax, total - len(pmids)):
            raise RuntimeError("PubMed returned an incomplete result page")
        pmids.extend(batch)
        if len(set(pmids)) != len(pmids):
            raise RuntimeError("PubMed returned duplicate IDs across result pages; retry the search")
        if len(pmids) < total:
            time.sleep(0.5)  # Stay below NCBI's unauthenticated rate limit.
    return pmids


def pubmed_fetch(pmids):
    """Fetch full records from PubMed for given PMIDs. Returns XML root."""
    params = urllib.parse.urlencode({
        "db": "pubmed",
        "id": ",".join(pmids),
        "retmode": "xml",
    })
    url = f"{PUBMED_EFETCH}?{params}"
    with urllib.request.urlopen(url, timeout=60) as resp:
        root = ET.fromstring(resp.read())
    returned = [item.text for item in root.findall("./PubmedArticle/MedlineCitation/PMID")]
    returned.extend(item.text for item in root.findall("./PubmedBookArticle/BookDocument/PMID"))
    if len(returned) != len(pmids) or set(returned) != set(pmids):
        raise RuntimeError("Incomplete or unexpected PubMed records; bibliography unchanged")
    return root


def normalize_text(value):
    """Collapse metadata whitespace and remove any residual markup."""
    value = html.unescape(value or "")
    # A pair of statistical comparisons such as "p < 0.05 and p > 0.01"
    # is not a tag. Keep inline scientific notation intact.
    value = re.sub(r"</?[A-Za-z][\w:.-]*(?:\s+[^<>]*)?/?>", "", value)
    return re.sub(r"\s+", " ", value).strip()


def extract_abstract_text(parent):
    """Join every labelled PubMed AbstractText section into one abstract."""
    sections = []
    for element in parent.findall(".//AbstractText"):
        text = normalize_text("".join(element.itertext()))
        if not text:
            continue
        label = normalize_text(element.get("Label", ""))
        if label and not text.upper().startswith(f"{label.upper()}:"):
            text = f"{label}: {text}"
        sections.append(text)
    return " ".join(sections)


def fetch_pmc_abstract(pmcid):
    """Fetch an abstract from a PMC full-text XML record."""
    params = urllib.parse.urlencode({
        "db": "pmc",
        "id": pmcid,
        "retmode": "xml",
    })
    try:
        with urllib.request.urlopen(f"{PUBMED_EFETCH}?{params}", timeout=30) as resp:
            root = ET.fromstring(resp.read())
    except Exception as exc:
        print(f"    Warning: PMC abstract lookup failed for {pmcid}: {exc}")
        return ""

    for abstract in root.findall(".//article-meta/abstract"):
        if abstract.get("abstract-type") in {"toc", "graphical", "executive-summary"}:
            continue
        parts = []
        title = normalize_text("".join(abstract.find("title").itertext())) if abstract.find("title") is not None else ""
        for paragraph in abstract.findall(".//p"):
            text = normalize_text("".join(paragraph.itertext()))
            if text:
                parts.append(text)
        result = " ".join(parts)
        if title and result and not result.upper().startswith(f"{title.upper()}:"):
            result = f"{title}: {result}"
        if result:
            return result
    return ""


def decode_openalex_abstract(inverted_index):
    """Reconstruct OpenAlex's position-indexed abstract representation."""
    if not inverted_index:
        return ""
    positioned_words = []
    for word, positions in inverted_index.items():
        positioned_words.extend((position, word) for position in positions)
    return normalize_text(" ".join(word for _, word in sorted(positioned_words)))


def fetch_openalex_abstract(doi):
    """Fetch an abstract from OpenAlex by exact DOI."""
    url = f"{OPENALEX_WORKS}/https://doi.org/{urllib.parse.quote(doi, safe='')}"
    if OPENALEX_EMAIL:
        url += f"?mailto={urllib.parse.quote(OPENALEX_EMAIL)}"
    try:
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read())
        return decode_openalex_abstract(data.get("abstract_inverted_index"))
    except Exception as exc:
        print(f"    Warning: OpenAlex abstract lookup failed for {doi}: {exc}")
        return ""


def secondary_index_fallback_allowed(entry):
    """Use secondary indexes only where their text is reliably abstract-like."""
    return (
        bool(entry["doi"])
        and entry["publication_type"] not in SECONDARY_INDEX_EXCLUDED_PUBLICATION_TYPES
    )


def abstract_rejection_reason(entry, abstract):
    """Explain why indexed text is not a genuine scholarly abstract."""
    publication_type = entry.get("publication_type", "").lower()
    if publication_type in INVALID_ABSTRACT_PUBLICATION_TYPES:
        return f"{publication_type} records do not carry formal abstracts"
    text = normalize_text(abstract)
    if not text:
        return "empty text"
    for reason, pattern in INVALID_ABSTRACT_PATTERNS:
        if re.search(pattern, text, flags=re.IGNORECASE):
            return reason
    return ""


def add_valid_abstract(abstracts, sources, entry, abstract, source):
    """Add only genuine abstracts; log rejected indexing fragments."""
    if not abstract:
        return False
    reason = abstract_rejection_reason(entry, abstract)
    if reason:
        print(f"    Skipped {entry['key']} {source} text: {reason}")
        return False
    abstracts[entry["key"]] = abstract
    sources[entry["key"]] = source
    return True


def is_publication_output(paper):
    """Exclude maintenance notices that are not lab research outputs."""
    if paper.get("pubmed_types", set()) & {
        "published erratum", "retraction of publication", "retracted publication", "retraction notice",
    }:
        return False
    if re.match(r"^\[?retraction (note|notice)\b", paper["title"], re.I):
        return False
    return classify_type(paper["title"], paper.get("abstract", "")) != "correction"


def semantic_scholar_abstracts_from_records(records):
    """Map Semantic Scholar batch results by DOI, independent of result order."""
    abstracts = {}
    for record in records or []:
        if not record:
            continue
        doi = (record.get("externalIds") or {}).get("DOI", "").lower()
        abstract = normalize_text(record.get("abstract", ""))
        abstract = re.sub(r"^Abstract\s*:?\s*", "", abstract, flags=re.IGNORECASE)
        if doi and abstract:
            abstracts[doi] = abstract
    return abstracts


def fetch_semantic_scholar_abstracts(entries):
    """Fetch DOI-keyed abstracts in one rate-limit-friendly batch request."""
    eligible = [entry for entry in entries if secondary_index_fallback_allowed(entry)]
    if not eligible:
        return {}
    query = urllib.parse.urlencode({
        "fields": "abstract,externalIds",
    })
    payload = json.dumps({
        "ids": [f"DOI:{entry['doi']}" for entry in eligible],
    }).encode("utf-8")
    req = urllib.request.Request(
        f"{SEMANTIC_SCHOLAR_BATCH}?{query}",
        data=payload,
        headers={
            "Content-Type": "application/json",
            "User-Agent": "xy-lilab-publication-refresh/1.0",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            records = json.loads(resp.read())
        return semantic_scholar_abstracts_from_records(records)
    except Exception as exc:
        print(f"    Warning: Semantic Scholar batch lookup failed: {exc}")
        return {}


def get_author_list(article):
    """Preserve author positions, including named groups."""
    author_list = article.find(".//AuthorList")
    if author_list is None:
        return []
    authors = []
    items = list(author_list.findall("Author"))
    for i, author in enumerate(items):
        last = author.findtext("LastName", "")
        fore = author.findtext("ForeName", "")
        initials = author.findtext("Initials", "")
        # Collect affiliation info for this author
        affil_parts = []
        for ai in author.findall("AffiliationInfo"):
            affil_parts.append(ai.findtext("Affiliation", ""))
        authors.append({
            "collective": author.findtext("CollectiveName", "").strip(),
            "equal_contribution": author.get("EqualContrib", "").upper() == "Y",
            "last": last,
            "fore": fore,
            "initials": initials,
            "is_first": i == 0,
            "is_last": i == len(items) - 1,
            "affiliations": "\n".join(affil_parts).lower(),
        })
    return authors


def normalize_name(name):
    """Normalize a name for comparison: lowercase, strip accents, etc."""
    return re.sub(r"[^a-z]", "", name.lower())


AGING_LAB = re.compile(r"\b(?:hu\s*nan (?:provincial )?key laborat[oa]ry (?:of|for) age?ing biology"
                       r"|key laboratory of (?:age?ing biology|the biology of age?ing) of hu\s*nan province)\b", re.I)
XIANGYA = re.compile(r"(?:^|[,;:]|\bof\b|\bdermatology\b)\s*(?:the )?xiangya hospital\b", re.I)


def is_lab_affiliation(affiliation):
    """Never assemble a match from different institutions or departments."""
    for part in re.split(r"[;\n]", affiliation):
        text = normalize_text(part).lower()
        if AGING_LAB.search(text):
            return True
        if ("dermatol" in text and XIANGYA.search(text)
                and len(re.findall(r"\bhospital\b", text)) == 1):
            return True
    return False


def first_affiliation(paper):
    authors = paper.get("authors", [])
    if not authors or authors[0].get("collective"):
        return ""
    line = authors[0].get("affiliations", "").split("\n", 1)[0].strip()
    # One numbered address may list several research centres after the department.
    if re.match(r"^department of dermatology;\s*(?:hunan [^;]*;\s*)*hunan [^;]*, xiangya hospital\b", line, re.I) and line.lower().count("hospital") == 1:
        return line.split(";", 1)[0] + ", Xiangya Hospital"
    return line.split(";", 1)[0].strip()


def verified_first_names(bib_content):
    """Only published, individually checked names. Never import a private student directory."""
    return set(re.findall(r"(?m)^\s*verified_first_author=\{([^}]+)\}", bib_content))


def attribution(paper):
    """Department-wide discovery must not confer team authorship."""
    authors = paper.get("authors", [])
    if not authors:
        return "review", "missing_first_affiliation"
    names = [normalize_name(a["fore"] + " " + a["last"]) for a in authors if not a.get("collective")]
    team = {normalize_name(n) for n in paper.get("lab_authors", [])}
    unique = {n for n in team if n and names.count(n) == 1}
    corr = {normalize_name(n) for n in paper.get("corresponding_authors", "").split(";") if n.strip()}
    team_corr = unique & corr if paper.get("role_verified") else set()
    # Correspondence notes may be in a different order from the byline.
    # Never assign a role based on position, or promote a later co-first.
    last = authors[-1]
    last_name = "" if last.get("collective") else normalize_name(last["fore"] + " " + last["last"])
    if team_corr and (team_corr == corr or last_name in team_corr):
        return "approved", "team_correspondence"

    student = normalize_name(paper.get("verified_first_author", ""))
    if not authors[0].get("collective") and (
            names[0] in unique or (student and names[0] == student and names.count(student) == 1)):
        return "approved", "team_first_listed"
    if team_corr:
        return "review", "mixed_correspondence"

    primary = first_affiliation(paper)
    if authors[0].get("collective"):
        return "review", "ambiguous_name" if unique != team else "collective_byline"
    if unique != team:
        return "review", "ambiguous_name"
    if not primary:
        return "review", "missing_first_affiliation"
    first = [normalize_name(n) for n in paper.get("first_authors", "").split(";") if n.strip()]
    if paper.get("role_verified") and team.intersection(first[1:]):
        return "review", "shared_first_other_institution"
    if any(a.get("equal_contribution") and normalize_name(a["fore"] + " " + a["last"]) in team
           for a in authors):
        return "review", "check_equal_contribution"
    if paper.get("first_name_candidate"):
        return "review", "check_first_identity"
    if (paper.get("pubmed_types", set()) & {"guideline", "practice guideline", "consensus development conference"}
            or re.search(r"\bguidelines?\b(?![- ]based)|\bconsensus (?:statement|document|recommendation)\b|指南|专家共识",
                         paper.get("title", ""), re.I)):
        return "review", "guideline_leadership"
    if team and not paper.get("role_verified"):
        return "review", "verify_correspondence"
    if AGING_LAB.search(primary) and not team:
        return "review", "check_lab_leadership"
    if is_lab_affiliation(primary):
        return "excluded", "no_team_lead"
    if re.search(r"\b(hospital|university|institute|academy|college|consortium|national cent(?:re|er))\b", primary, re.I):
        return "excluded", "other_first_affiliation"
    return "review", "incomplete_first_affiliation"


def lab_authors(authors, members):
    """Identify every roster author independently of order and contribution."""
    roster = {}
    for member in members:
        given, _, family = member.strip().rpartition(" ")
        if given and family:
            roster[normalize_name(given), normalize_name(family)] = member
    matched = []
    for author in authors:
        key = normalize_name(author["fore"]), normalize_name(author["last"])
        member = roster.get(key)
        if member and member not in matched and any(
            is_lab_affiliation(part)
            for part in author.get("affiliations", "").splitlines()
        ):
            matched.append(member)
    return matched


def bib_author(author):
    if author["collective"]:
        return "{" + author["collective"] + "}"
    given = author["initials"].rstrip(".") + "." if author["initials"] else author["fore"]
    return ", ".join(part for part in (author["last"], given) if part)


def extract_paper_data(pubmed_article):
    """Extract structured data from a PubMed XML PubmedArticle element."""
    # PMID is at the MedlineCitation level, not inside Article
    pmid = pubmed_article.findtext(".//MedlineCitation/PMID", "")
    article = pubmed_article.find(".//Article")
    title_node = article.find("ArticleTitle")
    title = normalize_text("".join(title_node.itertext())) if title_node is not None else ""
    pubmed_types = {node.text.strip().lower() for node in article.findall("PublicationTypeList/PublicationType")
                    if node.text}
    abstract = extract_abstract_text(article)
    journal = article.findtext(".//Journal/Title", "")
    journal_abbrev = article.findtext(".//Journal/ISOAbbreviation", "")
    issn = ""
    eissn = ""
    for issn_el in article.findall(".//Journal/ISSN"):
        if issn_el.get("IssnType") == "Electronic":
            eissn = issn_el.text or ""
        else:
            issn = issn_el.text or ""
    year = article.findtext(".//Journal/JournalIssue/PubDate/Year", "")
    if not year:
        date = article.findtext("./Journal/JournalIssue/PubDate/MedlineDate", "")
        match = re.search(r"\b\d{4}\b", date)
        year = match.group() if match else article.findtext("./ArticleDate/Year", "")
    month = article.findtext(".//Journal/JournalIssue/PubDate/Month", "")
    volume = article.findtext(".//Journal/JournalIssue/Volume", "")
    issue = article.findtext(".//Journal/JournalIssue/Issue", "")
    pages = article.findtext(".//Pagination/MedlinePgn", "")

    # DOI
    doi = ""
    for eid in article.findall(".//ELocationID"):
        if eid.get("EIdType") == "doi" and eid.get("ValidYN") != "N":
            doi = (eid.text or "").strip()
            break
    if not doi:
        for aid in pubmed_article.findall("./PubmedData/ArticleIdList/ArticleId"):
            if aid.get("IdType") == "doi":
                doi = (aid.text or "").strip()
                break

    # Authors
    authors = get_author_list(article)
    author_str = " and ".join(bib_author(a) for a in authors)

    # Publisher roles are verified separately from the byline.
    first_authors = [a["collective"] or f"{a['fore']} {a['last']}".strip()
                     for a in authors if a["is_first"]]

    return {
        "pmid": pmid,
        "pubmed_types": pubmed_types,
        "pmcid": pubmed_article.findtext("./PubmedData/ArticleIdList/ArticleId[@IdType='pmc']", ""),
        "title": title.rstrip("."),
        "abstract": abstract or "",
        "language": article.findtext("Language", "eng"),
        "journal": journal,
        "journal_abbrev": journal_abbrev,
        "issn": issn,
        "eissn": eissn,
        "year": year,
        "month": month,
        "volume": volume,
        "issue": issue,
        "pages": pages,
        "doi": doi,
        "author_str": author_str,
        "first_authors": "; ".join(first_authors),
        "corresponding_authors": "",
        "authors": authors,
    }


def generate_bib_key(paper):
    """Generate a BibTeX key like 'li2026natcommun'."""
    first_last = ""
    if paper["authors"]:
        first_last = re.sub(r"[^a-z]", "", paper["authors"][0]["last"].lower())
    year = paper["year"]
    journal_word = re.sub(r"[^a-z]", "", paper["journal_abbrev"].lower())[:10]
    # Take first meaningful word from title
    title_words = re.sub(r"[^a-z\s]", "", paper["title"].lower()).split()
    skip = {"a", "an", "the", "of", "in", "for", "and", "with", "by", "on", "to", "from", "is", "are"}
    title_word = ""
    for w in title_words:
        if w not in skip and len(w) > 2:
            title_word = w[:8]
            break
    return f"{first_last}{year}{journal_word}_{title_word}"


def escape_bibtex(text):
    """Escape special characters for BibTeX."""
    return text.replace("&", r"\&").replace("%", r"\%").replace("#", r"\#")


def bib_field(entry, name):
    """Read a simple braced field from one BibTeX entry."""
    match = re.search(rf"(?m)^\s*{re.escape(name)}\s*=\s*\{{([^}}]*)\}}", entry)
    return match.group(1).strip() if match else ""


def missing_abstract_entries(bib_content):
    """Return public 2020+ entries whose bibliography data lacks an abstract."""
    entries = []
    pattern = re.compile(r"(?m)^@\w+\{([^,]+),(.*?)(?=^@\w+\{|\Z)", re.DOTALL)
    for match in pattern.finditer(bib_content):
        key, body = match.group(1), match.group(2)
        year = bib_field(body, "year")
        if not year.isdigit() or int(year) < WEB_MIN_YEAR:
            continue
        if (bib_field(body, "web_show").lower() == "false"
                or bib_field(body, "attribution") in ("excluded", "review")
                or bib_field(body, "retracted").lower() == "true"):
            continue
        if re.search(r"(?m)^\s*abstract\s*=\s*\{", body):
            continue
        entries.append({
            "key": key,
            "pmid": bib_field(body, "pmid"),
            "doi": bib_field(body, "doi"),
            "publication_type": bib_field(body, "publication_type").lower(),
        })
    return entries


def insert_abstracts(bib_content, abstracts):
    """Insert verified abstracts after PMID (or DOI) without rewriting entries."""
    for key, abstract in abstracts.items():
        entry_pattern = re.compile(
            rf"(?m)^@\w+\{{{re.escape(key)},.*?(?=^@\w+\{{|\Z)",
            re.DOTALL,
        )
        match = entry_pattern.search(bib_content)
        if not match or re.search(r"(?m)^\s*abstract\s*=", match.group(0)):
            continue
        entry = match.group(0)
        lines = entry.splitlines(keepends=True)
        insert_at = None
        for field_name in ("pmid", "doi", "year"):
            for index, line in enumerate(lines):
                if re.match(rf"\s*{field_name}\s*=", line):
                    insert_at = index + 1
                    break
            if insert_at is not None:
                break
        if insert_at is None:
            continue
        lines.insert(insert_at, f"  abstract={{{escape_bibtex(abstract)}}},\n")
        replacement = "".join(lines)
        bib_content = bib_content[:match.start()] + replacement + bib_content[match.end():]
    return bib_content


def backfill_missing_abstracts(bib_content):
    """Stage valid abstracts in memory until the entire refresh succeeds."""
    entries = missing_abstract_entries(bib_content)
    print(f"\nExisting public papers missing abstracts: {len(entries)}")
    if not entries:
        return bib_content

    by_pmid = {entry["pmid"]: entry for entry in entries if entry["pmid"]}
    pubmed_records = {}
    pmcids = {}
    pmids = list(by_pmid)
    for index in range(0, len(pmids), 50):
        root = pubmed_fetch(pmids[index:index + 50])
        for record in root.findall(".//PubmedArticle"):
            pmid = record.findtext("./MedlineCitation/PMID", "")
            article = record.find("./MedlineCitation/Article")
            pubmed_records[pmid] = extract_abstract_text(article) if article is not None else ""
            for article_id in record.findall("./PubmedData/ArticleIdList/ArticleId"):
                if article_id.get("IdType") == "pmc" and article_id.text:
                    pmcids[pmid] = article_id.text
                    break
        time.sleep(0.4)

    abstracts = {}
    sources = {}
    for entry in entries:
        abstract = pubmed_records.get(entry["pmid"], "")
        add_valid_abstract(abstracts, sources, entry, abstract, "PubMed")

    for entry in entries:
        if entry["key"] in abstracts:
            continue
        pmcid = pmcids.get(entry["pmid"], "")
        if pmcid:
            abstract = fetch_pmc_abstract(pmcid)
            add_valid_abstract(abstracts, sources, entry, abstract, "PMC")
            time.sleep(0.2)

    for entry in entries:
        if entry["key"] in abstracts or not secondary_index_fallback_allowed(entry):
            continue
        abstract = fetch_openalex_abstract(entry["doi"])
        add_valid_abstract(abstracts, sources, entry, abstract, "OpenAlex")
        time.sleep(0.12)

    unresolved_entries = [entry for entry in entries if entry["key"] not in abstracts]
    semantic_scholar_abstracts = fetch_semantic_scholar_abstracts(unresolved_entries)
    for entry in unresolved_entries:
        abstract = semantic_scholar_abstracts.get(entry["doi"].lower(), "")
        add_valid_abstract(abstracts, sources, entry, abstract, "Semantic Scholar")

    if not abstracts:
        print("No authoritative abstracts are currently available for backfill.")
        return bib_content

    updated_content = insert_abstracts(bib_content, abstracts)
    for key in abstracts:
        print(f"  + {key}: abstract from {sources[key]}")
    unresolved = len(entries) - len(abstracts)
    print(f"Backfilled {len(abstracts)} abstract(s); {unresolved} remain unavailable upstream.")
    return updated_content


def format_bibtex_entry(paper, key=None):
    """Format a paper as a BibTeX entry."""
    key = key or generate_bib_key(paper)
    abstract = paper.get("abstract", "")
    category, subcategory = classify_paper(paper["title"], abstract)
    pubmed_types = paper.get("pubmed_types", set())
    if "letter" in pubmed_types:
        paper_type = "letter"
    elif "editorial" in pubmed_types:
        paper_type = "editorial"
    else:
        paper_type = classify_type(paper["title"], abstract)
    lines = [f"@article{{{key},"]
    lines.append(f"  title={{{escape_bibtex(paper['title'])}}},")
    lines.append(f"  author={{{escape_bibtex(paper['author_str'])}}},")
    lines.append(f"  first_author={{{paper['first_authors']}}},")
    if paper.get("corresponding_authors"):
        lines.append(f"  corresponding_author={{{paper['corresponding_authors']}}},")
    if paper.get("lab_authors"):
        lines.append(f"  lab_authors={{{'; '.join(paper['lab_authors'])}}},")
    for field in ("role_verified", "lab_collaborators", "equal_contributors", "verified_first_author"):
        if paper.get(field):
            lines.append(f"  {field}={{{paper[field]}}},")
    lines.append(f"  journal={{{paper['journal']}}},")
    lines.append(f"  year={{{paper['year']}}},")
    if paper["month"]:
        lines.append(f"  month={{{paper['month']}}},")
    if paper["doi"]:
        lines.append(f"  doi={{{paper['doi']}}},")
    if paper["volume"]:
        lines.append(f"  volume={{{paper['volume']}}},")
    if paper["issue"]:
        lines.append(f"  number={{{paper['issue']}}},")
    if paper["pages"]:
        lines.append(f"  pages={{{paper['pages']}}},")
    lines.append(f"  pmid={{{paper['pmid']}}},")
    if not abstract_rejection_reason({"publication_type": paper_type}, abstract):
        lines.append(f"  abstract={{{escape_bibtex(abstract)}}},")
    is_clinical, is_basic = classify_clinical_basic(
        paper["title"], paper.get("abstract", ""), paper_type
    )
    metrics = lookup_journal_metrics(
        paper.get("issn", ""), paper.get("eissn", ""),
        paper.get("journal", ""), paper.get("journal_abbrev", ""),
    )
    paper["_metrics"] = metrics  # stash for summary output
    paper["_classification"] = {
        "category": category, "subcategory": subcategory,
        "publication_type": paper_type,
        "clinical": is_clinical, "basic": is_basic,
    }
    if "impact_factor" in metrics:
        lines.append(f"  impact_factor={{{metrics['impact_factor']}}},")
    if metrics.get("jcr_quartile"):
        lines.append(f"  jcr_quartile={{{metrics['jcr_quartile']}}},")
    # zero-padded IF for jekyll-scholar string-based sort (string sort == numeric sort)
    try:
        sort_if_val = f"{float(metrics.get('impact_factor', 0) or 0):06.2f}"
    except (TypeError, ValueError):
        sort_if_val = "000.00"
    lines.append(f"  sort_if={{{sort_if_val}}},")
    lines.append(f"  category={{{category}}},")
    lines.append(f"  subcategory={{{subcategory}}},")
    lines.append(f"  publication_type={{{paper_type}}},")
    if is_clinical:
        lines.append(f"  clinical={{true}},")
    if is_basic:
        lines.append(f"  basic={{true}},")
    lines.append("  language={zh}," if paper.get("language") == "chi" else "  language={en},")
    lines.append(f"  bibtex_show={{true}},")
    lines.append("  author_verified={pubmed_affiliation},")
    status, reason = attribution(paper)
    lines.append(f"  attribution={{{status}}},")
    lines.append(f"  attribution_reason={{{reason}}},")
    if status != "approved":
        lines.append("  web_show={false},")
    lines.append("}")
    return "\n".join(lines)


# ── Main ──

def pubmed_records(bib_content):
    members = load_member_names()
    existing_pmids, existing_dois = load_existing_ids(bib_content)
    print(f"\nLab members: {len(members)}")
    print(f"Existing papers in .bib: {len(existing_pmids)} PMIDs, {len(existing_dois)} DOIs")

    # Build PubMed query
    query = build_pubmed_query(members + sorted(verified_first_names(bib_content) - set(members)))
    print(f"\nPubMed query: {query}")

    # Search PubMed
    print("\nSearching PubMed...")
    all_pmids = pubmed_search(query)
    print(f"Found {len(all_pmids)} total results")

    for i in range(0, len(all_pmids), 50):
        batch = all_pmids[i:i + 50]
        root = pubmed_fetch(batch)
        time.sleep(0.5)
        for record in root.findall("./PubmedArticle"):
            yield extract_paper_data(record)


def publisher_roles(meta, paper):
    """Read only author-linked JATS notes from this article's own front matter."""
    if meta is None or meta.findtext("article-id[@pub-id-type='pmid']") != paper["pmid"]:
        return {}
    contributors = meta.findall("./contrib-group/contrib[@contrib-type='author']")
    if not contributors or len(contributors) != len(paper["authors"]):
        return {}
    names, corresponding, shared = [], [], {}
    notes = {n.get("id"): normalize_text(" ".join(n.itertext())).lower()
             for n in meta.findall("./author-notes/fn[@id]")}
    for node, author in zip(contributors, paper["authors"]):
        if author.get("collective"):
            collab = node.find("collab")
            if collab is None or normalize_text("".join(collab.itertext())) != normalize_text(author["collective"]):
                return {}
            continue
        # Fail closed on missing, abbreviated, reordered or ambiguous names.
        for field, key in (("surname", "last"), ("given-names", "fore")):
            value = normalize_name(node.findtext("name/" + field, ""))
            if not value or value != normalize_name(author[key]):
                return {}
        name = f"{author['fore']} {author['last']}"
        if name in names:
            return {}
        names.append(name)
        refs = node.findall("xref")
        if node.get("corresp") == "yes" or any(x.get("ref-type") == "corresp" for x in refs):
            corresponding.append(name)
        for ref in refs:
            for rid in ref.get("rid", "").split():
                note = notes.get(rid, "")
                if re.search(r"\b(co[- ]?first authors?|shared first authorship|contributed equally)\b", note):
                    shared.setdefault(rid, []).append(name)
    result = {}
    if corresponding:
        result["corresponding_authors"] = "; ".join(corresponding)
    groups = [group for group in shared.values() if len(group) > 1 and group == names[:len(group)]]
    if len(groups) == 1:
        result["first_authors"] = "; ".join(groups[0])
    return result


def check_publisher_roles(paper):
    """Retrieve publication evidence for roles beyond the first listed author."""
    pmcid = paper.get("pmcid", "")
    if not re.fullmatch(r"PMC[0-9]+", pmcid):
        return
    params = urllib.parse.urlencode({"db": "pmc", "id": pmcid[3:], "retmode": "xml"})
    time.sleep(0.4)
    try:
        with urllib.request.urlopen(f"{PUBMED_EFETCH}?{params}", timeout=20) as response:
            root = ET.fromstring(response.read())
    except (OSError, ET.ParseError) as error:
        print(f"    Warning: {pmcid} roles pending: {error}")
        return
    meta = root.find("./article/front/article-meta")
    roles = publisher_roles(meta, paper)
    if roles:
        paper.update(roles, role_verified="pmc_xml")


def refresh_team_fields(bib_content, updates, check_pmc):
    """Enrich matching existing records without rewriting their curated authorship."""
    by_doi = {p["doi"].lower(): p for p in updates.values() if p["doi"]}

    def enrich(match):
        body = match.group(0)
        pmid, doi = bib_field(body, "pmid"), bib_field(body, "doi").lower()
        paper = updates.get(pmid) if pmid else by_doi.get(doi)
        if not paper or (doi and paper["doi"] and doi != paper["doi"].lower()):
            return body
        year = bib_field(body, "year")
        if (not year.isdigit() or int(year) < WEB_MIN_YEAR
                or bib_field(body, "web_show").lower() == "false"
                or bib_field(body, "attribution") in ("excluded", "review")
                or bib_field(body, "retracted").lower() == "true"):
            return body
        fields = {}
        if paper["lab_authors"] and not bib_field(body, "lab_authors"):
            fields["lab_authors"] = "; ".join(paper["lab_authors"])
        if not doi and paper["doi"]:
            fields["doi"] = paper["doi"]
        if not pmid:
            fields["pmid"] = paper["pmid"]
        first = bib_field(body, "first_author")
        corr = bib_field(body, "corresponding_author")
        evidence = bib_field(body, "role_verified")
        if check_pmc and not evidence and not corr and first in ("", paper["first_authors"]):
            check_publisher_roles(paper)
            if paper.get("role_verified"):
                fields["role_verified"] = paper["role_verified"]
                if paper["corresponding_authors"]:
                    fields["corresponding_author"] = paper["corresponding_authors"]
                if not first:
                    fields["first_author"] = paper["first_authors"]
                elif first != paper["first_authors"]:
                    body = body.replace("first_author={" + first + "}",
                                        "first_author={" + paper["first_authors"] + "}", 1)
        if not fields:
            return body
        prefix, rest = body.split("\n", 1)
        return prefix + "\n" + "".join(f"  {k}={{{v}}},\n" for k, v in fields.items()) + rest

    return re.sub(r"(?ms)^@article\{[^,]+,.*?^\}", enrich, bib_content)


def select_papers(bib_content, records, check_pmc=True):
    members = load_member_names()
    alumni = verified_first_names(bib_content)
    pmids, dois = load_existing_ids(bib_content)
    additions, updates = [], {}
    for paper in records:
        if not is_publication_output(paper):
            continue
        matched = lab_authors(paper["authors"], members)
        if not paper["authors"]:
            continue
        first = paper["authors"][0]
        person = (first["fore"] + " " + first["last"]).strip()
        # A student's earlier byline plus a shared departmental address cannot
        # establish identity on a new article. Preserve article-specific checks.
        if not first.get("collective") and person in alumni and (
                matched or is_lab_affiliation(first.get("affiliations", ""))):
            paper["first_name_candidate"] = True
        if not (matched or AGING_LAB.search(first_affiliation(paper))
                or paper.get("verified_first_author") or paper.get("first_name_candidate")):
            continue
        paper["lab_authors"] = matched
        pmid, doi = paper["pmid"], paper["doi"].lower()
        if pmid in pmids or (doi and doi in dois):
            updates[pmid] = paper
            continue
        if not (paper["title"] and paper["journal"] and pmid
                and re.fullmatch(r"\d{4}", paper["year"]) and int(paper["year"]) >= WEB_MIN_YEAR):
            print(f"Skipping incomplete or out-of-range record: PMID {pmid}")
            continue
        if check_pmc:
            check_publisher_roles(paper)
        if attribution(paper)[0] == "excluded":
            print(f"Outside lab scope: PMID {pmid}")
            continue
        pmids.add(pmid)
        if doi:
            dois.add(doi)
        additions.append(paper)
    print(f"New publication candidates: {len(additions)}")
    return refresh_team_fields(bib_content, updates, check_pmc), additions


def append_new_papers(bib_content, new_papers):
    keys = set(re.findall(r"(?m)^@\w+\{([^,]+),", bib_content))
    additions = []
    for paper in new_papers:
        key = generate_bib_key(paper)
        if key in keys:
            key = f"{key}_{paper['pmid']}"
        if key in keys:
            raise ValueError(f"Duplicate publication key: {key}")
        keys.add(key)
        entry = format_bibtex_entry(paper, key)
        additions.append(entry)
        print(f"\n  + [{paper['year']}] {paper['title'][:80]}...")
        print(f"    {paper['journal']}")
        print(f"    Lab authors: {'; '.join(paper['lab_authors'])}")
        print(f"    PMID: {paper['pmid']}, DOI: {paper['doi']}")

    # Append new entries
    separator = "\n\n% ---- Auto-fetched papers ----\n\n"
    if "Auto-fetched papers" not in bib_content:
        bib_content += separator
    return bib_content.rstrip() + "\n\n" + "\n\n".join(additions) + "\n"


def write_summary(new_papers):
    # Write summary for GitHub Actions
    summary_file = REPO_ROOT / "scripts" / "new_papers_summary.md"
    lines = [f"# New Publications Found ({len(new_papers)})\n"]
    single_role = {
        "shared_first_other_institution": "共同一作",
    }
    review_labels = {"check_first_identity": "核对首位作者身份",
                     "check_lab_leadership": "重点实验室署名，需核对本组贡献",
                     "verify_correspondence": "核对通讯作者"}
    separate, mixed, review = [], [], []
    for paper in new_papers:
        status, reason = attribution(paper)
        if status != "review":
            continue
        pmid = paper["pmid"]
        if reason == "mixed_correspondence":
            last = paper["authors"][-1]
            last_name = last.get("collective") or (last["fore"] + " " + last["last"]).strip()
            mixed.append(f"- [{pmid}](https://pubmed.ncbi.nlm.nih.gov/{pmid}/) {paper['title']} "
                         f"— 一作及共一 {paper['first_authors']}，通讯 {paper['corresponding_authors']}，"
                         f"末位 {last_name}")
            continue
        section = separate if reason in single_role else review
        section.append(f"- [{pmid}](https://pubmed.ncbi.nlm.nih.gov/{pmid}/) "
                       f"{paper['title']} — {single_role.get(reason, review_labels.get(reason, reason))}")
    for heading, section in (("组内外共同通讯，逐篇确认后展示", mixed),
                             ("仅后列共同一作，单列不展示", separate), ("其他待核查项，暂不公开", review)):
        lines.extend([f"## {heading} · {len(section)}", *section, ""])
    for paper in new_papers:
        m = paper.get("_metrics", {})
        c = paper.get("_classification", {})
        metrics_bits = []
        if "impact_factor" in m: metrics_bits.append(f"IF {m['impact_factor']}")
        if "jcr_quartile" in m: metrics_bits.append(f"JCR {m['jcr_quartile']}")
        class_bits = []
        if c.get("category"): class_bits.append(c["category"])
        if c.get("subcategory") and c["subcategory"] != "other":
            class_bits.append(c["subcategory"])
        if c.get("publication_type"): class_bits.append(c["publication_type"])
        if c.get("clinical"): class_bits.append("clinical")
        if c.get("basic"): class_bits.append("basic")

        lines.append(f"## {paper['title']}\n")
        status, reason = attribution(paper)
        lines.append(f"- **Attribution**: {status} ({reason})")
        primary = re.sub(r"\S+@\S+", "", first_affiliation(paper)).strip()
        lines.append(f"- **First affiliation**: {primary or 'Unverified'}")
        lines.append(f"- **Journal**: {paper['journal']}" + (
            f" — {' · '.join(metrics_bits)}" if metrics_bits else " — *metrics not found*"))
        lines.append(f"- **Year**: {paper['year']}")
        lines.append(f"- **Lab authors**: {'; '.join(paper['lab_authors'])}")
        lines.append(f"- **First / co-first**: {paper['first_authors']}")
        lines.append(f"- **Correspondence**: {paper['corresponding_authors'] or 'Pending verification'}")
        collaborators = paper.get("lab_collaborators", "")
        if collaborators:
            lines.append(f"- **Collaborators**: {collaborators}")
        confirmed = set(paper["first_authors"].split("; ") + paper["corresponding_authors"].split("; ")
                        + collaborators.split("; "))
        pending = [name for name in paper["lab_authors"] if name not in confirmed]
        if pending:
            lines.append(f"- **Roles to check**: {'; '.join(pending)}")
        lines.append(f"- **Classification**: {' · '.join(class_bits) if class_bits else '-'}")
        if paper["doi"]:
            lines.append(f"- **DOI**: {paper['doi']}")
        lines.append(f"- **PMID**: [{paper['pmid']}](https://pubmed.ncbi.nlm.nih.gov/{paper['pmid']}/)")
        lines.append("")
    summary_file.write_text("\n".join(lines), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--backfill-only",
        action="store_true",
        help="Backfill missing abstracts without searching for new publications.",
    )
    args = parser.parse_args()

    print("=" * 60)
    print("Li Lab Publication Fetcher")
    print("=" * 60)

    original = BIB_FILE.read_text(encoding="utf-8")
    updated = backfill_missing_abstracts(original)
    new_papers = []
    if not args.backfill_only:
        updated, new_papers = select_papers(updated, pubmed_records(updated))
    if new_papers:
        updated = append_new_papers(updated, new_papers)
        write_summary(new_papers)

    if updated != original:
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=BIB_FILE.parent,
                                             prefix=".papers-", delete=False) as handle:
                temporary = Path(handle.name)
                handle.write(updated)
            temporary.replace(BIB_FILE)
        finally:
            if temporary:
                temporary.unlink(missing_ok=True)
        print(f"Updated {BIB_FILE.name} with {len(new_papers)} new paper(s).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
