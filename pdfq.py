"""Token-efficient PDF CLI for LLM workflows.

Strategy: info -> toc -> search -> read / render. Never dump full documents.
"""

from __future__ import annotations

import argparse
import json
import re
import struct
import sys
import textwrap
import zlib
from collections.abc import Buffer, Generator, Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Protocol, TypedDict, cast

import pypdfium2 as pdfium  # pyright: ignore[reportMissingTypeStubs]


class PdfqError(Exception):
    """Domain or usage error reported cleanly at the CLI boundary."""


class _PdfDest(Protocol):
    def get_index(self) -> int | None: ...


class _PdfBookmark(Protocol):
    level: int

    def get_title(self) -> str: ...
    def get_dest(self) -> _PdfDest | None: ...


class _PdfTextPage(Protocol):
    def close(self) -> None: ...
    def get_text_bounded(self) -> str: ...


class _PdfBitmap(Protocol):
    width: int
    height: int
    stride: int
    buffer: Buffer

    def close(self) -> None: ...


class _PdfPage(Protocol):
    def close(self) -> None: ...
    def get_textpage(self) -> _PdfTextPage: ...
    def render(self, *, scale: float, rev_byteorder: bool) -> _PdfBitmap: ...


class _PdfDoc(Protocol):
    def __enter__(self) -> _PdfDoc: ...
    def __exit__(self, *args: object) -> None: ...
    def __len__(self) -> int: ...
    def get_metadata_dict(self) -> dict[str, str]: ...
    def get_toc(self) -> Iterator[_PdfBookmark]: ...
    def get_page(self, index: int) -> _PdfPage: ...


class InfoRecord(TypedDict):
    path: str
    pages: int
    size_bytes: int
    title: str | None
    author: str | None
    toc_entries: int


class TocEntry(TypedDict):
    level: int
    title: str
    page: int | None


class TocRecord(TypedDict):
    path: str
    entries: list[TocEntry]


class SearchHit(TypedDict):
    path: str
    page: int
    snippet: str


class SearchResult(TypedDict):
    query: str
    total_hits: int
    truncated: int
    hits: list[SearchHit]


class PageText(TypedDict):
    page: int
    text: str


class ReadResult(TypedDict):
    path: str
    total_pages: int
    pages: list[PageText]


class RenderedPage(TypedDict):
    page: int
    output: str
    width: int
    height: int


class RenderResult(TypedDict):
    path: str
    total_pages: int
    dpi: int
    pages: list[RenderedPage]


@contextmanager
def open_pdf(path: Path) -> Generator[_PdfDoc]:
    """Open a PDF with pypdfium2 and close it on exit."""
    try:
        doc = cast(_PdfDoc, pdfium.PdfDocument(path))
    except pdfium.PdfiumError as exc:
        raise PdfqError(f"{path}: unreadable PDF ({exc})") from exc
    with doc:
        yield doc


def read_toc(doc: _PdfDoc) -> list[TocEntry]:
    """Read document outline entries with 1-indexed levels and page numbers."""
    entries: list[TocEntry] = []
    for bookmark in doc.get_toc():
        dest = bookmark.get_dest()
        page_index = None if dest is None else dest.get_index()
        entries.append(
            {
                "level": bookmark.level + 1,
                "title": bookmark.get_title().strip(),
                "page": None if page_index is None else page_index + 1,
            }
        )
    return entries


def read_page_text(doc: _PdfDoc, index: int) -> str:
    """Extract normalized page text with full Unicode support."""
    with closing(doc.get_page(index)) as page, closing(page.get_textpage()) as textpage:
        raw = textpage.get_text_bounded()
    return raw.replace("\r\n", "\n").replace("\r", "\n")


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(tag + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)


def encode_png(rgb: bytes, width: int, height: int, stride: int) -> bytes:
    """Encode an 8-bit RGB buffer into PNG bytes."""
    row_bytes = width * 3
    raw = b"".join(b"\x00" + rgb[y * stride : y * stride + row_bytes] for y in range(height))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", zlib.compress(raw, level=6))
        + _png_chunk(b"IEND", b"")
    )


def render_page_png(doc: _PdfDoc, index: int, dpi: int) -> tuple[bytes, int, int]:
    """Rasterize a page to PNG bytes at the requested DPI."""
    with (
        closing(doc.get_page(index)) as page,
        closing(page.render(scale=dpi / 72, rev_byteorder=True)) as bitmap,
    ):
        png = encode_png(bytes(bitmap.buffer), bitmap.width, bitmap.height, bitmap.stride)
        return png, bitmap.width, bitmap.height


def single_pdf(target: Path, command: str) -> Path:
    """Validate that target refers to a single PDF file, not a directory."""
    if target.is_dir():
        raise PdfqError(f"{target}: '{command}' requires a single PDF file, not a directory")
    return find_pdfs(target)[0]


def find_pdfs(target: Path) -> list[Path]:
    """Return sorted PDF paths for a file or recursive directory walk."""
    if not target.exists():
        raise PdfqError(f"{target}: not found")
    if target.is_file():
        if target.suffix.lower() != ".pdf":
            raise PdfqError(f"{target}: not a PDF file")
        return [target]
    if target.is_dir():
        pdfs: list[Path] = []
        for root, dirs, files in target.walk():
            dirs.sort()
            for name in sorted(files):
                if name.lower().endswith(".pdf"):
                    pdfs.append(root / name)
        if not pdfs:
            raise PdfqError(f"{target}: no PDF files found")
        return pdfs
    raise PdfqError(f"{target}: not a PDF file or directory")


def parse_page_range(spec: str, num_pages: int) -> list[int]:
    """Parse a 1-indexed range spec like '5', '5-10', '1,3,5-7' into 0-indexed pages."""
    if num_pages < 1:
        raise PdfqError("document has 0 pages")
    if not spec.strip():
        raise PdfqError("page range cannot be empty")
    pages: set[int] = set()
    for part in spec.split(","):
        token = part.strip()
        if not token:
            raise PdfqError(f"invalid page range {spec!r}: empty segment")
        if "-" in token:
            bounds = token.split("-")
            if len(bounds) != 2 or not bounds[0].strip() or not bounds[1].strip():
                raise PdfqError(f"invalid page range {token!r}")
            try:
                start = int(bounds[0])
                end = int(bounds[1])
            except ValueError as exc:
                raise PdfqError(f"invalid page number in {token!r}") from exc
            if start < 1 or end < 1:
                raise PdfqError(f"page numbers must be >= 1: {token!r}")
            if start > end:
                raise PdfqError(f"reversed page range {token!r}")
            if end > num_pages:
                raise PdfqError(f"page range {token!r} out of range (1-{num_pages})")
            pages.update(range(start - 1, end))
        else:
            try:
                page_num = int(token)
            except ValueError as exc:
                raise PdfqError(f"invalid page number {token!r}") from exc
            if page_num < 1 or page_num > num_pages:
                raise PdfqError(f"page {page_num} out of range (1-{num_pages})")
            pages.add(page_num - 1)
    return sorted(pages)


def validate_positive(value: int, flag: str) -> None:
    """Reject integers below 1 for positive CLI options."""
    if value < 1:
        raise PdfqError(f"{flag} must be >= 1 (got {value})")


def compile_query(query: str, *, regex: bool) -> re.Pattern[str]:
    """Compile a case-insensitive literal or regex search pattern."""
    if regex:
        if not query:
            raise PdfqError("search query cannot be empty")
        try:
            pattern = re.compile(query, re.IGNORECASE)
        except re.error as exc:
            raise PdfqError(f"invalid regex {query!r}: {exc}") from exc
        if pattern.search("") is not None:
            raise PdfqError(f"regex {query!r} matches empty string")
        return pattern
    normalized = " ".join(query.split())
    if not normalized:
        raise PdfqError("search query cannot be empty")
    return re.compile(re.escape(normalized), re.IGNORECASE)


def search_snippets(text: str, pattern: re.Pattern[str], context: int) -> list[str]:
    """Find pattern hits across line wraps and center snippets."""
    flat = " ".join(text.split())
    snippets: list[str] = []
    for match in pattern.finditer(flat):
        start, end = match.start(), match.end()
        if end - start >= context:
            snippets.append(flat[start:end])
            continue
        pad = (context - (end - start)) // 2
        lo = max(0, start - pad)
        hi = min(len(flat), lo + context)
        if hi - lo < context:
            lo = max(0, hi - context)
        snippets.append(flat[lo:hi])
    return snippets


def clean_meta(value: str | None) -> str | None:
    """Strip optional metadata values and collapse blanks to None."""
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


def emit_json(data: object) -> None:
    """Write compact UTF-8 JSON to stdout."""
    print(json.dumps(data, ensure_ascii=False))


def cmd_info(target: Path, *, as_json: bool) -> None:
    """Show page counts, file sizes, metadata, and TOC entry count."""
    records: list[InfoRecord] = []
    for path in find_pdfs(target):
        with open_pdf(path) as doc:
            meta = doc.get_metadata_dict()
            records.append(
                {
                    "path": str(path),
                    "pages": len(doc),
                    "size_bytes": path.stat().st_size,
                    "title": clean_meta(meta.get("Title")),
                    "author": clean_meta(meta.get("Author")),
                    "toc_entries": len(read_toc(doc)),
                }
            )
    if as_json:
        emit_json(records)
        return
    for rec in records:
        size_kb = rec["size_bytes"] / 1024
        lines = [f"{rec['path']}: {rec['pages']} pages, {size_kb:.0f} KB"]
        if rec["title"] is not None:
            lines.append(f"  title: {rec['title']}")
        if rec["author"] is not None:
            lines.append(f"  author: {rec['author']}")
        if rec["toc_entries"]:
            lines.append(f"  toc: {rec['toc_entries']} entries (run 'pdfq toc' to see)")
        else:
            lines.append("  toc: none")
        print("\n".join(lines))


def cmd_toc(target: Path, depth: int | None, *, as_json: bool) -> None:
    """Extract table of contents / bookmarks."""
    if depth is not None:
        validate_positive(depth, "--depth")
    records: list[TocRecord] = []
    for path in find_pdfs(target):
        with open_pdf(path) as doc:
            entries = [e for e in read_toc(doc) if depth is None or e["level"] <= depth]
        records.append({"path": str(path), "entries": entries})
    if as_json:
        emit_json(records)
        return
    multi = len(records) > 1
    for rec in records:
        if multi:
            print(f"=== {rec['path']} ===")
        if not rec["entries"]:
            print("no table of contents / bookmarks found")
            print("hint: try 'pdfq search' to find content by keyword instead")
            continue
        for entry in rec["entries"]:
            indent = "  " * (entry["level"] - 1)
            if entry["page"] is not None:
                print(f"{indent}{entry['title']} (p.{entry['page']})")
            else:
                print(f"{indent}{entry['title']}")


def cmd_search(
    target: Path,
    query: str,
    context: int,
    max_hits: int,
    pages_spec: str | None,
    *,
    regex: bool,
    as_json: bool,
) -> None:
    """Search PDFs for a literal query or regex across wrapped lines."""
    pattern = compile_query(query, regex=regex)
    validate_positive(context, "--context")
    validate_positive(max_hits, "--max")
    pdfs = [single_pdf(target, "search --pages")] if pages_spec is not None else find_pdfs(target)
    hits: list[SearchHit] = []
    total_hits = 0
    for path in pdfs:
        with open_pdf(path) as doc:
            indices = (
                range(len(doc)) if pages_spec is None else parse_page_range(pages_spec, len(doc))
            )
            for i in indices:
                text = read_page_text(doc, i)
                for snippet in search_snippets(text, pattern, context):
                    total_hits += 1
                    if len(hits) < max_hits:
                        hits.append({"path": str(path), "page": i + 1, "snippet": snippet})
    truncated = max(0, total_hits - len(hits))
    if as_json:
        result: SearchResult = {
            "query": query,
            "total_hits": total_hits,
            "truncated": truncated,
            "hits": hits,
        }
        emit_json(result)
        return
    multi = len(pdfs) > 1
    for hit in hits:
        prefix = f"{hit['path']} " if multi else ""
        print(f"{prefix}p.{hit['page']}: {hit['snippet']}")
    if truncated:
        print(f"... {truncated} more hits (use --max to increase)")
    if total_hits == 0:
        print(f'no results for "{query}"')


def cmd_read(target: Path, pages_spec: str | None, *, as_json: bool) -> None:
    """Read text from specific pages of a single PDF file."""
    path = single_pdf(target, "read")
    with open_pdf(path) as doc:
        total = len(doc)
        if pages_spec is not None:
            indices = parse_page_range(pages_spec, total)
        else:
            indices = list(range(min(3, total)))
        pages: list[PageText] = [
            {"page": i + 1, "text": read_page_text(doc, i).rstrip()} for i in indices
        ]
    if as_json:
        result: ReadResult = {"path": str(path), "total_pages": total, "pages": pages}
        emit_json(result)
        return
    if pages_spec is None and total > len(pages):
        print(f"(showing pages 1-{len(pages)} of {total}; use --pages/-p to specify)")
        print()
    multi = len(pages) > 1
    for idx, page in enumerate(pages):
        if multi:
            print(f"--- p.{page['page']} ---")
        print(page["text"])
        if multi and idx < len(pages) - 1:
            print()


def cmd_render(
    target: Path,
    pages_spec: str,
    out_dir: Path,
    dpi: int,
    *,
    as_json: bool,
) -> None:
    """Render selected pages of a single PDF file to PNG images."""
    validate_positive(dpi, "--dpi")
    path = single_pdf(target, "render")
    rendered: list[RenderedPage] = []
    with open_pdf(path) as doc:
        total = len(doc)
        indices = parse_page_range(pages_spec, total)
        out_dir.mkdir(parents=True, exist_ok=True)
        for i in indices:
            png, width, height = render_page_png(doc, i, dpi)
            out_path = out_dir / f"{path.stem}-p{i + 1}.png"
            out_path.write_bytes(png)
            rendered.append(
                {
                    "page": i + 1,
                    "output": str(out_path),
                    "width": width,
                    "height": height,
                }
            )
    if as_json:
        result: RenderResult = {
            "path": str(path),
            "total_pages": total,
            "dpi": dpi,
            "pages": rendered,
        }
        emit_json(result)
        return
    for page in rendered:
        print(page["output"])


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI argument parser."""
    json_parent = argparse.ArgumentParser(add_help=False)
    json_parent.add_argument("--json", action="store_true", help="emit JSON output")
    parser = argparse.ArgumentParser(
        prog="pdfq",
        description=textwrap.dedent("""\
            Token-efficient PDF reader for LLM workflows.

            Strategy: info -> toc -> search -> read / render. Never dump full documents.

            Typical workflow:
              1. pdfq info ./docs/             discover PDFs and sizes
              2. pdfq toc large-doc.pdf        get structure / find sections
              3. pdfq search ./docs/ "term"    find pages mentioning a topic
              4. pdfq read doc.pdf -p 42-45    read only the relevant pages
              5. pdfq render doc.pdf -p 42     export diagram pages as PNG"""),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="command")
    p_info = sub.add_parser("info", parents=[json_parent], help="page counts, sizes, metadata")
    p_info.add_argument("path", help="PDF file or directory")
    p_toc = sub.add_parser("toc", parents=[json_parent], help="table of contents / bookmarks")
    p_toc.add_argument("path", help="PDF file or directory")
    p_toc.add_argument("-d", "--depth", type=int, default=None, help="max heading depth (>= 1)")
    p_search = sub.add_parser(
        "search",
        parents=[json_parent],
        help="keyword search with page numbers and context",
    )
    p_search.add_argument("path", help="PDF file or directory")
    p_search.add_argument("query", help="search term")
    p_search.add_argument(
        "-c",
        "--context",
        type=int,
        default=120,
        help="max chars per result snippet (default: 120)",
    )
    p_search.add_argument(
        "-m",
        "--max",
        type=int,
        default=30,
        help="max results to show (default: 30)",
    )
    p_search.add_argument("-p", "--pages", help="page range: 5, 5-10, or 1,3,5-7 (1-indexed)")
    p_search.add_argument("-r", "--regex", action="store_true", help="interpret query as a regex")
    p_read = sub.add_parser("read", parents=[json_parent], help="extract text from specific pages")
    p_read.add_argument("path", help="PDF file")
    p_read.add_argument("-p", "--pages", help="page range: 5, 5-10, or 1,3,5-7 (1-indexed)")
    p_render = sub.add_parser(
        "render",
        parents=[json_parent],
        help="render specific pages to PNG images",
    )
    p_render.add_argument("path", help="PDF file")
    p_render.add_argument(
        "-p",
        "--pages",
        required=True,
        help="page range: 5, 5-10, or 1,3,5-7 (1-indexed)",
    )
    p_render.add_argument("-o", "--out", default=".", help="output directory (default: .)")
    p_render.add_argument("--dpi", type=int, default=150, help="render DPI (default: 150)")
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entry point."""
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0
    target = Path(args.path).expanduser()
    try:
        match args.command:
            case "info":
                cmd_info(target, as_json=args.json)
            case "toc":
                cmd_toc(target, args.depth, as_json=args.json)
            case "search":
                cmd_search(
                    target,
                    args.query,
                    args.context,
                    args.max,
                    args.pages,
                    regex=args.regex,
                    as_json=args.json,
                )
            case "read":
                cmd_read(target, args.pages, as_json=args.json)
            case "render":
                cmd_render(
                    target, args.pages, Path(args.out).expanduser(), args.dpi, as_json=args.json
                )
            case other:
                raise PdfqError(f"unknown command: {other}")
    except (PdfqError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
