# pdfq

Token-efficient PDF CLI for LLM and shell workflows.

Strategy: **`info` → `toc` → `search` → `read`**. Never dump full documents into context.

## Install

Requires Python 3.12+ and a single runtime dependency (`pypdfium2`).

```sh
uv tool install .
```

Or install from a checkout / path with `pipx install .`, or run directly inside this repo with `uv run pdfq`.

## Workflow

```sh
pdfq info ./docs/              # page counts, file sizes, metadata, TOC count
pdfq toc large-doc.pdf -d 2    # outline / bookmarks up to depth 2
pdfq search ./docs/ "term"     # case-insensitive search across line wraps
pdfq read large-doc.pdf -p 42-45
```

Add `--json` to any subcommand for structured UTF-8 output (`stdout` stays pure JSON on success; errors go to `stderr` with exit code `1`).

### Commands

- `pdfq info <path> [--json]` — page count, size, title/author, and bookmark count for a file or directory (recursive, sorted).
- `pdfq toc <path> [-d DEPTH] [--json]` — outline/bookmarks with 1-indexed levels and page numbers.
- `pdfq search <path> <query> [-c CONTEXT] [-m MAX] [--json]` — whitespace-normalized keyword search with match-centered snippets; exits `0` when no hits match.
- `pdfq read <file> [-p RANGE] [--json]` — extract text for 1-indexed page specs (`5`, `5-10`, `1,3,5-7`); defaults to pages 1–3. Rejects directories, reversed ranges, and out-of-range pages.

## When to Use Visual / OCR Reading Instead

`pdfq` extracts embedded text only. Prefer native image/visual PDF reading or OCR for:

- Scanned PDFs with no text layer
- Charts, diagrams, schematics, and figure callouts
- Complex multi-column tables where visual alignment carries meaning

## Development

```sh
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run pyright
```

## License

MIT. Uses [`pypdfium2`](https://github.com/pypdfium2-team/pypdfium2) (BSD-3-Clause / Apache-2.0).
