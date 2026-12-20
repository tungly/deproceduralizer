#!/usr/bin/env python3
"""
Code of Maryland Regulations (COMAR) loader: official XML

Loads COMAR from the State of Maryland's own machine-readable publication
instead of crawling Cornell LII. Since December 2025 the Division of State
Documents (DSD) publishes COMAR at https://regs.maryland.gov, built with
Open Law Library, and pushes every publication to GitHub as XML:

    https://github.com/maryland-dsd/law-xml-codified

Each publication is its own branch (``publication/2026-12-10``, and
``publication/2026-12-10.2026-12-18`` for later builds of that publication),
so a load is pinned to an exact, reproducible version of COMAR.

Compared with md_regulations_scraper (Cornell LII), this loader:
  - reads the official text, with each record's URL on regs.maryland.gov and
    scraped_from_url pinned to the exact XML file and commit it came from
  - needs no crawling: a shallow, sparse git checkout of the scoped titles
  - gets structure from the XML (title > subtitle > chapter > regulation),
    so there is no breadcrumb or URL parsing and no "[Effective until]"
    version pages to resolve: the codified XML is the text in effect for the
    publication
  - keeps each citation's source_index across loads (comar_source_index.json),
    so a regulation added or removed in a new publication does not shift
    the others onto different database rows

Output is the same record shape md_regulations_scraper produces, written to
the same cache file, so steps 3-4 of the shared pipeline (individual files,
database migration) are unchanged. The scope list is shared with the Cornell
scraper.

Layout of the XML (verified against publication/2026-12-10.2026-12-18):
    us/md/exec/comar/index.xml                 Code of Maryland Regulations
    us/md/exec/comar/09/index.xml              Title 09 (container)
    us/md/exec/comar/09/12/index.xml           Subtitle 09.12 (container)
    us/md/exec/comar/09/12/51.xml              Chapter 09.12.51, with its
                                               <section> regulations inline
    us/md/exec/comar/09/12/03—10.xml           a vacant/repealed range
                                               (<reason>VACANT</reason>)
Title 26's print "Parts" do not exist in the XML, so comar_part stays None.

Licensing: per the repository's license.md, each publication is
CC-BY-NC-SA 4.0 (copyright State of Maryland) for 180 days after
publication, then CC0 1.0.

Usage:
    cd backend && python -m scripts.md_comar_xml_loader -y --skip-db    # parse only
    cd backend && python -m scripts.md_comar_xml_loader -y              # parse + DB load
    cd backend && python -m scripts.md_comar_xml_loader --ref publication/2026-12-10 -y
    cd backend && python -m scripts.md_comar_xml_loader --source-dir /path/to/law-xml-codified -y
"""

import argparse
import json
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional
from xml.etree import ElementTree as ET

from config import DATA_DIR, MD_SCRAPED_DATA_DIR
from scripts.md_regulations_scraper import (
    HOUSING_CONSTRUCTION_SCOPE,
    FullPipeline,
    in_scope,
)

REPO_URL = "https://github.com/maryland-dsd/law-xml-codified"
SITE_URL = "https://regs.maryland.gov"
COMAR_PATH = "us/md/exec/comar"
DEFAULT_CHECKOUT_DIR = DATA_DIR / "md_comar_xml"
SOURCE_INFO_FILE = MD_SCRAPED_DATA_DIR / "comar_xml_source.json"
# citation -> source_index for every citation ever loaded; never shrinks, so numbers are never reused
SOURCE_INDEX_FILE = MD_SCRAPED_DATA_DIR / "comar_source_index.json"

NS = "{https://open.law/schemas/library}"
XI_INCLUDE = "{http://www.w3.org/2001/XInclude}include"
ROOT_NAME = "Code of Maryland Regulations"


# =============================================================================
# FETCHING (git)
# =============================================================================

def _git(*args: str, cwd: Optional[Path] = None) -> str:
    try:
        result = subprocess.run(
            ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
        )
    except subprocess.CalledProcessError as e:
        # capture_output hides git's own message; put it in the error
        raise RuntimeError(f"git {' '.join(args)} failed: {e.stderr.strip()}") from e
    return result.stdout.strip()


def latest_publication_ref(repo_url: str = REPO_URL) -> str:
    """Return the newest ``publication/*`` branch on the remote.

    Branch names are ``publication/YYYY-MM-DD`` with optional later builds
    ``publication/YYYY-MM-DD.YYYY-MM-DD[-NN]``; plain string order is
    chronological order for that scheme.
    """
    out = _git("ls-remote", "--heads", repo_url, "publication/*")
    refs = [line.split("refs/heads/", 1)[1] for line in out.splitlines() if "refs/heads/" in line]
    if not refs:
        raise RuntimeError(f"No publication/* branches found at {repo_url}")
    return max(refs)


def title_dirs_for_scope(scope: list[str]) -> list[str]:
    """Sparse-checkout paths: one directory per COMAR title in scope."""
    titles = sorted({prefix.split(".")[0] for prefix in scope})
    return [f"{COMAR_PATH}/{t}" for t in titles]


def fetch_publication(ref: str, dest: Path, scope: list[str], repo_url: str = REPO_URL) -> str:
    """Shallow, sparse checkout of one publication branch. Returns the commit SHA."""
    paths = title_dirs_for_scope(scope)
    if (dest / ".git").exists():
        _git("fetch", "--depth", "1", "origin", f"refs/heads/{ref}", cwd=dest)
        _git("sparse-checkout", "set", *paths, cwd=dest)
        _git("checkout", "--quiet", "--detach", "FETCH_HEAD", cwd=dest)
    else:
        dest.parent.mkdir(parents=True, exist_ok=True)
        _git("clone", "--quiet", "--depth", "1", "--filter=blob:none", "--sparse",
             "--branch", ref, repo_url, str(dest))
        _git("sparse-checkout", "set", *paths, cwd=dest)
    return _git("rev-parse", "HEAD", cwd=dest)


# =============================================================================
# XML → TEXT
# =============================================================================

def _local(tag) -> str:
    return tag.split("}", 1)[1] if isinstance(tag, str) and "}" in tag else (tag or "")


def _norm(text: Optional[str]) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def inline_text(el: ET.Element) -> str:
    """Text of an inline run (cite, em, sup, br, ...), whitespace-normalized."""
    parts = []

    def walk(node):
        tag = _local(node.tag)
        if tag == "br":
            parts.append(" ")
        elif tag == "img":
            alt = _norm(node.get("alt"))
            parts.append(f"[Image: {alt}]" if alt else "[Image]")
        else:
            if node.text:
                parts.append(node.text)
            for child in node:
                walk(child)
        if node is not el and node.tail:
            parts.append(node.tail)

    walk(el)
    return _norm("".join(parts))


def _escape_cell(text: str) -> str:
    return text.replace("|", "\\|")


def table_to_markdown(table: ET.Element) -> str:
    """Render an XML table as a markdown table (colspan expanded, rowspan ignored)."""
    rows = []
    for tr in table.iter(f"{NS}tr"):
        cells = []
        for cell in tr:
            if _local(cell.tag) not in ("td", "th"):
                continue
            text = _escape_cell(inline_text(cell))
            span = int(cell.get("colspan", "1") or 1)
            cells.extend([text] + [""] * (span - 1))
        if cells:
            rows.append(cells)
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    lines = ["| " + " | ".join(rows[0]) + " |", "| " + " | ".join(["---"] * width) + " |"]
    lines += ["| " + " | ".join(r) + " |" for r in rows[1:]]
    return "\n".join(lines)


def _block_lines(el: ET.Element, lines: list[str]) -> None:
    """Append the text lines of a regulation body element, in document order."""
    tag = _local(el.tag)
    if tag in ("prefix", "num", "heading", "annotations"):
        return
    if tag == "para":
        num = el.find(f"{NS}num")
        text = el.find(f"{NS}text")
        if text is not None and text.find(f".//{NS}table") is not None:
            text = None  # leave it to _block_lines below, which renders the table
        head = " ".join(t for t in (
            _norm(num.text) if num is not None else "",
            inline_text(text) if text is not None else "",
        ) if t)
        if head:
            lines.append(head)
        for child in el:
            if child is not num and child is not text:
                _block_lines(child, lines)
        return
    if tag == "table":
        md = table_to_markdown(el)
        if md:
            lines.append(md)
        return
    if tag == "attachments":
        for att in el.iter(f"{NS}attachment"):
            url = att.get("url", "")
            if url.startswith("/"):
                url = SITE_URL + url
            lines.append(f"[Attachment: {att.get('name', '')} ({url})]")
        return
    if tag in ("text", "aftertext", "p"):
        if el.find(f".//{NS}table") is not None:
            _mixed_lines(el, lines)
            return
        text = inline_text(el)
        if text:
            lines.append(text)
        return
    # Containers we do not model explicitly (tbody wrappers, unknown blocks):
    if len(el):
        if el.text and el.text.strip():
            lines.append(_norm(el.text))
        for child in el:
            _block_lines(child, lines)
    else:
        text = inline_text(el)
        if text:
            lines.append(text)


def _mixed_lines(el: ET.Element, lines: list[str]) -> None:
    """A text run that contains block content (a table inside <text>)."""
    run = [el.text or ""]

    def flush():
        text = _norm("".join(run))
        if text:
            lines.append(text)
        run.clear()

    for child in el:
        if _local(child.tag) == "table" or child.find(f".//{NS}table") is not None:
            flush()
            _block_lines(child, lines)
        else:
            run.append(inline_text(child))
        run.append(child.tail or "")
    flush()


def section_text(section: ET.Element) -> str:
    lines: list[str] = []
    for child in section:
        _block_lines(child, lines)
    return "\n".join(lines)


def container_notes(container: ET.Element) -> str:
    """Authority and administrative-history notes shown on the official page.

    Annotations marked display="false" are machine bookkeeping (Register
    citations per target regulation) and are left out, as the site does.
    """
    notes = []
    annotations = container.find(f"{NS}annotations")
    if annotations is None:
        return ""
    for ann in annotations.findall(f"{NS}annotation"):
        if ann.get("display") == "false":
            continue
        text = inline_text(ann)
        if not text or (text.endswith(":") and len(text) < 40):
            continue  # a bare heading such as "Effective date:"
        label = ann.get("subtype") or ann.get("type") or "Note"
        notes.append(f"{label}: {text}")
    return "\n".join(notes)


# =============================================================================
# PARSING
# =============================================================================

def _heading(el: ET.Element) -> Optional[str]:
    h = el.find(f"{NS}heading")
    if h is None:
        return None
    text = inline_text(h)
    return text.rstrip(".").strip() or None


def _num(el: ET.Element) -> str:
    n = el.find(f"{NS}num")
    return _norm(n.text) if n is not None else ""


def _is_vacant(el: ET.Element) -> bool:
    """Repealed, vacant and reserved containers carry a <reason> and no text."""
    return el.find(f"{NS}reason") is not None


def _includes(index_file: Path) -> tuple[ET.Element, list[Path]]:
    root = ET.parse(index_file).getroot()
    hrefs = [inc.get("href") for inc in root.iter(XI_INCLUDE) if inc.get("href")]
    return root, [(index_file.parent / h).resolve() for h in hrefs]


def regs_url(citation: str) -> str:
    return f"{SITE_URL}/{COMAR_PATH}/{citation}"


def _blob_url(commit: Optional[str], rel_path: str) -> Optional[str]:
    if not commit:
        return None
    return f"{REPO_URL}/blob/{commit}/{rel_path}"


def _toc_line(label: str, heading: Optional[str]) -> str:
    return f"{label} {heading}" if heading else label


def _record(*, citation: str, level: str, title: str, content: str, hierarchy: dict,
            path: list[str], source_file: Optional[str]) -> dict:
    record = {
        "url": regs_url(citation),
        "title": title,
        "content": content,
        "cleaned_content": content,
        "url_type": "regulation" if level == "section" else level,
        "parent_source_index": None,
        "scraped_from_url": source_file,
        "comar_title": None, "comar_title_name": None,
        "comar_part": None, "comar_part_name": None,
        "comar_subtitle": None, "comar_subtitle_name": None,
        "comar_chapter": None, "comar_chapter_name": None,
        "comar_section": None, "comar_section_name": None,
        "hierarchy_level": level,
        "hierarchy_path": " > ".join(path),
        "citation": citation,
    }
    record.update(hierarchy)
    return record


def parse_comar(source_root: Path, scope: list[str], commit: Optional[str] = None,
                known_indices: Optional[dict[str, int]] = None) -> list[dict]:
    """Parse the scoped part of a law-xml-codified checkout into regulation records.

    Records come out in citation order with source_index and
    parent_source_index set. A citation in known_indices keeps that
    source_index; a new citation gets the next number above all known ones.
    """
    comar_dir = source_root / COMAR_PATH
    records: list[dict] = []
    index_by_citation: dict[str, int] = {}
    known_indices = known_indices or {}
    next_index = max(known_indices.values(), default=-1) + 1

    def add(record: dict, parent_citation: Optional[str]) -> None:
        nonlocal next_index
        index = known_indices.get(record["citation"])
        if index is None:
            index, next_index = next_index, next_index + 1
        record["source_index"] = index
        record["parent_source_index"] = index_by_citation.get(parent_citation)
        index_by_citation[record["citation"]] = record["source_index"]
        records.append(record)

    def rel(path: Path) -> str:
        return path.resolve().relative_to(source_root.resolve()).as_posix()

    _, title_files = _includes(comar_dir / "index.xml")
    for title_index in title_files:
        if not title_index.exists():
            continue  # outside the sparse checkout
        title_root, subtitle_files = _includes(title_index)
        t = _num(title_root)
        if not in_scope(t, scope):
            continue
        t_name = _heading(title_root)
        t_label = f"Title {t}" + (f" - {t_name}" if t_name else "")
        t_hier = {"comar_title": t, "comar_title_name": t_name}
        t_path = [ROOT_NAME, t_label]
        t_record = _record(citation=t, level="title", title=t_label, content="",
                           hierarchy=t_hier, path=t_path, source_file=_blob_url(commit, rel(title_index)))
        add(t_record, None)
        t_toc = []

        for subtitle_index in subtitle_files:
            if not subtitle_index.exists():
                continue
            sub_root, chapter_files = _includes(subtitle_index)
            s = f"{t}.{_num(sub_root)}"
            s_name = _heading(sub_root)
            t_toc.append(_toc_line(f"Subtitle {_num(sub_root)}", s_name or ("[Vacant]" if _is_vacant(sub_root) else None)))
            if _is_vacant(sub_root) or not in_scope(s, scope):
                continue
            s_label = f"Subtitle {_num(sub_root)}" + (f" - {s_name}" if s_name else "")
            s_hier = {**t_hier, "comar_subtitle": _num(sub_root), "comar_subtitle_name": s_name}
            s_path = t_path + [s_label]
            s_record = _record(citation=s, level="subtitle", title=s_label, content="",
                               hierarchy=s_hier, path=s_path,
                               source_file=_blob_url(commit, rel(subtitle_index)))
            add(s_record, t)
            s_toc = []

            for chapter_file in chapter_files:
                if not chapter_file.exists():
                    continue
                ch_root = ET.parse(chapter_file).getroot()
                c_num = _num(ch_root)
                c = f"{s}.{c_num}"
                c_name = _heading(ch_root)
                s_toc.append(_toc_line(f"Chapter {c_num}", c_name or ("[Vacant]" if _is_vacant(ch_root) else None)))
                if _is_vacant(ch_root) or not in_scope(c, scope):
                    continue
                c_label = f"Chapter {c}" + (f" - {c_name}" if c_name else "")
                c_hier = {**s_hier, "comar_chapter": c, "comar_chapter_name": c_name}
                c_path = s_path + [c_label]
                c_record = _record(citation=c, level="chapter", title=f"COMAR {c}" + (f" - {c_name}" if c_name else ""),
                                   content="", hierarchy=c_hier, path=c_path,
                                   source_file=_blob_url(commit, rel(chapter_file)))
                add(c_record, s)
                c_toc = []

                for section in ch_root.findall(f"{NS}section"):
                    r_num = _num(section)
                    r_name = _heading(section)
                    c_toc.append(_toc_line(r_num, r_name))
                    if _is_vacant(section):
                        continue
                    text = section_text(section)
                    if not text:
                        continue  # stub with no regulation text
                    r = f"{c}{r_num}" if r_num.startswith(".") else f"{c}.{r_num}"
                    r_label = f"Regulation {r}" + (f" - {r_name}" if r_name else "")
                    r_hier = {**c_hier, "comar_section": r, "comar_section_name": r_name}
                    add(_record(citation=r, level="section",
                                title=f"COMAR {r}" + (f" - {r_name}" if r_name else ""),
                                content=text, hierarchy=r_hier, path=c_path + [r_label],
                                source_file=_blob_url(commit, rel(chapter_file))), c)

                # Container pages carry their table of contents plus notes
                # (authority, effective dates), as the Cornell scraper does.
                attachment_lines: list[str] = []
                for att in ch_root.findall(f"{NS}attachments"):
                    _block_lines(att, attachment_lines)
                c_record["content"] = c_record["cleaned_content"] = "\n\n".join(
                    p for p in ("\n".join(c_toc), container_notes(ch_root), "\n".join(attachment_lines)) if p)

            s_record["content"] = s_record["cleaned_content"] = "\n".join(s_toc)

        t_record["content"] = t_record["cleaned_content"] = "\n".join(t_toc)

    return records


def unmatched_scope(records: list[dict], scope: list[str]) -> list[str]:
    """Scope prefixes with no regulation in the load: renumbered by DSD, or missing from the checkout."""
    cites = [r["citation"] for r in records if r["hierarchy_level"] == "section"]
    return [p for p in scope if not any(c == p or c.startswith(p + ".") for c in cites)]


# =============================================================================
# PIPELINE
# =============================================================================

class XMLPipeline(FullPipeline):
    """Maryland pipeline with step 1-2 replaced by the official-XML load."""

    def __init__(self, ref: Optional[str] = None, source_dir: Optional[Path] = None,
                 checkout_dir: Path = DEFAULT_CHECKOUT_DIR,
                 scope: Optional[list[str]] = None):
        super().__init__()
        self.ref = ref
        self.source_dir = Path(source_dir) if source_dir else None
        self.checkout_dir = checkout_dir
        self.scope = scope or HOUSING_CONSTRUCTION_SCOPE

    def load_xml(self) -> list[dict]:
        print("\n" + "=" * 60)
        print("STEP 1-2: LOADING OFFICIAL COMAR XML")
        print("=" * 60)

        if self.source_dir:
            root = self.source_dir
            commit = _git("rev-parse", "HEAD", cwd=root) if (root / ".git").exists() else None
            ref = self.ref or "local checkout"
        else:
            ref = self.ref or latest_publication_ref()
            print(f"Fetching {REPO_URL} @ {ref} ...")
            commit = fetch_publication(ref, self.checkout_dir, self.scope)
            root = self.checkout_dir
        print(f"Source: {ref} (commit {commit or 'unknown'})")

        known = json.loads(SOURCE_INDEX_FILE.read_text()) if SOURCE_INDEX_FILE.exists() else {}
        records = parse_comar(root, self.scope, commit=commit, known_indices=known)
        counts = {}
        for r in records:
            counts[r["hierarchy_level"]] = counts.get(r["hierarchy_level"], 0) + 1
        print(f"Parsed {len(records)} records: " + ", ".join(f"{v} {k}" for k, v in counts.items()))

        self.cache_file.parent.mkdir(parents=True, exist_ok=True)
        with open(self.cache_file, "w", encoding="utf-8") as f:
            json.dump(records, f, indent=2, ensure_ascii=False)
        SOURCE_INFO_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(SOURCE_INFO_FILE, "w", encoding="utf-8") as f:
            json.dump({
                "repo": REPO_URL,
                "ref": ref,
                "commit": commit,
                "loaded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "scope": self.scope,
                "records": len(records),
                "license": "CC-BY-NC-SA 4.0 for 180 days after publication, then CC0 1.0 (see license.md in the source repo)",
            }, f, indent=2)
        SOURCE_INDEX_FILE.write_text(json.dumps(
            {**known, **{r["citation"]: r["source_index"] for r in records}}, indent=2, sort_keys=True))
        print(f"Saved to {self.cache_file}")
        return records

    def run(self, skip_db: bool = False) -> bool:
        records = self.load_xml()
        if not records:
            print("No records parsed")
            return False
        missing = unmatched_scope(records, self.scope)
        if missing:
            print(f"No regulations found for scope prefixes: {', '.join(missing)}")
            print("They were renumbered or are missing from the checkout. Update "
                  "HOUSING_CONSTRUCTION_SCOPE or the checkout before loading the database: "
                  "step 4 deletes MD documents that are not in this load.")
        if not self.step3_create_individual_files():
            return False
        if skip_db:
            print("\n[SKIPPED] Step 4: Database migration (--skip-db flag)")
            return True
        if missing:
            print("\n[STOPPED] Step 4: Database migration (scope prefixes not found)")
            return False
        return self.step4_migrate_to_database()


def main():
    parser = argparse.ArgumentParser(description="Load COMAR from the official Maryland XML publication")
    parser.add_argument("--ref", help="publication branch (default: newest publication/* on the remote)")
    parser.add_argument("--source-dir", type=Path,
                        help="use an existing law-xml-codified checkout instead of fetching")
    parser.add_argument("--skip-db", action="store_true", help="skip database migration step")
    parser.add_argument("--yes", "-y", action="store_true", help="auto-confirm (skip prompt)")
    args = parser.parse_args()

    if not args.yes:
        response = input("Load COMAR from the official XML and write data files? (y/N): ")
        if response.lower() not in ("y", "yes"):
            print("Cancelled.")
            return

    ok = XMLPipeline(ref=args.ref, source_dir=args.source_dir).run(skip_db=args.skip_db)
    print("\nReady to use!" if ok else "\nPipeline failed")


if __name__ == "__main__":
    main()
