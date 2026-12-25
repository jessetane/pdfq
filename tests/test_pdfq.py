from __future__ import annotations

import json
import struct
from dataclasses import dataclass, field
from pathlib import Path

import pytest

import pdfq


def _escape_pdf_text(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _pdf_string(text: str) -> str:
    return f"({_escape_pdf_text(text)})"


def _empty_nodes() -> list[_OutlineNode]:
    return []


@dataclass
class _OutlineNode:
    obj_id: int
    title: str
    page: int | None
    parent_id: int
    children: list[_OutlineNode] = field(default_factory=_empty_nodes)


def make_pdf(
    path: Path,
    *,
    pages: list[list[str]] | None = None,
    title: str | None = None,
    author: str | None = None,
    outline: list[tuple[int, str, int | None]] | None = None,
    encrypt: bool = False,
) -> Path:
    """Write a minimal valid PDF 1.4 file with optional metadata and bookmarks."""
    page_lines: list[list[str]] = [[]] if pages is None else pages
    objects: list[bytes] = []

    def add_obj(body: bytes) -> int:
        objects.append(body)
        return len(objects)

    catalog_id = add_obj(b"")
    pages_id = add_obj(b"")
    font_id = add_obj(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    page_ids: list[int] = []
    for lines in page_lines:
        stream_parts = ["BT", "/F1 12 Tf", "72 720 Td"]
        for i, line in enumerate(lines):
            if i > 0:
                stream_parts.append("0 -16 Td")
            stream_parts.append(f"{_pdf_string(line)} Tj")
        stream_parts.append("ET")
        stream = "\n".join(stream_parts).encode("latin-1")
        content_id = add_obj(
            f"<< /Length {len(stream)} >>\nstream\n".encode("ascii") + stream + b"\nendstream"
        )
        page_id = add_obj(
            (
                f"<< /Type /Page /Parent {pages_id} 0 R /MediaBox [0 0 612 792] "
                f"/Resources << /Font << /F1 {font_id} 0 R >> >> /Contents {content_id} 0 R >>"
            ).encode("ascii")
        )
        page_ids.append(page_id)
    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects[pages_id - 1] = (f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>").encode(
        "ascii"
    )

    catalog_extra = ""
    if outline:
        outlines_root_id = add_obj(b"")
        root = _OutlineNode(obj_id=outlines_root_id, title="", page=None, parent_id=0)
        stack: list[_OutlineNode] = [root]
        nodes: list[_OutlineNode] = []
        for level, heading, page_num in outline:
            while len(stack) > level:
                stack.pop()
            parent = stack[-1]
            node_id = add_obj(b"")
            node = _OutlineNode(
                obj_id=node_id, title=heading, page=page_num, parent_id=parent.obj_id
            )
            parent.children.append(node)
            stack.append(node)
            nodes.append(node)
        objects[outlines_root_id - 1] = (
            f"<< /Type /Outlines /First {root.children[0].obj_id} 0 R "
            f"/Last {root.children[-1].obj_id} 0 R /Count {len(nodes)} >>"
        ).encode("ascii")
        for parent in [root, *nodes]:
            for idx, child in enumerate(parent.children):
                fields = [f"/Title {_pdf_string(child.title)}", f"/Parent {parent.obj_id} 0 R"]
                if idx > 0:
                    fields.append(f"/Prev {parent.children[idx - 1].obj_id} 0 R")
                if idx < len(parent.children) - 1:
                    fields.append(f"/Next {parent.children[idx + 1].obj_id} 0 R")
                if child.children:
                    fields.append(f"/First {child.children[0].obj_id} 0 R")
                    fields.append(f"/Last {child.children[-1].obj_id} 0 R")
                    fields.append(f"/Count {len(child.children)}")
                if child.page is not None:
                    dest_page = page_ids[child.page - 1]
                    fields.append(f"/Dest [{dest_page} 0 R /Fit]")
                objects[child.obj_id - 1] = ("<< " + " ".join(fields) + " >>").encode("latin-1")
        catalog_extra = f" /Outlines {outlines_root_id} 0 R"
    objects[catalog_id - 1] = f"<< /Type /Catalog /Pages {pages_id} 0 R{catalog_extra} >>".encode(
        "ascii"
    )

    trailer_extra = ""
    if title is not None or author is not None:
        info_fields: list[str] = []
        if title is not None:
            info_fields.append(f"/Title {_pdf_string(title)}")
        if author is not None:
            info_fields.append(f"/Author {_pdf_string(author)}")
        info_id = add_obj(("<< " + " ".join(info_fields) + " >>").encode("latin-1"))
        trailer_extra += f" /Info {info_id} 0 R"
    if encrypt:
        owner = (b"\x01" * 32).hex()
        user = (b"\x02" * 32).hex()
        encrypt_id = add_obj(
            f"<< /Filter /Standard /V 1 /R 2 /P -4 /O <{owner}> /U <{user}> >>".encode("ascii")
        )
        trailer_extra += f" /Encrypt {encrypt_id} 0 R"

    buf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj_num, body in enumerate(objects, start=1):
        offsets.append(len(buf))
        buf.extend(f"{obj_num} 0 obj\n".encode("ascii"))
        buf.extend(body)
        buf.extend(b"\nendobj\n")
    xref_pos = len(buf)
    buf.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    buf.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        buf.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    buf.extend(
        (
            f"trailer\n<< /Size {len(objects) + 1} /Root {catalog_id} 0 R{trailer_extra} >>\n"
            f"startxref\n{xref_pos}\n%%EOF\n"
        ).encode("ascii")
    )
    path.write_bytes(buf)
    return path


def run_cli(
    capsys: pytest.CaptureFixture[str],
    *args: str,
) -> tuple[int, str, str]:
    code = pdfq.main(list(args))
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_parse_page_range_valid() -> None:
    assert pdfq.parse_page_range("5", 10) == [4]
    assert pdfq.parse_page_range("2-4", 10) == [1, 2, 3]
    assert pdfq.parse_page_range("5, 1, 3-4, 3", 10) == [0, 2, 3, 4]


@pytest.mark.parametrize(
    "spec,num_pages",
    [
        ("", 5),
        ("   ", 5),
        ("1,", 5),
        (",2", 5),
        ("1-2-3", 5),
        ("-3", 5),
        ("3-", 5),
        ("abc", 5),
        ("0", 5),
        ("0-2", 5),
        ("10-5", 12),
        ("6", 5),
        ("1-999", 5),
        ("1", 0),
    ],
)
def test_parse_page_range_rejects_bad_input(spec: str, num_pages: int) -> None:
    with pytest.raises(pdfq.PdfqError):
        pdfq.parse_page_range(spec, num_pages)


def test_clean_meta_handles_none_and_blank() -> None:
    assert pdfq.clean_meta(None) is None
    assert pdfq.clean_meta("") is None
    assert pdfq.clean_meta("   ") is None
    assert pdfq.clean_meta("  Title  ") == "Title"


def test_info_metadata_and_json(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with_meta = make_pdf(
        tmp_path / "a.pdf",
        pages=[["hello"], ["world"]],
        title="Guide",
        author="Ada",
        outline=[(1, "Intro", 1)],
    )
    without_meta = make_pdf(tmp_path / "b.pdf", pages=[["plain"]])
    code, out, err = run_cli(capsys, "info", str(with_meta), "--json")
    assert code == 0 and err == ""
    data = json.loads(out)
    assert len(data) == 1
    assert data[0]["path"] == str(with_meta)
    assert data[0]["pages"] == 2
    assert data[0]["size_bytes"] == with_meta.stat().st_size
    assert data[0]["title"] == "Guide"
    assert data[0]["author"] == "Ada"
    assert data[0]["toc_entries"] == 1

    code, out, err = run_cli(capsys, "info", str(without_meta), "--json")
    assert code == 0 and err == ""
    empty_data = json.loads(out)
    assert empty_data[0]["title"] is None
    assert empty_data[0]["author"] is None
    assert empty_data[0]["toc_entries"] == 0


def test_info_preserves_abs_and_rel_paths(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    sample = make_pdf(docs / "sample.pdf", pages=[["x"]])

    code, out, _ = run_cli(capsys, "info", str(sample))
    assert code == 0
    assert out.startswith(f"{sample}: 1 pages")

    monkeypatch.chdir(tmp_path)
    code, out, _ = run_cli(capsys, "info", "docs")
    assert code == 0
    assert out.startswith("docs/sample.pdf: 1 pages")


def test_toc_depth_and_paths(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    pdf_a = make_pdf(
        tmp_path / "a.pdf",
        pages=[["p1"], ["p2"], ["p3"]],
        outline=[
            (1, "Part 1", 1),
            (2, "Chapter 1", 2),
            (3, "Section 1.1", 3),
            (1, "Unlinked", None),
        ],
    )
    make_pdf(tmp_path / "b.pdf", pages=[["p1"]])

    code, out, err = run_cli(capsys, "toc", str(pdf_a), "--depth", "1", "--json")
    assert code == 0 and err == ""
    entries = json.loads(out)[0]["entries"]
    assert entries == [
        {"level": 1, "title": "Part 1", "page": 1},
        {"level": 1, "title": "Unlinked", "page": None},
    ]

    code, out, err = run_cli(capsys, "toc", str(pdf_a), "--depth", "2", "--json")
    assert code == 0 and err == ""
    assert [e["title"] for e in json.loads(out)[0]["entries"]] == [
        "Part 1",
        "Chapter 1",
        "Unlinked",
    ]

    for bad_depth in ("0", "-1"):
        code, out, err = run_cli(capsys, "toc", str(pdf_a), "--depth", bad_depth)
        assert code == 1 and out == ""
        assert "--depth must be >= 1" in err

    code, out, err = run_cli(capsys, "toc", str(tmp_path))
    assert code == 0 and err == ""
    assert f"=== {pdf_a} ===" in out
    assert "no table of contents / bookmarks found" in out


def test_search_wrapped_lines_sorted_dirs_and_snippet_centering(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    (tmp_path / "z_dir").mkdir()
    (tmp_path / "a_dir").mkdir()
    pdf_z = make_pdf(
        tmp_path / "z_dir" / "z.pdf",
        pages=[["alpha beta", "gamma delta"]],
    )
    pdf_a = make_pdf(
        tmp_path / "a_dir" / "a.pdf",
        pages=[
            [" ".join(["word"] * 8)] * 4 + ["NEEDLE"] + [" ".join(["tail"] * 8)] * 4,
            ["beta gamma again"],
        ],
    )

    code, out, err = run_cli(capsys, "search", str(tmp_path), "beta gamma", "--json")
    assert code == 0 and err == ""
    result = json.loads(out)
    assert result["total_hits"] == 2
    assert result["truncated"] == 0
    assert [hit["path"] for hit in result["hits"]] == [str(pdf_a), str(pdf_z)]
    assert [hit["page"] for hit in result["hits"]] == [2, 1]

    code, out, err = run_cli(capsys, "search", str(pdf_a), "needle", "-c", "30", "--json")
    assert code == 0 and err == ""
    snippet = json.loads(out)["hits"][0]["snippet"]
    assert "NEEDLE" in snippet
    assert len(snippet) == 30

    code, out, err = run_cli(capsys, "search", str(pdf_a), "absent", "--json")
    assert code == 0 and err == ""
    assert json.loads(out) == {"query": "absent", "total_hits": 0, "truncated": 0, "hits": []}

    code, out, err = run_cli(capsys, "search", str(pdf_a), "absent")
    assert code == 0 and err == ""
    assert 'no results for "absent"' in out


def test_search_truncation_and_validation(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    doc = make_pdf(tmp_path / "many.pdf", pages=[["term one", "term two", "term three"]])
    code, out, err = run_cli(capsys, "search", str(doc), "term", "--max", "2", "--json")
    assert code == 0 and err == ""
    result = json.loads(out)
    assert result["total_hits"] == 3
    assert result["truncated"] == 1
    assert len(result["hits"]) == 2

    for args in (
        ("search", str(doc), "   "),
        ("search", str(doc), "term", "--max", "0"),
        ("search", str(doc), "term", "--context", "0"),
        ("search", str(tmp_path), "term", "-p", "1"),
    ):
        code, out, err = run_cli(capsys, *args)
        assert code == 1 and out == "" and err.startswith("error: ")


def test_search_pages_filter(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    doc = make_pdf(
        tmp_path / "scoped.pdf",
        pages=[["target one"], ["target two"], ["target three"], ["target four"]],
    )
    code, out, err = run_cli(capsys, "search", str(doc), "target", "-p", "2-3", "--json")
    assert code == 0 and err == ""
    result = json.loads(out)
    assert result["total_hits"] == 2
    assert [hit["page"] for hit in result["hits"]] == [2, 3]


def test_search_regex_and_validation(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    doc = make_pdf(
        tmp_path / "rx.pdf",
        pages=[["tight en the bolt", "torque 25X00"], ["story limit", "height cap"]],
    )
    code, out, err = run_cli(capsys, "search", str(doc), r"tight ?en|height cap", "-r", "--json")
    assert code == 0 and err == ""
    result = json.loads(out)
    assert result["total_hits"] == 2
    assert [hit["page"] for hit in result["hits"]] == [1, 2]

    code, out, err = run_cli(capsys, "search", str(doc), "25.00", "--json")
    assert code == 0 and err == ""
    assert json.loads(out)["total_hits"] == 0

    for bad_pattern, snippet in (
        ("[unclosed", "invalid regex"),
        (".*", "matches empty string"),
        ("a*", "matches empty string"),
        ("foo|", "matches empty string"),
        ("", "cannot be empty"),
    ):
        code, out, err = run_cli(capsys, "search", str(doc), bad_pattern, "-r")
        assert code == 1 and out == "" and snippet in err


def test_read_default_range_and_json(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    doc = make_pdf(
        tmp_path / "four.pdf",
        pages=[["page one"], ["page two"], ["page three"], ["page four"]],
    )
    code, out, err = run_cli(capsys, "read", str(doc))
    assert code == 0 and err == ""
    assert "(showing pages 1-3 of 4; use --pages/-p to specify)" in out
    assert "page three" in out and "page four" not in out

    code, out, err = run_cli(capsys, "read", str(doc), "-p", "2,4", "--json")
    assert code == 0 and err == ""
    assert json.loads(out) == {
        "path": str(doc),
        "total_pages": 4,
        "pages": [
            {"page": 2, "text": "page two"},
            {"page": 4, "text": "page four"},
        ],
    }

    code, out, err = run_cli(capsys, "read", str(doc), "-p", "10-5")
    assert code == 1 and out == "" and "reversed page range" in err


def test_read_rejects_single_pdf_directory(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    only_dir = tmp_path / "single"
    only_dir.mkdir()
    make_pdf(only_dir / "only.pdf", pages=[["hello"]])
    code, out, err = run_cli(capsys, "read", str(only_dir))
    assert code == 1 and out == ""
    assert "requires a single PDF file" in err


def test_error_handling_for_missing_invalid_corrupt_and_encrypted(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    missing = tmp_path / "missing.pdf"
    not_pdf = tmp_path / "notes.txt"
    not_pdf.write_text("hi")
    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    corrupt = tmp_path / "corrupt.pdf"
    corrupt.write_bytes(b"definitely not a pdf")
    encrypted = make_pdf(tmp_path / "locked.pdf", pages=[["secret"]], encrypt=True)

    for path, snippet in (
        (missing, "not found"),
        (not_pdf, "not a PDF file"),
        (empty_dir, "no PDF files found"),
        (corrupt, "unreadable PDF"),
        (encrypted, "Incorrect password"),
    ):
        code, out, err = run_cli(capsys, "info", str(path), "--json")
        assert code == 1 and out == "" and snippet in err


def test_zero_page_pdf_fails_loud_on_read(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    zero = make_pdf(tmp_path / "zero.pdf", pages=[])
    code, out, err = run_cli(capsys, "read", str(zero))
    assert code == 1 and out == "" and "unreadable PDF" in err


def test_render_writes_valid_pngs_and_json(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    doc = make_pdf(tmp_path / "manual.pdf", pages=[["page one"], ["page two"]])
    out_dir = tmp_path / "pages"
    code, out, err = run_cli(
        capsys, "render", str(doc), "-p", "2", "-o", str(out_dir), "--dpi", "72", "--json"
    )
    assert code == 0 and err == ""
    data = json.loads(out)
    assert data["path"] == str(doc)
    assert data["total_pages"] == 2
    assert data["dpi"] == 72
    assert len(data["pages"]) == 1
    page = data["pages"][0]
    png_path = Path(page["output"])
    assert png_path == out_dir / "manual-p2.png"
    png = png_path.read_bytes()
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    width, height = struct.unpack(">II", png[16:24])
    assert (width, height) == (page["width"], page["height"]) == (612, 792)

    code, out, err = run_cli(capsys, "render", str(doc), "-p", "1", "-o", str(out_dir))
    assert code == 0 and err == ""
    assert out.strip() == str(out_dir / "manual-p1.png")


def test_render_validation(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    only_dir = tmp_path / "single"
    only_dir.mkdir()
    doc = make_pdf(only_dir / "only.pdf", pages=[["hello"]])
    bad_out = tmp_path / "never-created"

    for args, snippet in (
        (("render", str(only_dir), "-p", "1"), "requires a single PDF file"),
        (("render", str(doc), "-p", "1", "--dpi", "0"), "--dpi must be >= 1"),
        (("render", str(doc), "-p", "5", "-o", str(bad_out)), "out of range"),
    ):
        code, out, err = run_cli(capsys, *args)
        assert code == 1 and out == "" and snippet in err
    assert not bad_out.exists()
