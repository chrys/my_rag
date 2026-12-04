"""
Unit tests for scripts/convert_to_md.py
"""

import io
from pathlib import Path
import pytest

from scripts.convert_to_md import (
    detect_csv_qa_columns,
    format_csv_as_qa,
    format_csv_as_table,
    parse_csv_file,
    parse_pdf_file,
    parse_source_file,
    collect_source_files,
    generate_compiled_markdown,
)


def test_detect_csv_qa_columns():
    headers = ["Category", "Question", "Answer", "Notes", "Extra"]
    cat, q, a, n = detect_csv_qa_columns(headers)
    assert cat == "Category"
    assert q == "Question"
    assert a == "Answer"
    assert n == "Notes"


def test_detect_csv_qa_columns_synonyms():
    headers = ["topic", "q", "a", "context"]
    cat, q, a, n = detect_csv_qa_columns(headers)
    assert cat == "topic"
    assert q == "q"
    assert a == "a"
    assert n == "context"


def test_detect_csv_non_qa():
    headers = ["id", "name", "price", "stock"]
    cat, q, a, n = detect_csv_qa_columns(headers)
    assert q is None
    assert a is None


def test_parse_csv_qa_with_categories(tmp_path: Path):
    csv_content = """category,question,answer,notes
Billing,How do I pay?,You can pay via credit card.,Invoices generated monthly.
Billing,Can I get a refund?,Yes within 14 days.,Contact support.
Security,How to reset password?,Go to Settings > Security.,Link expires in 1 hour.
"""
    csv_file = tmp_path / "faq.csv"
    csv_file.write_text(csv_content, encoding="utf-8")

    doc = parse_csv_file(csv_file, tmp_path, csv_mode="auto")
    assert doc.source_type == "csv"
    assert "Faq" in doc.title
    assert "## Category: Billing" in doc.body
    assert "## Category: Security" in doc.body
    assert "### How do I pay?" in doc.body
    assert "**Answer:** You can pay via credit card." in doc.body
    assert "**Notes:** Invoices generated monthly." in doc.body
    assert "### How to reset password?" in doc.body
    assert len(doc.sections) >= 5


def test_parse_csv_table_mode(tmp_path: Path):
    csv_content = """id,product,price
1,Widget,19.99
2,Gadget,29.99
"""
    csv_file = tmp_path / "products.csv"
    csv_file.write_text(csv_content, encoding="utf-8")

    doc = parse_csv_file(csv_file, tmp_path, csv_mode="auto")
    assert doc.source_type == "csv"
    assert "| id | product | price |" in doc.body
    assert "| 1 | Widget | 19.99 |" in doc.body
    assert "| 2 | Gadget | 29.99 |" in doc.body


def test_parse_csv_utf8_bom(tmp_path: Path):
    # Excel exports often start with UTF-8 BOM \ufeff
    csv_content = "\ufeffcategory,question,answer,notes\nGeneral,What is this?,A test.,None\n"
    csv_file = tmp_path / "bom_faq.csv"
    csv_file.write_bytes(csv_content.encode("utf-8"))

    doc = parse_csv_file(csv_file, tmp_path, csv_mode="auto")
    assert "## Category: General" in doc.body
    assert "### What is this?" in doc.body
    assert "**Answer:** A test." in doc.body


def test_collect_source_files(tmp_path: Path):
    (tmp_path / "note1.md").write_text("# Note 1", encoding="utf-8")
    (tmp_path / "sheet.csv").write_text("a,b\n1,2", encoding="utf-8")
    (tmp_path / "ignore.tmp").write_text("tmp", encoding="utf-8")

    files = collect_source_files(tmp_path, recursive=True)
    names = {f.name for f in files}
    assert "note1.md" in names
    assert "sheet.csv" in names
    assert "ignore.tmp" not in names


def test_parse_code_file_and_compact_output(tmp_path: Path):
    py_file = tmp_path / "app.py"
    py_file.write_text("def hello():\n    return 'world'\n", encoding="utf-8")

    doc = parse_source_file(py_file, tmp_path)
    assert doc.source_type == "python"
    assert "```python\ndef hello():\n    return 'world'\n```" == doc.body

    compact_md = generate_compiled_markdown([doc], tmp_path, include_toc=False, compact=True)
    assert "## `app.py`" in compact_md
    assert "Sections Outline" not in compact_md
    assert "<document" not in compact_md


def test_collect_source_files_excludes_tmp_test_dir(tmp_path: Path):
    tmp_dir = tmp_path / "tmp_test_dir"
    tmp_dir.mkdir()
    (tmp_dir / "junk.md").write_text("# Junk", encoding="utf-8")
    (tmp_path / "real.py").write_text("x = 1\n", encoding="utf-8")

    files = collect_source_files(tmp_path, recursive=True, allowed_extensions={".md", ".py"})
    names = {f.name for f in files}
    assert "real.py" in names
    assert "junk.md" not in names


def test_collect_source_files_includes_pdf(tmp_path: Path):
    (tmp_path / "brochure.pdf").write_bytes(b"%PDF-1.4 dummy")
    (tmp_path / "notes.md").write_text("# Notes", encoding="utf-8")

    files = collect_source_files(tmp_path, recursive=True)
    names = {f.name for f in files}
    assert "brochure.pdf" in names
    assert "notes.md" in names


def test_parse_pdf_file_with_and_without_page_headings(tmp_path: Path, monkeypatch):
    class _FakePage:
        def __init__(self, text: str):
            self._text = text

        def extract_text(self) -> str:
            return self._text

    class _FakeMeta:
        title = "Vasilias Wedding Brochure"

    class _FakeReader:
        def __init__(self, _path: str):
            self.metadata = _FakeMeta()
            self.pages = [
                _FakePage("Welcome to Vasilias.\n\n\nCelebrate with us.   "),
                _FakePage("   "),  # blank page skipped
                _FakePage("Ceremony details\nCourtyard & Garden."),
            ]

    import pypdf

    monkeypatch.setattr(pypdf, "PdfReader", _FakeReader)

    pdf_file = tmp_path / "brochure-2028.pdf"
    pdf_file.write_bytes(b"%PDF-1.4 dummy")

    doc_with_pages = parse_source_file(pdf_file, tmp_path)
    assert doc_with_pages.source_type == "pdf"
    assert doc_with_pages.title == "Vasilias Wedding Brochure"
    assert "# Vasilias Wedding Brochure" in doc_with_pages.body
    assert "## Page 1" in doc_with_pages.body
    assert "## Page 2" not in doc_with_pages.body
    assert "## Page 3" in doc_with_pages.body
    assert "Celebrate with us." in doc_with_pages.body
    assert "page_count: 3" in (doc_with_pages.frontmatter or "")

    doc_single_section = parse_pdf_file(pdf_file, tmp_path, include_page_headings=False)
    assert "# Vasilias Wedding Brochure" in doc_single_section.body
    assert "## Page 1" not in doc_single_section.body
    assert "Ceremony details" in doc_single_section.body
    assert len(doc_single_section.sections) == 1
