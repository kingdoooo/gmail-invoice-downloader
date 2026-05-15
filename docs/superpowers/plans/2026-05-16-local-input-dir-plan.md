# `--input-dir` Local Invoice Directory Mode — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add `--input-dir <path>` to download-invoices.py so users can process local PDFs through Steps 6-10 without Gmail.

**Architecture:** A new `_run_local_dir_mode()` function scans + copies PDFs, builds synthetic records, then delegates to the existing postprocess pipeline (identical to `_run_postprocess_only()` Steps 6-10). The `write_report_md()` header and `print_openclaw_summary()` title adapt to local-mode context. The existing `write_expense_data_json()` already accepts `data_source` as a parameter — we pass `"local"` and auto-derive `date_range` from OCR results.

**Tech Stack:** Python 3.10+ stdlib only (shutil, os, pathlib). No new dependencies.

---

## File Structure

| File | Action | Responsibility |
|------|--------|---------------|
| `scripts/download-invoices.py` | Modify | argparse + validation + `_run_local_dir_mode()` + dispatch in `main()` |
| `scripts/postprocess.py` | Modify | `print_openclaw_summary()` title for local mode |
| `scripts/expense_data_writer.py` | Modify | `_normalize_iso_date(None)` → `None` (was `"?"`) |
| `tests/test_local_input_dir.py` | Create | All tests for the new feature |

## Key Design Decisions

1. `_run_local_dir_mode()` is a standalone function (like `_run_postprocess_only()`) — it does NOT call `_run_postprocess_only()` internally. Reason: the scan+copy logic is new, the `say()` banner is different, and we need `source_path` in synthetic records. Duplicating the Step 6-10 body (~60 lines) is acceptable for now — it avoids entangling the two modes. Extracting a shared pipeline function is recorded as tech debt (see Out of Scope). To minimize divergence, `say()` `stdout` kwarg usage mirrors `_run_postprocess_only()` exactly.

2. `write_report_md()` receives a new `mode` kwarg (`"gmail"` default, `"local"`). When `mode="local"`, the header says "本地发票处理报告" and shows `--input-dir` path instead of Gmail date range. The IGNORED learned_exclusions CTA section is suppressed (IGNORED listing itself still shown). A Gmail-mode header regression test (Task 4 Step 3) guards against accidental breakage.

3. `print_openclaw_summary()` receives a new `mode` kwarg (`"gmail"` default, `"local"`). When `mode="local"`, the title line says "本地发票处理简报" instead of date-range-based title, and the empty-results message references the input directory.

4. **`followlinks=False`** in `_scan_pdf_dir` — avoids infinite loops on symlink cycles. Users whose invoices are behind symlinks can copy them to the input directory first.

5. **`date_range=(None, None)`** when no OCR dates are found. `_normalize_iso_date` is patched to return `None` for `None` input (serialized as JSON `null`). Display-facing functions receive `("?", "?")` via a separate `date_range_for_display` variable — keeping JSON clean while UI stays readable.

---

### Task 1: Scan + Copy Utility Functions

**Files:**
- Create: `tests/test_local_input_dir.py`
- Modify: `scripts/download-invoices.py` (add `_scan_pdf_dir()` and `_copy_pdfs_flat()`)

- [ ] **Step 1: Write the failing test for `_scan_pdf_dir`**

```python
# tests/test_local_input_dir.py
"""Tests for --input-dir local invoice directory mode."""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))


@pytest.fixture(scope="session")
def cli_module():
    spec = importlib.util.spec_from_file_location(
        "download_invoices_cli", str(SCRIPTS / "download-invoices.py")
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["download_invoices_cli"] = mod
    spec.loader.exec_module(mod)
    return mod


class TestScanPdfDir:
    def test_recursive_collection(self, cli_module, tmp_path):
        """Recursively finds PDFs in nested subdirectories."""
        (tmp_path / "a.pdf").write_bytes(b"%PDF-1.4 test")
        sub = tmp_path / "sub1" / "sub2"
        sub.mkdir(parents=True)
        (sub / "b.PDF").write_bytes(b"%PDF-1.4 test")  # uppercase ext
        (tmp_path / "readme.txt").write_text("not a pdf")

        result = cli_module._scan_pdf_dir(str(tmp_path))
        basenames = sorted(os.path.basename(p) for p in result)
        assert basenames == ["a.pdf", "b.PDF"]

    def test_empty_dir_returns_empty(self, cli_module, tmp_path):
        result = cli_module._scan_pdf_dir(str(tmp_path))
        assert result == []

    def test_symlinks_not_followed(self, cli_module, tmp_path):
        """Symlinks are NOT followed to avoid infinite loops on cyclic links."""
        real_dir = tmp_path / "real"
        real_dir.mkdir()
        (real_dir / "c.pdf").write_bytes(b"%PDF-1.4 test")
        link = tmp_path / "link"
        link.symlink_to(real_dir)

        result = cli_module._scan_pdf_dir(str(tmp_path))
        # Only the real dir's PDF is found; symlinked dir is skipped
        assert len(result) == 1
        assert os.path.basename(result[0]) == "c.pdf"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m pytest tests/test_local_input_dir.py::TestScanPdfDir -v`
Expected: FAIL — `AttributeError: module has no attribute '_scan_pdf_dir'`

- [ ] **Step 3: Implement `_scan_pdf_dir` in download-invoices.py**

Add after the `_count_leftover_pdfs` function (around line 958):

```python
def _scan_pdf_dir(input_dir: str) -> list[str]:
    """Recursively collect all PDF files under *input_dir*.

    Returns absolute paths. Case-insensitive extension match (.pdf, .PDF, .Pdf).
    Symlinks are NOT followed (prevents infinite loops on cyclic links).
    """
    found = []
    for dirpath, _dirs, filenames in os.walk(input_dir):
        for fn in filenames:
            if fn.lower().endswith(".pdf"):
                found.append(os.path.join(dirpath, fn))
    found.sort()
    return found
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python3 -m pytest tests/test_local_input_dir.py::TestScanPdfDir -v`
Expected: 3 passed

- [ ] **Step 5: Write the failing test for `_copy_pdfs_flat`**

Append to `tests/test_local_input_dir.py`:

```python
class TestCopyPdfsFlat:
    def test_basic_copy(self, cli_module, tmp_path):
        src = tmp_path / "src"
        src.mkdir()
        (src / "invoice.pdf").write_bytes(b"%PDF-1.4 test")
        dst = tmp_path / "dst"
        dst.mkdir()

        mapping = cli_module._copy_pdfs_flat(
            [str(src / "invoice.pdf")], str(src), str(dst)
        )
        assert len(mapping) == 1
        assert os.path.exists(os.path.join(str(dst), "invoice.pdf"))
        assert mapping[0]["dest_basename"] == "invoice.pdf"
        assert mapping[0]["source_abs"].endswith("invoice.pdf")
        assert mapping[0]["source_rel"] == "invoice.pdf"

    def test_conflict_resolution(self, cli_module, tmp_path):
        src = tmp_path / "src"
        sub1 = src / "a"
        sub2 = src / "b"
        sub1.mkdir(parents=True)
        sub2.mkdir(parents=True)
        (sub1 / "inv.pdf").write_bytes(b"%PDF-1.4 from a")
        (sub2 / "inv.pdf").write_bytes(b"%PDF-1.4 from b")
        dst = tmp_path / "dst"
        dst.mkdir()

        paths = sorted([str(sub1 / "inv.pdf"), str(sub2 / "inv.pdf")])
        mapping = cli_module._copy_pdfs_flat(paths, str(src), str(dst))
        dest_names = sorted(m["dest_basename"] for m in mapping)
        assert dest_names == ["inv.pdf", "inv_1.pdf"]
        # both files actually exist
        assert os.path.isfile(os.path.join(str(dst), "inv.pdf"))
        assert os.path.isfile(os.path.join(str(dst), "inv_1.pdf"))

    def test_three_way_conflict(self, cli_module, tmp_path):
        src = tmp_path / "src"
        dst = tmp_path / "dst"
        dst.mkdir()
        for name in ["x", "y", "z"]:
            d = src / name
            d.mkdir(parents=True)
            (d / "same.pdf").write_bytes(f"%PDF-{name}".encode())

        paths = sorted(str(src / n / "same.pdf") for n in ["x", "y", "z"])
        mapping = cli_module._copy_pdfs_flat(paths, str(src), str(dst))
        dest_names = sorted(m["dest_basename"] for m in mapping)
        assert dest_names == ["same.pdf", "same_1.pdf", "same_2.pdf"]
```

- [ ] **Step 6: Run test to verify it fails**

Run: `python3 -m pytest tests/test_local_input_dir.py::TestCopyPdfsFlat -v`
Expected: FAIL — `AttributeError: module has no attribute '_copy_pdfs_flat'`

- [ ] **Step 7: Implement `_copy_pdfs_flat` in download-invoices.py**

Add after `_scan_pdf_dir`:

```python
def _copy_pdfs_flat(
    pdf_paths: list[str],
    input_dir: str,
    dest_dir: str,
) -> list[dict]:
    """Copy *pdf_paths* into *dest_dir*, flattened. Resolve conflicts with _N suffix.

    Returns a list of dicts: {source_abs, source_rel, dest_basename, dest_path}.
    """
    used: dict[str, int] = {}  # lowercase basename -> next suffix
    mapping = []
    for src_abs in pdf_paths:
        base = os.path.basename(src_abs)
        stem, ext = os.path.splitext(base)
        key = base.lower()
        if key in used:
            new_base = f"{stem}_{used[key]}{ext}"
            used[key] += 1
        else:
            new_base = base
            used[key] = 1
        dest_path = os.path.join(dest_dir, new_base)
        shutil.copy2(src_abs, dest_path)
        mapping.append({
            "source_abs": os.path.abspath(src_abs),
            "source_rel": os.path.relpath(src_abs, input_dir),
            "dest_basename": new_base,
            "dest_path": dest_path,
        })
    return mapping
```

- [ ] **Step 8: Run test to verify it passes**

Run: `python3 -m pytest tests/test_local_input_dir.py::TestCopyPdfsFlat -v`
Expected: 3 passed

- [ ] **Step 9: Commit**

```bash
git add scripts/download-invoices.py tests/test_local_input_dir.py
git commit -m "feat: add _scan_pdf_dir + _copy_pdfs_flat for --input-dir mode"
```

---

### Task 2: Argparse `--input-dir` + Mutual Exclusion Validation

**Files:**
- Modify: `scripts/download-invoices.py:1172-1240` (argparse + validation)
- Test: `tests/test_local_input_dir.py`

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_local_input_dir.py`:

```python
class TestArgparseMutualExclusion:
    """--input-dir is mutually exclusive with Gmail-specific flags."""

    def _invoke(self, cli_module, monkeypatch, argv):
        monkeypatch.setattr(sys, "argv", ["download-invoices.py"] + argv)
        try:
            cli_module.main()
        except SystemExit as se:
            return int(se.code) if se.code is not None else 0
        return 0

    def test_input_dir_without_output_fails(self, cli_module, monkeypatch, capsys):
        """--input-dir requires --output."""
        code = self._invoke(cli_module, monkeypatch, ["--input-dir", "/tmp/x"])
        assert code != 0

    def test_input_dir_with_start_fails(self, cli_module, monkeypatch, capsys):
        code = self._invoke(cli_module, monkeypatch, [
            "--input-dir", "/tmp/x", "--output", "/tmp/o",
            "--start", "2026/01/01", "--end", "2026/05/01",
        ])
        assert code == 1
        captured = capsys.readouterr()
        assert "REMEDIATION" in captured.err
        assert "--input-dir" in captured.err

    def test_input_dir_with_supplemental_fails(self, cli_module, monkeypatch, capsys):
        code = self._invoke(cli_module, monkeypatch, [
            "--input-dir", "/tmp/x", "--output", "/tmp/o",
            "--supplemental",
        ])
        assert code == 1

    def test_input_dir_with_postprocess_only_fails(self, cli_module, monkeypatch, capsys):
        code = self._invoke(cli_module, monkeypatch, [
            "--input-dir", "/tmp/x", "--output", "/tmp/o",
            "--postprocess-only",
        ])
        assert code == 1

    def test_input_dir_nonexistent_fails(self, cli_module, monkeypatch, capsys, tmp_path):
        bad = str(tmp_path / "nope")
        code = self._invoke(cli_module, monkeypatch, [
            "--input-dir", bad, "--output", str(tmp_path / "out"),
        ])
        assert code == 1
        captured = capsys.readouterr()
        assert "REMEDIATION" in captured.err
        assert "does not exist" in captured.err

    def test_input_dir_no_pdfs_fails(self, cli_module, monkeypatch, capsys, tmp_path):
        empty = tmp_path / "empty"
        empty.mkdir()
        code = self._invoke(cli_module, monkeypatch, [
            "--input-dir", str(empty), "--output", str(tmp_path / "out"),
        ])
        assert code == 1
        captured = capsys.readouterr()
        assert "No PDF" in captured.err
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m pytest tests/test_local_input_dir.py::TestArgparseMutualExclusion -v`
Expected: FAIL — tests either error or pass with wrong code since `--input-dir` arg doesn't exist yet.

- [ ] **Step 3: Add `--input-dir` to argparse and validation in `main()`**

In `scripts/download-invoices.py`, add the argument after `--max-results` (around line 1186):

```python
    ap.add_argument("--input-dir", default=None,
                    help="Process PDFs from a local directory instead of Gmail. "
                         "Mutually exclusive with --start/--end/--supplemental/--postprocess-only.")
```

Then replace the `--start`/`--end` enforcement block (lines 1233-1240) with:

```python
    # --- --input-dir: local directory mode (skip Gmail entirely) ---
    if args.input_dir:
        _GMAIL_ONLY = ["start", "end", "creds", "token", "query",
                       "supplemental", "max_results", "iteration", "iteration_cap",
                       "postprocess_only"]
        # Check: creds/token at default => not user-supplied; max_results at 1000 => default.
        # Only flag truly user-supplied Gmail args.
        conflicts = []
        if args.start:
            conflicts.append("--start")
        if args.end:
            conflicts.append("--end")
        if args.supplemental:
            conflicts.append("--supplemental")
        if args.postprocess_only:
            conflicts.append("--postprocess-only")
        if args.query:
            conflicts.append("--query")
        if args.iteration is not None:
            conflicts.append("--iteration")
        if conflicts:
            print(
                f"\nREMEDIATION: --input-dir is mutually exclusive with Gmail flags: "
                f"{', '.join(conflicts)}. Use --input-dir alone to process local PDFs.",
                file=sys.stderr,
            )
            sys.exit(EXIT_UNKNOWN)

        # Validate input dir exists and has PDFs
        input_dir = os.path.expanduser(args.input_dir)
        if not os.path.isdir(input_dir):
            print(
                f"\nREMEDIATION: --input-dir path does not exist or is not a "
                f"directory: {input_dir}",
                file=sys.stderr,
            )
            sys.exit(EXIT_UNKNOWN)

        pdf_paths = _scan_pdf_dir(input_dir)
        if not pdf_paths:
            print(
                f"\nREMEDIATION: No PDF files found in {input_dir} (recursive scan).",
                file=sys.stderr,
            )
            sys.exit(EXIT_UNKNOWN)

        # Propagate LLM flags
        if args.no_llm:
            os.environ["LLM_PROVIDER"] = "none"
        elif args.llm_provider:
            os.environ["LLM_PROVIDER"] = args.llm_provider

        sys.exit(_run_local_dir_mode(
            input_dir=input_dir,
            pdf_paths=pdf_paths,
            output_dir=os.path.expanduser(args.output),
            use_llm=(os.environ.get("LLM_PROVIDER", "bedrock") != "none"),
            skip_preflight=args.skip_preflight,
        ))

    # Enforce --start / --end outside --postprocess-only / --input-dir
    if not args.postprocess_only and (not args.start or not args.end):
        print(
            "\nREMEDIATION: --start and --end are required for normal runs. "
            "Pass --postprocess-only to skip Gmail and re-run Step 6-10 against "
            "existing <output>/pdfs/. Or use --input-dir to process local PDFs.",
            file=sys.stderr,
        )
        sys.exit(EXIT_UNKNOWN)
```

Also add a stub `_run_local_dir_mode` so the module loads without error:

```python
def _run_local_dir_mode(*, input_dir, pdf_paths, output_dir, use_llm, skip_preflight):
    raise NotImplementedError("_run_local_dir_mode: Task 3")
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python3 -m pytest tests/test_local_input_dir.py::TestArgparseMutualExclusion -v`
Expected: 6 passed

- [ ] **Step 5: Run existing test suite to confirm no regression**

Run: `python3 -m pytest tests/ -q`
Expected: All existing tests pass (the new stub is never reached by old tests).

- [ ] **Step 6: Commit**

```bash
git add scripts/download-invoices.py tests/test_local_input_dir.py
git commit -m "feat: add --input-dir argparse + mutual exclusion validation"
```

---

### Task 3: `_run_local_dir_mode()` — Full Pipeline

**Files:**
- Modify: `scripts/download-invoices.py` (replace stub with real implementation)
- Test: `tests/test_local_input_dir.py`

- [ ] **Step 1: Write the failing integration test**

Append to `tests/test_local_input_dir.py`:

```python
class TestRunLocalDirMode:
    """Integration: --input-dir drives the full Step 6-10 pipeline."""

    def _make_fake_pdf(self, path: Path, content: bytes = b"%PDF-1.4 fake"):
        path.write_bytes(content)

    def _mock_analyze_batch(self, monkeypatch):
        """Mock analyze_pdf_batch to return plausible OCR for any PDF."""
        import postprocess

        def fake_analyze(records, *, use_llm=True, logger=None, max_workers=None):
            result = {}
            for rec in records:
                p = rec["path"]
                result[p] = {
                    "vendorName": "TestVendor",
                    "transactionDate": "2026-03-15",
                    "transactionAmount": 100.0,
                    "currency": "CNY",
                    "docType": "增值税普通电子发票",
                    "invoiceCode": f"INV{hash(p) % 10000:04d}",
                }
            return result

        monkeypatch.setattr(postprocess, "analyze_pdf_batch", fake_analyze)

    def _invoke(self, cli_module, monkeypatch, argv):
        monkeypatch.setattr(sys, "argv", ["download-invoices.py"] + argv)
        try:
            cli_module.main()
        except SystemExit as se:
            return int(se.code) if se.code is not None else 0
        return 0

    def test_basic_local_run(self, cli_module, monkeypatch, tmp_path):
        """PDFs from a local dir produce report + CSV + missing.json + zip."""
        src = tmp_path / "invoices"
        src.mkdir()
        self._make_fake_pdf(src / "hotel_invoice.pdf")
        self._make_fake_pdf(src / "meal.pdf")
        out = tmp_path / "output"

        self._mock_analyze_batch(monkeypatch)
        monkeypatch.setattr("download_invoices_cli.run_preflight", lambda **kw: 0,
                            raising=False)

        code = self._invoke(cli_module, monkeypatch, [
            "--input-dir", str(src),
            "--output", str(out),
            "--skip-preflight",
        ])
        assert code in (0, 5)  # 0=ok or 5=partial (unmatched is fine)

        # Deliverables exist
        assert (out / "下载报告.md").exists()
        assert (out / "发票汇总.csv").exists()
        assert (out / "missing.json").exists()
        assert (out / "expense_data.json").exists()
        # expense_data.json has data_source="local"
        import json
        ed = json.loads((out / "expense_data.json").read_text())
        assert ed["data_source"] == "local"
        # PDFs were copied
        assert (out / "pdfs" / "hotel_invoice.pdf").exists()
        assert (out / "pdfs" / "meal.pdf").exists()

    def test_report_shows_local_mode_header(self, cli_module, monkeypatch, tmp_path):
        """Report header says '本地发票处理报告' not 'Gmail'."""
        src = tmp_path / "invoices"
        src.mkdir()
        self._make_fake_pdf(src / "test.pdf")
        out = tmp_path / "output"

        self._mock_analyze_batch(monkeypatch)

        code = self._invoke(cli_module, monkeypatch, [
            "--input-dir", str(src),
            "--output", str(out),
            "--skip-preflight",
        ])

        report = (out / "下载报告.md").read_text()
        assert "本地发票处理报告" in report
        assert str(src) in report  # shows input dir path

    def test_nested_pdfs_collected(self, cli_module, monkeypatch, tmp_path):
        """PDFs in subdirectories are found and copied."""
        src = tmp_path / "invoices"
        (src / "2026" / "Q1").mkdir(parents=True)
        self._make_fake_pdf(src / "2026" / "Q1" / "deep.pdf")
        out = tmp_path / "output"

        self._mock_analyze_batch(monkeypatch)

        code = self._invoke(cli_module, monkeypatch, [
            "--input-dir", str(src),
            "--output", str(out),
            "--skip-preflight",
        ])
        assert (out / "pdfs" / "deep.pdf").exists()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m pytest tests/test_local_input_dir.py::TestRunLocalDirMode -v`
Expected: FAIL — `NotImplementedError: _run_local_dir_mode: Task 3`

- [ ] **Step 3: Implement `_run_local_dir_mode`**

Replace the stub in `scripts/download-invoices.py` with the full function. Place it before `_run_postprocess_only()`:

```python
def _run_local_dir_mode(
    *,
    input_dir: str,
    pdf_paths: list[str],
    output_dir: str,
    use_llm: bool,
    skip_preflight: bool,
) -> int:
    """Process PDFs from a local directory through Steps 6-10.

    Skips Gmail (Steps 1-5). Copies PDFs into <output>/pdfs/, builds
    synthetic records, then runs the full postprocess pipeline.

    Returns an exit code (does not sys.exit).
    """
    # --- Preflight ---
    if not skip_preflight:
        sys.path.insert(0, SCRIPT_DIR)
        from doctor import run_preflight
        pre_code = run_preflight(verbose=True)
        if pre_code != 0:
            print("\nERROR: preflight failed. Fix the above or pass --skip-preflight.",
                  file=sys.stderr)
            return EXIT_AUTH
        print()

    pdfs_dir = os.path.join(output_dir, "pdfs")
    os.makedirs(pdfs_dir, exist_ok=True)

    log_path = os.path.join(output_dir, "run.log")
    log = open(log_path, "w")
    import atexit as _atexit
    _atexit.register(lambda f=log: (f.flush(), f.close()) if not f.closed else None)

    def say(msg, *, stdout=True):
        if stdout:
            print(msg)
        print(msg, file=log, flush=True)

    say("=" * 70)
    say("Gmail Invoice Downloader — LOCAL DIR mode")
    say(f"Run started @ {datetime.datetime.now(CST).strftime('%Y-%m-%d %H:%M:%S')} CST",
        stdout=False)
    say("=" * 70)
    say(f"Input directory: {input_dir}")
    say(f"LLM provider: {os.environ.get('LLM_PROVIDER', 'bedrock')}"
        + (" [disabled]" if not use_llm else ""),
        stdout=False)

    # --- Step 0b: copy PDFs flat ---
    say(f"\n--- Step 0: Copy {len(pdf_paths)} PDF(s) to output ---")
    mapping = _copy_pdfs_flat(pdf_paths, input_dir, pdfs_dir)
    say(f"  Copied {len(mapping)} PDF(s) to {pdfs_dir}")

    # --- Step 0c: build synthetic records ---
    records = []
    for m in mapping:
        records.append({
            "path": m["dest_path"],
            "valid": True,
            "info": "ok",
            "method": "LOCAL_DIR",
            "merchant": None,
            "date": None,
            "doc_type": "UNKNOWN",
            "message_id": m["source_rel"],
            "subject": os.path.basename(m["source_abs"]),
            "internal_date": None,
            "sender": None,
            "sender_email": None,
            "source_path": m["source_abs"],
        })

    # --- Step 6: OCR ---
    if use_llm and records:
        say("\n--- Step 6: LLM OCR + classify + plausibility ---", stdout=False)
        t0 = time.time()
        try:
            analyses = analyze_pdf_batch(
                records,
                use_llm=use_llm,
                logger=log,
            )
        except (LLMAuthError, LLMConfigError) as e:
            say(f"❌ LLM config error: {e}")
            print(f"\nREMEDIATION: {e}", file=sys.stderr)
            log.close()
            return EXIT_LLM_CONFIG
        say(f"  OCR done for {len(analyses)} files in {time.time()-t0:.1f}s",
            stdout=False)
        say(f"✓ OCR: {len(analyses)}/{len(records)}")

        # --- Step 7: rename by OCR ---
        say("\n--- Step 7: rename files by OCR ---", stdout=False)
        renamed = 0
        for rec in records:
            analysis = analyses.get(rec.get("path")) or {}
            old_name = os.path.basename(rec.get("path", ""))
            rename_by_ocr(rec, analysis, pdfs_dir)
            new_name = os.path.basename(rec.get("path", ""))
            if new_name != old_name:
                renamed += 1
        say(f"  renamed {renamed}/{len(records)} files", stdout=False)
    else:
        say("\n--- Step 6+7: skipped (LLM disabled or no PDFs) ---", stdout=False)
        for rec in records:
            rec["category"] = "UNPARSED"
            rec["ocr"] = None

    # --- Step 8: matching ---
    say("\n--- Step 8: matching ---", stdout=False)
    matching_result = do_all_matching(records)

    # --- Step 8.5: aggregation ---
    dedup_removed_ids = {id(r) for r in matching_result.get("dedup_removed", [])}
    valid_records = [
        d for d in records
        if d.get("valid") and id(d) not in dedup_removed_ids
    ]
    ignored_records = [d for d in valid_records if d.get("category") == "IGNORED"]
    reimbursable_records = [d for d in valid_records if d.get("category") != "IGNORED"]
    aggregation = build_aggregation(matching_result, reimbursable_records)

    # --- Derive date range from OCR results ---
    ocr_dates = []
    for rec in records:
        ocr = rec.get("ocr") or {}
        d = ocr.get("transactionDate")
        if d:
            ocr_dates.append(d[:10])
    if ocr_dates:
        date_range_display = (min(ocr_dates), max(ocr_dates))
    else:
        date_range_display = (None, None)

    # --- Step 9.-1: expense_data.json ---
    expense_data_path = os.path.join(output_dir, "expense_data.json")
    write_expense_data_json(
        expense_data_path,
        matching_result=matching_result,
        valid_records=reimbursable_records,
        aggregation=aggregation,
        data_source="local",
        date_range=date_range_display,
        generator_tag=_generator_tag(),
        batch_dir=output_dir,
    )
    say(f"✅ expense_data.json: {expense_data_path}", stdout=False)

    # --- Step 9c: missing.json ---
    missing_path = os.path.join(output_dir, "missing.json")
    prev_hash = _previous_convergence_hash(output_dir)
    missing_payload = write_missing_json(
        missing_path,
        batch_dir=output_dir,
        iteration=1,
        iteration_cap=1,
        matching_result=matching_result,
        unparsed_records=matching_result.get("unparsed", []),
        previous_convergence_hash=prev_hash,
        run_start_date=None,
        run_end_date=None,
    )

    # For report/summary display, None dates become "?"
    date_range_for_display = (
        date_range_display[0] or "?",
        date_range_display[1] or "?",
    )

    # --- Step 9a: 下载报告.md ---
    report_path = os.path.join(output_dir, "下载报告.md")
    write_report_md(
        report_path,
        downloaded_all=records,
        failed=[],
        skipped=[],
        matching_result=matching_result,
        date_range=date_range_for_display,
        iteration=1,
        supplemental=False,
        aggregation=aggregation,
        out_of_range_items=missing_payload.get("out_of_range_items", []),
        ignored_records=ignored_records,
        mode="local",
        input_dir_path=input_dir,
    )
    say(f"\n✅ Report:   {report_path}")

    # --- Step 9b: 发票汇总.csv ---
    csv_path = os.path.join(output_dir, "发票汇总.csv")
    n_csv = write_summary_csv(csv_path, aggregation)
    say(f"✅ CSV:      {csv_path}  ({n_csv} rows)", stdout=False)
    say(f"✅ missing.json: {missing_path}  "
        f"(status={missing_payload['status']}, "
        f"next={missing_payload['recommended_next_action']}, "
        f"items={len(missing_payload['items'])})",
        stdout=False)
    say("✓ Write: expense_data.json, 发票汇总.csv, 下载报告.md")

    # --- Step 10: zip ---
    this_run_paths = _collect_this_run_pdf_paths(records)
    leftover_count = _count_leftover_pdfs(pdfs_dir, this_run_paths)
    if leftover_count > 0:
        say(
            f"ℹ️  pdfs/ 目录里有 {leftover_count} 份 PDF 未出现在本次 run "
            f"的记录里，未打包进本次 zip。"
        )
    zip_path = None
    try:
        zip_path = zip_output(output_dir, include_pdf_paths=this_run_paths)
        say(f"✅ Zip:      {zip_path}")
    except RuntimeError as e:
        say(f"⚠️  zip skipped: {e}")

    # --- Step 11: OpenClaw chat summary ---
    say("")
    print_openclaw_summary(
        aggregation,
        output_dir=output_dir,
        zip_path=zip_path,
        csv_path=csv_path,
        md_path=report_path,
        log_path=log_path,
        missing_status=missing_payload["recommended_next_action"],
        date_range=date_range_for_display,
        writer=say,
        ignored_records=ignored_records,
        mode="local",
        input_dir_path=input_dir,
    )

    # --- Exit semantics ---
    hotel = matching_result.get("hotel", {})
    rh = matching_result.get("ridehailing", {})
    unparsed = matching_result.get("unparsed", [])
    if (unparsed or hotel.get("unmatched_invoices") or hotel.get("unmatched_folios")
            or rh.get("unmatched_invoices") or rh.get("unmatched_receipts")):
        print(
            "\nREMEDIATION: partial result — inspect missing.json for items "
            "needing follow-up.",
            file=sys.stderr,
        )
        log.close()
        return EXIT_PARTIAL

    log.close()
    return EXIT_OK
```

- [ ] **Step 4: Patch `_normalize_iso_date` in `expense_data_writer.py` to handle `None`**

The existing `_normalize_iso_date(None)` returns `"?"`. For local mode with no OCR dates,
we pass `(None, None)` as date_range. The JSON should have `[null, null]`, not `["?", "?"]`.

In `scripts/expense_data_writer.py`, change `_normalize_iso_date` (line 58):

```python
def _normalize_iso_date(s: Optional[str]) -> Optional[str]:
    """Normalize YYYY/MM/DD → YYYY-MM-DD. None → None (JSON null)."""
    if s is None:
        return None
    return s.replace("/", "-")
```

- [ ] **Step 5: Run test to verify it passes**

Run: `python3 -m pytest tests/test_local_input_dir.py::TestRunLocalDirMode -v`
Expected: FAIL — `write_report_md` and `print_openclaw_summary` don't accept `mode`/`input_dir_path` yet. That's Task 4.

- [ ] **Step 6: Commit (partial — pipeline wired up, mode args pending)**

```bash
git add scripts/download-invoices.py scripts/expense_data_writer.py tests/test_local_input_dir.py
git commit -m "feat: implement _run_local_dir_mode (scan, copy, pipeline Steps 6-10)"
```

---

### Task 4: Adapt `write_report_md` + `print_openclaw_summary` for Local Mode

**Files:**
- Modify: `scripts/download-invoices.py:500-530` (`write_report_md` header)
- Modify: `scripts/postprocess.py:1188-1310` (`print_openclaw_summary` title)
- Test: `tests/test_local_input_dir.py`

- [ ] **Step 1: Modify `write_report_md` to accept `mode` and `input_dir_path`**

In `scripts/download-invoices.py`, update the function signature (line 500):

```python
def write_report_md(
    path, *,
    downloaded_all, failed, skipped,
    matching_result,
    date_range,
    iteration: int,
    supplemental: bool,
    aggregation=None,
    out_of_range_items=None,
    ignored_records=None,
    mode: str = "gmail",
    input_dir_path: str | None = None,
):
```

Replace the header block (lines 523-529):

```python
    lines = []
    if mode == "local":
        lines.append("# 本地发票处理报告\n")
        lines.append(f"**数据来源**：本地目录 `{input_dir_path}`  ")
        lines.append(f"**PDF 数量**：{len(downloaded_all)} 份  ")
        if date_range[0] not in ("?", None) and date_range[1] not in ("?", None):
            lines.append(f"**发票日期范围**：{date_range[0]} → {date_range[1]}（OCR 推导）  ")
    else:
        lines.append("# Gmail 发票下载报告\n")
        lines.append(f"**日期范围**：{date_range[0]} → {date_range[1]}  ")
    lines.append(f"**生成时间**：{now.strftime('%Y-%m-%d %H:%M:%S')} CST  ")
    lines.append(f"**轮次**：iteration={iteration}  "
                 f"{'(supplemental 补搜)' if supplemental else '(initial)'}  ")
    lines.append(f"**有效 PDF**：{len(valid)} 份  ")
```

Also suppress the IGNORED + learned_exclusions CTA block for local mode. Find the IGNORED section (around line 733) and wrap it:

```python
    if ignored_records and mode != "local":
        # ... existing IGNORED block unchanged ...
```

Wait — actually IGNORED records CAN appear in local mode (LLM classifies some PDFs as non-reimbursable). The CTA about `learned_exclusions.json` + `-from:domain` doesn't make sense for local mode, but listing IGNORED PDFs does. So wrap only the CTA block (the `if domain_counts:` section around line 777):

```python
        if domain_counts and mode != "local":
```

- [ ] **Step 2: Modify `print_openclaw_summary` to accept `mode` and `input_dir_path`**

In `scripts/postprocess.py`, update the function signature (line 1188):

```python
def print_openclaw_summary(
    aggregation: Dict[str, Any],
    *,
    output_dir: str,
    zip_path: Optional[str],
    csv_path: str,
    md_path: str,
    log_path: str,
    missing_status: str,
    date_range: Tuple[str, str],
    writer: Callable[[str], None] = print,
    ignored_records=None,
    mode: str = "gmail",
    input_dir_path: Optional[str] = None,
) -> None:
```

Update the empty-results branch (around line 1234):

```python
    if voucher_count == 0 and not unmatched_any and not has_rows:
        if mode == "local":
            writer(
                f"ℹ️ 本次未识别到有效凭证 — 输入目录：{input_dir_path}"
            )
            writer(
                "   可能原因：目录中的 PDF 非发票 / OCR 提取失败"
            )
        else:
            writer(
                f"ℹ️ 本次未下载到凭证 — 日期范围：{date_range[0]} → {date_range[1]}"
            )
            writer(
                "   可能原因：关键词未覆盖 / 日期区间无邮件 / "
                "learned_exclusions.json 过滤过严"
            )
        writer(f"   检查：{os.path.abspath(log_path)}")
        writer(CHAT_MESSAGE_END_SENTINEL)
        return
```

Update the title line (around line 1250):

```python
    if mode == "local":
        writer(f"### 本地发票处理简报")
    else:
        writer(f"### 发票下载简报 — {date_range[0]} → {date_range[1]}")
```

Update the supplemental suggestion (around line 1296-1302): wrap in `if mode != "local":` since supplemental doesn't apply:

```python
    if mode != "local" and missing_status == "run_supplemental":
        writer(f"👉 建议补搜：`python3 download-invoices.py --supplemental "
               f"--start {date_range[0]} --end {date_range[1]} "
               f"--output {os.path.abspath(output_dir)} --query \"<关键词>\"`")
```

- [ ] **Step 3: Add Gmail-mode report header regression test**

Append to `tests/test_local_input_dir.py`:

```python
class TestGmailModeReportRegression:
    """Ensure adding mode kwarg to write_report_md doesn't break Gmail output."""

    def test_gmail_mode_header_unchanged(self, cli_module, tmp_path):
        """Default mode='gmail' produces identical header to pre-change behavior."""
        import postprocess
        report_path = str(tmp_path / "report.md")
        # Minimal matching_result with all required keys
        matching_result = {
            "hotel": {"matched": [], "unmatched_invoices": [], "unmatched_folios": []},
            "ridehailing": {"matched": [], "unmatched_invoices": [], "unmatched_receipts": []},
            "meal": [], "train": [], "taxi": [], "mobile": [], "tolls": [],
            "unknown": [], "unparsed": [], "dedup_removed": [],
        }
        cli_module.write_report_md(
            report_path,
            downloaded_all=[], failed=[], skipped=[],
            matching_result=matching_result,
            date_range=("2026/01/01", "2026/04/01"),
            iteration=1, supplemental=False,
        )
        content = open(report_path).read()
        assert content.startswith("# Gmail 发票下载报告\n")
        assert "**日期范围**：2026/01/01 → 2026/04/01" in content
        assert "本地" not in content
```

- [ ] **Step 4: Run integration tests**

Run: `python3 -m pytest tests/test_local_input_dir.py::TestRunLocalDirMode tests/test_local_input_dir.py::TestGmailModeReportRegression -v`
Expected: 4 passed

- [ ] **Step 6: Run full test suite**

Run: `python3 -m pytest tests/ -q`
Expected: All tests pass. Existing callers of `write_report_md` and `print_openclaw_summary` use defaults (`mode="gmail"`) so they are unaffected.

- [ ] **Step 7: Commit**

```bash
git add scripts/download-invoices.py scripts/postprocess.py tests/test_local_input_dir.py
git commit -m "feat: adapt report + summary output for local-dir mode"
```

---

### Task 5: Full Regression + Cleanup

**Files:**
- No new code — verification only

- [ ] **Step 1: Run the full test suite**

Run: `python3 -m pytest tests/ -v`
Expected: All tests pass, including the new `test_local_input_dir.py`.

- [ ] **Step 2: Verify existing `--postprocess-only` still works**

Run: `python3 -m pytest tests/test_agent_contract.py -v`
Expected: All agent contract tests pass.

- [ ] **Step 3: Verify the `--input-dir --no-llm` path (no LLM fallback)**

Append a quick test to `tests/test_local_input_dir.py`:

```python
class TestLocalDirNoLlm:
    def _make_fake_pdf(self, path):
        path.write_bytes(b"%PDF-1.4 fake")

    def _invoke(self, cli_module, monkeypatch, argv):
        monkeypatch.setattr(sys, "argv", ["download-invoices.py"] + argv)
        try:
            cli_module.main()
        except SystemExit as se:
            return int(se.code) if se.code is not None else 0
        return 0

    def test_no_llm_produces_unparsed(self, cli_module, monkeypatch, tmp_path):
        src = tmp_path / "invoices"
        src.mkdir()
        self._make_fake_pdf(src / "test.pdf")
        out = tmp_path / "output"

        code = self._invoke(cli_module, monkeypatch, [
            "--input-dir", str(src),
            "--output", str(out),
            "--no-llm",
            "--skip-preflight",
        ])
        assert code == 5  # EXIT_PARTIAL — all UNPARSED
        report = (out / "下载报告.md").read_text()
        assert "本地发票处理报告" in report
```

- [ ] **Step 4: Run**

Run: `python3 -m pytest tests/test_local_input_dir.py::TestLocalDirNoLlm -v`
Expected: 1 passed

- [ ] **Step 5: Final commit**

```bash
git add tests/test_local_input_dir.py
git commit -m "test: add --no-llm coverage for local-dir mode"
```

---

## Out of Scope (Deferred)

- **Extract shared Step 6-10 pipeline function**: `_run_postprocess_only()`, `_run_local_dir_mode()`, and `main()` all duplicate the OCR→match→deliverables sequence. A shared `_run_postprocess_pipeline(records, ...)` would reduce divergence risk. Logged as tech debt — do in a dedicated refactor PR, not mixed into this feature.
- **SKILL.md documentation update**: Should be done after the feature is verified working.
- **`--supplemental` for local mode**: Could be added later if users want to re-run with additional PDFs.
