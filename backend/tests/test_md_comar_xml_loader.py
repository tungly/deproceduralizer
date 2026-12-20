"""
Tests for the official-XML COMAR loader (scripts.md_comar_xml_loader).

Builds a miniature law-xml-codified tree in tmp_path that mirrors the real
layout (us/md/exec/comar/<title>/<subtitle>/<chapter>.xml with XInclude
index files). No network calls.
"""
from pathlib import Path

import pytest

from scripts import md_comar_xml_loader as loader

HEADER = (
    "<?xml version='1.0' encoding='utf-8'?>\n"
    '<{tag} xmlns="https://open.law/schemas/library" '
    'xmlns:xi="http://www.w3.org/2001/XInclude">'
)


def _xml(tag: str, body: str) -> str:
    return HEADER.format(tag=tag) + body + f"</{tag}>"


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


CHAPTER_51 = """
  <prefix>Chapter</prefix><num>51</num>
  <heading>Maryland Building Performance Standards</heading>
  <section>
    <prefix>Regulation</prefix><num>.01</num><heading>Title.</heading>
    <text>This chapter may be cited as the <em>Building</em> Standards.</text>
    <annotations/>
  </section>
  <section>
    <prefix>Regulation</prefix><num>.01-1</num><heading>Incorporation by Reference.</heading>
    <para>
      <num>A.</num>
      <text>See <cite path="|09|12|51|.06|B.">Regulation .06B of this chapter</cite> and
        <cite doc="Md. Code" path="gps|12-509">Public Safety Article, §12-509</cite>.</text>
      <para>
        <num>(1)</num>
        <text>Nested item.</text>
      </para>
    </para>
    <para>
      <num>B.</num>
      <text>Add the following table:</text>
      <text>
        <table><thead><tr><th>Age</th><th>Percent</th></tr></thead>
          <tbody><tr><td>65—69</td><td>30 | percent</td></tr>
                 <tr><td colspan="2">Spanning row</td></tr></tbody></table>
      </text>
    </para>
    <para><num>C.</num><text><img alt="A parking sign." src="data:image/png;base64,AAAA"/></text></para>
    <annotations/>
  </section>
  <section>
    <prefix>Regulation</prefix><num>.02</num><heading>Repealed.</heading>
    <reason>Repealed</reason>
    <annotations/>
  </section>
  <annotations>
    <annotation type="Authority" dest="container">Public Safety Article, §12-503</annotation>
    <annotation type="History" subtype="Administrative History" dest="container">Effective date:</annotation>
    <annotation type="History" subtype="Administrative History" dest="container">Adopted effective June 5, 1995 (22:11 Md. R. 818)</annotation>
    <annotation type="History" display="false" target-path="09|12|51|.01" eff="2026-01-05"/>
  </annotations>
  <attachments>
    <attachment name="09.12.51-appendix-A" url="/us/md/exec/comar/initial-attachments/09.12.51-appendix-A.pdf"/>
  </attachments>
"""


@pytest.fixture
def comar_tree(tmp_path):
    base = tmp_path / "us/md/exec/comar"
    _write(base / "index.xml", _xml("document", """
      <xi:include href="./09/index.xml"/>
      <xi:include href="./26/index.xml"/>
      <xi:include href="./30/index.xml"/>"""))
    # Title 09: subtitle 12 has an in-scope chapter, an out-of-scope chapter and a vacant range
    _write(base / "09/index.xml", _xml("container", """
      <prefix>Title</prefix><num>09</num><heading>MARYLAND DEPARTMENT OF LABOR</heading>
      <xi:include href="./02/index.xml"/>
      <xi:include href="./12/index.xml"/>"""))
    _write(base / "09/02/index.xml", _xml("container", """
      <prefix>Subtitle</prefix><num>02</num><reason>VACANT</reason>"""))
    _write(base / "09/12/index.xml", _xml("container", """
      <prefix>Subtitle</prefix><num>12</num><heading>DIVISION OF LABOR AND INDUSTRY</heading>
      <xi:include href="./01.xml"/>
      <xi:include href="./03—10.xml"/>
      <xi:include href="./51.xml"/>"""))
    _write(base / "09/12/01.xml", _xml("container", """
      <prefix>Chapter</prefix><num>01</num><heading>Board of Boiler Rules</heading>
      <section><prefix>Regulation</prefix><num>.01</num><heading>Scope.</heading>
        <text>Out of scope text.</text><annotations/></section>
      <annotations/>"""))
    _write(base / "09/12/03—10.xml", _xml("container", """
      <prefix>Chapters</prefix><num>03—10</num><reason>VACANT</reason>"""))
    _write(base / "09/12/51.xml", _xml("container", CHAPTER_51))
    # Title 26: whole subtitle 16 in scope
    _write(base / "26/index.xml", _xml("container", """
      <prefix>Title</prefix><num>26</num><heading>DEPARTMENT OF THE ENVIRONMENT</heading>
      <xi:include href="./16/index.xml"/>"""))
    _write(base / "26/16/index.xml", _xml("container", """
      <prefix>Subtitle</prefix><num>16</num><heading>LEAD</heading>
      <xi:include href="./02.xml"/>"""))
    _write(base / "26/16/02.xml", _xml("container", """
      <prefix>Chapter</prefix><num>02</num><heading>Reduction of Lead Risk in Housing</heading>
      <section><prefix>Regulation</prefix><num>.02</num><heading>Definitions.</heading>
        <para><num>A.</num><text>Words have the meanings indicated.</text></para><annotations/></section>
      <annotations/>"""))
    # Title 30 is not in the sparse checkout: its include must be skipped
    return tmp_path


SCOPE = ["09.12.51", "26.16"]


@pytest.fixture
def records(comar_tree):
    return loader.parse_comar(comar_tree, SCOPE, commit="abc123")


def _by_citation(records):
    return {r["citation"]: r for r in records}


class TestParseComar:
    def test_levels_and_order(self, records):
        assert [(r["citation"], r["hierarchy_level"]) for r in records] == [
            ("09", "title"),
            ("09.12", "subtitle"),
            ("09.12.51", "chapter"),
            ("09.12.51.01", "section"),
            ("09.12.51.01-1", "section"),
            ("26", "title"),
            ("26.16", "subtitle"),
            ("26.16.02", "chapter"),
            ("26.16.02.02", "section"),
        ]
        assert [r["source_index"] for r in records] == list(range(len(records)))

    def test_parse_is_deterministic(self, comar_tree, records):
        assert loader.parse_comar(comar_tree, SCOPE, commit="abc123") == records

    def test_out_of_scope_and_vacant_are_skipped(self, records):
        cites = _by_citation(records)
        assert "09.12.01" not in cites          # chapter outside the scope
        assert "09.02" not in cites             # vacant subtitle
        assert "09.12.51.02" not in cites       # repealed regulation
        assert not any(c.startswith("09.12.03") for c in cites)

    def test_parent_links(self, records):
        cites = _by_citation(records)
        def parent(c):
            idx = cites[c]["parent_source_index"]
            return None if idx is None else records[idx]["citation"]
        assert parent("09") is None
        assert parent("09.12") == "09"
        assert parent("09.12.51") == "09.12"
        assert parent("09.12.51.01-1") == "09.12.51"
        assert parent("26.16.02.02") == "26.16.02"

    def test_hierarchy_fields(self, records):
        r = _by_citation(records)["09.12.51.01-1"]
        assert r["comar_title"] == "09"
        assert r["comar_title_name"] == "MARYLAND DEPARTMENT OF LABOR"
        assert r["comar_subtitle"] == "12"
        assert r["comar_chapter"] == "09.12.51"
        assert r["comar_chapter_name"] == "Maryland Building Performance Standards"
        assert r["comar_section"] == "09.12.51.01-1"
        assert r["comar_section_name"] == "Incorporation by Reference"
        assert r["comar_part"] is None
        assert r["url_type"] == "regulation"
        assert r["title"] == "COMAR 09.12.51.01-1 - Incorporation by Reference"
        assert r["hierarchy_path"].endswith(
            "Chapter 09.12.51 - Maryland Building Performance Standards"
            " > Regulation 09.12.51.01-1 - Incorporation by Reference")

    def test_urls_and_provenance(self, records):
        r = _by_citation(records)["09.12.51.01"]
        assert r["url"] == "https://regs.maryland.gov/us/md/exec/comar/09.12.51.01"
        assert r["scraped_from_url"] == (
            "https://github.com/maryland-dsd/law-xml-codified/blob/abc123/us/md/exec/comar/09/12/51.xml")

    def test_no_commit_means_no_blob_url(self, comar_tree):
        records = loader.parse_comar(comar_tree, SCOPE, commit=None)
        assert all(r["scraped_from_url"] is None for r in records)


class TestSectionText:
    def test_inline_markup_flattened(self, records):
        assert _by_citation(records)["09.12.51.01"]["content"] == (
            "This chapter may be cited as the Building Standards.")

    def test_paragraphs_cites_tables_images(self, records):
        content = _by_citation(records)["09.12.51.01-1"]["content"]
        lines = content.split("\n")
        assert lines[0] == ("A. See Regulation .06B of this chapter and "
                            "Public Safety Article, §12-509.")
        assert lines[1] == "(1) Nested item."
        assert lines[2] == "B. Add the following table:"
        assert lines[3:7] == [
            "| Age | Percent |",
            "| --- | --- |",
            "| 65—69 | 30 \\| percent |",
            "| Spanning row |  |",
        ]
        assert lines[7] == "C. [Image: A parking sign.]"

    def test_cleaned_content_matches_content(self, records):
        assert all(r["cleaned_content"] == r["content"] for r in records)


class TestContainerContent:
    def test_chapter_toc_notes_and_attachments(self, records):
        content = _by_citation(records)["09.12.51"]["content"]
        toc, notes, attachments = content.split("\n\n")
        assert toc.split("\n") == [".01 Title", ".01-1 Incorporation by Reference", ".02 Repealed"]
        assert notes.split("\n") == [
            "Authority: Public Safety Article, §12-503",
            "Administrative History: Adopted effective June 5, 1995 (22:11 Md. R. 818)",
        ]
        assert attachments == (
            "[Attachment: 09.12.51-appendix-A "
            "(https://regs.maryland.gov/us/md/exec/comar/initial-attachments/09.12.51-appendix-A.pdf)]")

    def test_subtitle_and_title_toc_list_all_children(self, records):
        cites = _by_citation(records)
        assert cites["09.12"]["content"].split("\n") == [
            "Chapter 01 Board of Boiler Rules",
            "Chapter 03—10 [Vacant]",
            "Chapter 51 Maryland Building Performance Standards",
        ]
        assert cites["09"]["content"].split("\n") == [
            "Subtitle 02 [Vacant]",
            "Subtitle 12 DIVISION OF LABOR AND INDUSTRY",
        ]


class TestFetchHelpers:
    def test_title_dirs_for_scope(self):
        assert loader.title_dirs_for_scope(["09.12.51", "05.03", "09.08", "26.16"]) == [
            "us/md/exec/comar/05", "us/md/exec/comar/09", "us/md/exec/comar/26"]

    def test_latest_publication_ref(self, monkeypatch):
        listing = "\n".join(f"{i:040x}\trefs/heads/{ref}" for i, ref in enumerate([
            "publication/2026-11-24.2026-12-04",
            "publication/2026-12-10",
            "publication/2026-11-24.2026-12-04-01",
            "publication/2026-12-10.2026-12-18",
            "publication/2026-12-10.2026-12-10",
        ]))
        monkeypatch.setattr(loader, "_git", lambda *args, cwd=None: listing)
        assert loader.latest_publication_ref() == "publication/2026-12-10.2026-12-18"

    def test_git_error_includes_git_message(self, tmp_path):
        with pytest.raises(RuntimeError, match="not a git repository"):
            loader._git("rev-parse", "HEAD", cwd=tmp_path)

    def test_latest_publication_ref_requires_branches(self, monkeypatch):
        monkeypatch.setattr(loader, "_git", lambda *args, cwd=None: "")
        with pytest.raises(RuntimeError):
            loader.latest_publication_ref()


class TestStableSourceIndex:
    def test_new_regulation_does_not_shift_others(self, comar_tree, records):
        known = {r["citation"]: r["source_index"] for r in records}
        # a new publication inserts a regulation early in citation order
        chapter = comar_tree / "us/md/exec/comar/09/12/51.xml"
        chapter.write_text(chapter.read_text(encoding="utf-8").replace(
            "<section>", "<section><prefix>Regulation</prefix><num>.00-1</num>"
            "<heading>New.</heading><text>Inserted text.</text><annotations/></section><section>", 1),
            encoding="utf-8")
        reloaded = _by_citation(loader.parse_comar(comar_tree, SCOPE, commit="abc123", known_indices=known))
        assert {c: reloaded[c]["source_index"] for c in known} == known
        assert reloaded["09.12.51.00-1"]["source_index"] == max(known.values()) + 1
        assert reloaded["09.12.51.00-1"]["parent_source_index"] == known["09.12.51"]
        assert reloaded["26.16.02.02"]["parent_source_index"] == known["26.16.02"]


class TestScopeGuard:
    def test_unmatched_scope(self, records):
        assert loader.unmatched_scope(records, SCOPE) == []
        assert loader.unmatched_scope(records, SCOPE + ["09.12.99", "34.03"]) == ["09.12.99", "34.03"]

    def test_run_stops_before_db_when_scope_missing(self, records, monkeypatch):
        pipeline = loader.XMLPipeline(scope=SCOPE + ["34.03"])
        monkeypatch.setattr(pipeline, "load_xml", lambda: records)
        monkeypatch.setattr(pipeline, "step3_create_individual_files", lambda: True)
        monkeypatch.setattr(pipeline, "step4_migrate_to_database",
                            lambda: pytest.fail("step 4 must not run"))
        assert pipeline.run(skip_db=False) is False
        assert pipeline.run(skip_db=True) is True
