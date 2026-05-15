# Design: `--input-dir` Local Invoice Directory Mode

## Problem

The tool currently requires Gmail as the sole invoice source. Users who already have invoices on disk (downloaded manually, received via other channels, or exported from other systems) must shoehorn them into the `--postprocess-only` workflow, which requires a specific `<output>/pdfs/` directory structure and offers no first-class UX.

## Solution

Add `--input-dir <path>` to `download-invoices.py`. When set, skip Gmail Steps 1-5 entirely, recursively collect all PDFs from the directory, copy them into the output bundle, and run the full post-processing pipeline (Steps 6-10).

## CLI Interface

```bash
python3 scripts/download-invoices.py --input-dir ~/my-invoices --output ~/invoices/2026-Q1
```

### Parameter rules

| Parameter | Local mode | Gmail mode |
|-----------|-----------|------------|
| `--input-dir` | required | absent |
| `--output` | required | required |
| `--start` / `--end` | forbidden | required |
| `--creds` / `--token` | forbidden | optional |
| `--query` | forbidden | optional |
| `--supplemental` | forbidden | optional |
| `--max-results` | forbidden | optional |
| `--iteration` / `--iteration-cap` | forbidden | optional |
| `--postprocess-only` | forbidden | optional |
| `--no-llm` | allowed | allowed |
| `--llm-provider` | allowed | allowed |
| `--skip-preflight` | allowed | allowed |

`--input-dir` is mutually exclusive with all Gmail-specific and `--postprocess-only` flags. argparse enforces this; violation prints a clear error and exits 1.

## Processing Flow

### Step 0a: Scan

Recursively walk `--input-dir` and collect all files matching `*.pdf` (case-insensitive: `.PDF`, `.Pdf` included). Symlinks are followed. Empty directories are silently skipped.

If zero PDFs are found, exit 1 with `REMEDIATION: No PDF files found in <path> (recursive scan)`.

If `--input-dir` does not exist or is not a directory, exit 1 with `REMEDIATION: --input-dir path does not exist or is not a directory: <path>`.

### Step 0b: Copy to output

Create `<output>/pdfs/` and copy all collected PDFs into it, flattened (no subdirectory structure preserved).

**Filename conflict resolution:** When multiple source files have the same basename, append `_1`, `_2`, etc. before the extension. Example: two files named `invoice.pdf` become `invoice.pdf` and `invoice_1.pdf`. The algorithm:

1. For each source PDF, compute target basename.
2. If basename already used by a previous file in this batch, increment a counter suffix until unique.
3. Copy file to `<output>/pdfs/<unique-basename>`.

### Step 0c: Build synthetic records

For each copied PDF, construct a record dict:

```python
{
    "path": "<output>/pdfs/<copied-filename>",
    "valid": True,
    "info": "ok",
    "method": "LOCAL_DIR",
    "merchant": None,
    "date": None,
    "doc_type": "UNKNOWN",
    "message_id": "<original-relative-path-from-input-dir>",
    "subject": "<original-filename>",
    "internal_date": None,
    "sender": None,
    "sender_email": None,
    "source_path": "<absolute-original-path>",
}
```

The `source_path` field is new and informational -- it records where the file came from for traceability. Existing fields use the same conventions as `_run_postprocess_only()`.

### Steps 6-10: Full reuse

The synthetic records feed into the existing post-processing pipeline with no changes:

- **Step 6** `analyze_pdf_batch`: OCR + plausibility validation. `internal_date=None` causes the date plausibility check to be skipped (existing behavior).
- **Step 7** `rename_by_ocr`: Renames copied PDFs to `{date}_{vendor}_{category}.pdf`.
- **Step 8** `_dedup_by_ocr_business_key` + `do_all_matching`: Dedup and hotel/ride-hailing matching.
- **Step 8.5** `build_aggregation`: Compute category subtotals.
- **Step 9** Deliverables: `expense_data.json`, `下载报告.md`, `发票汇总.csv`, `missing.json`.
- **Step 10** Zip bundle.

## expense_data.json Changes

```json
{
  "data_source": "local",
  "date_range": ["2026-01-15", "2026-04-22"]
}
```

- `data_source`: `"local"` instead of `"gmail"`.
- `date_range`: Auto-derived from min/max of OCR `transactionDate` across all successfully parsed records. If no records have a valid date, both values are `null`.

## Degraded Behaviors (No Gmail Metadata)

| Feature | Impact | Handling |
|---------|--------|----------|
| Date plausibility check (+-90 days from email) | Skipped | `validate_ocr_plausibility` already handles `internal_date=None` |
| IGNORED email sender domain in filename | Not applicable | Local mode produces no IGNORED records |
| Supplemental Gmail search loop | Not available | `missing.json` still identifies gaps; user manually adds PDFs and re-runs |
| `merge_supplemental_downloads` dedup | Not applicable | `--supplemental` is forbidden in local mode |
| Email subject/sender in download report | Not shown | Report shows `source_path` instead for local-mode records |

## Exit Codes

Existing exit code scheme is fully reused:

| Code | Meaning | Local-mode trigger |
|------|---------|-------------------|
| 0 | Success | All PDFs processed, no UNPARSED |
| 1 | Unknown error + REMEDIATION | Also: `--input-dir` not found, no PDFs found, mutually-exclusive flags |
| 2 | Gmail auth error | Cannot occur in local mode |
| 3 | LLM config error | Same as Gmail mode |
| 4 | Gmail quota error | Cannot occur in local mode |
| 5 | Partial success | UNPARSED or failed OCR present |

## Report Adjustments

`下载报告.md` in local mode:

- Header says "本地目录模式" instead of showing Gmail date range.
- "数据来源" section shows `--input-dir` path and PDF count.
- No "failed downloads" or "IGNORED emails" sections (they only apply to Gmail mode).
- All other sections (OCR results, matching, aggregation, missing items) remain identical.

## Implementation Scope

### Files to modify

1. **`scripts/download-invoices.py`**: argparse (`--input-dir`), mutual exclusion validation, new `_run_local_dir_mode()` function (scan + copy + build records), dispatch in `main()`.
2. **`scripts/postprocess.py`**: `write_report_md()` -- add local-mode header variant.
3. **`scripts/expense_data_writer.py`**: Accept `data_source` parameter (currently hardcoded to `"gmail"`), accept `None` date range and auto-derive from records.
4. **`SKILL.md`**: Document `--input-dir` flag and usage example.

### Files unchanged

- `scripts/core/*` -- no modifications needed.
- `scripts/invoice_helpers.py` -- not used in local mode path.
- `scripts/doctor.py` -- preflight checks still apply (pdftotext, LLM config).

## Test Plan

1. **Unit: scan + copy logic** -- temp dir with nested PDFs, verify recursive collection, conflict resolution, flattened output.
2. **Unit: mutual exclusion** -- `--input-dir` + `--start` raises argparse error; `--input-dir` + `--postprocess-only` raises error.
3. **Unit: empty dir / missing dir** -- exit 1 with correct REMEDIATION message.
4. **Integration: full pipeline** -- mock LLM, 3-5 test PDFs (mix of invoice types), verify all deliverables produced with correct `data_source: "local"` and auto-derived `date_range`.
5. **Integration: expense_data.json schema** -- validate against v1.0 schema, verify `data_source` and `date_range` fields.
6. **Existing test regression** -- full `pytest` suite passes unchanged.
