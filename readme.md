# pdfq
Token-efficient PDF CLI for LLM and shell workflows.

## Why
`grep` can't read compressed PDF streams, dumping whole documents burns context, and native harness PDF readers refuse oversized files (e.g. a 200+ MB service manual). Without a small local tool, agents keep writing throwaway PDF scripts every session. `pdfq` gives them one cheap loop—`info` → `toc` → `search` → `read` / `render`—so you only pull the pages that matter, as text for prose or PNGs for diagrams and maps.

## How

* Single-module Python 3.12+ CLI (`pdfq.py`) built on [`pypdfium2`](https://github.com/pypdfium2-team/pypdfium2) (BSD-3-Clause / Apache-2.0)—no system packages, indexing, ML weights, etc.
* Walks directories deterministically, extracts outlines with 1-indexed levels and page numbers, searches across wrapped lines with match-centered snippets (literal or `-r` regex, optionally scoped via `-p`), reads exact page ranges, and exports selected pages as PNGs via stdlib `struct`/`zlib` (no Pillow).
* Fails loudly on bad ranges, reversed ranges, out-of-range pages, `--depth < 1`, `--dpi < 1`, blank queries, invalid or empty-matching regexes, directories passed to `read`/`render`/`search -p`, and unreadable files.
* Text commands extract embedded text only. Use `render` (or native visual page reading / OCR) for scans, charts, diagrams, redlines, complex tables, and files too large for your harness to open directly.

## Install

```sh
uv tool install git+https://github.com/jessetane/pdfq
```

Also works with `pipx install git+https://github.com/jessetane/pdfq`, or run directly from a checkout via `uv run pdfq`.

Optionally add to your agent's system prompt or rules:

> Use `pdfq` (`info` → `toc` → `search` → `read -p`) to triage, locate pages, and read born-digital PDF prose—never dump whole large PDFs into context. Switch to native visual page reading (or `pdfq render -p` for PDFs too large to open directly) for scans, charts, diagrams, redlines, and complex tables.

## Usage

```sh
pdfq info ./docs/                           # page counts, file sizes, metadata, TOC count
pdfq toc large-doc.pdf -d 2                 # outline / bookmarks up to depth 2
pdfq search ./docs/ "term"                  # case-insensitive search across line wraps
pdfq search manual.pdf 'a|b' -r -p 71-114   # regex search scoped to one section
pdfq read large-doc.pdf -p 42-45
pdfq render large-doc.pdf -p 42 -o ./pages
```

Add `--json` to any subcommand for compact UTF-8 JSON on `stdout` (errors go to `stderr` with exit code `1`).

### Commands

* `info <path> [--json]` - page count, size, title/author, and bookmark count for a file or directory (recursive, sorted).
* `toc <path> [-d DEPTH] [--json]` - outline/bookmarks with 1-indexed levels and page numbers (`null` when unlinked).
* `search <path> <query> [-r] [-p RANGE] [-c CONTEXT] [-m MAX] [--json]` - whitespace-normalized case-insensitive search (literal by default, regex with `-r`) with match-centered snippets; exits `0` on zero hits (`-p` requires a single file).
* `read <file> [-p RANGE] [--json]` - extract text for 1-indexed page specs (`5`, `5-10`, `1,3,5-7`); defaults to pages 1–3.
* `render <file> -p RANGE [-o DIR] [--dpi DPI] [--json]` - render selected pages to `<stem>-p<N>.png` (default: `.`, 150 DPI).

## Test

```sh
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run pyright
```

## License
MIT
