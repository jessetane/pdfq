# pdfq
Minimal PDF CLI. Inspect, search, read, and render only the pages you need.

## Why
`grep` and `ripgrep` can't read compressed PDF streams, dumping whole documents floods context, and agent harnesses often refuse to open large files (e.g. my car's 217 MB service manual).

## How

* Single-module Python 3.12+ CLI (`pdfq.py`) built on [`pypdfium2`](https://github.com/pypdfium2-team/pypdfium2) (BSD-3-Clause / Apache-2.0)—no system packages, indexing, ML weights, or Pillow (PNGs use stdlib `struct`/`zlib`).
* Walks directories deterministically, matches across line wraps, and bounds output by default (`read`: pages 1–3; `search`: 120-char snippets, 30 hits).
* Fails fast with clear errors on bad inputs, ranges, regexes, and unreadable files.
* Read and search extract embedded text only, so use render for scans, charts, diagrams, and complex tables.

## Install

```sh
uv tool install git+https://github.com/jessetane/pdfq
```

Also works with `pipx install git+https://github.com/jessetane/pdfq`, or run directly from a checkout via `uv run pdfq`.

Optionally add to your agent's system prompt or rules:

> Use `pdfq` for embedded PDF text. Start with `read` on a single file (pages 1–3 by default), or `info` for directories and large/unfamiliar files, narrowing with `toc`/`search` before `read -p` (or `render -p` to inspect scans, diagrams, charts, and complex tables visually).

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
