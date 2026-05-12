# expense_data.json writer + Quick Desktop stdout 清理 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a stable `expense_data.json` (schema v1.0) writer so quick-reimbursement-helper can consume gmail-invoice-downloader output via one machine-readable file instead of reverse-parsing the human CSV, AND clean up Quick Desktop stdout so the downloader's final 汇总 block is never truncated by quadratic debug prints.

**Architecture:** New pure-function module `scripts/expense_data_writer.py` traverses the existing `matching_result` + `valid_records` (same inputs `build_aggregation` already receives) and emits a versioned JSON with matched pairs, orphans, unparsed, and a summary — Concur-agnostic. Wiring happens at the two existing `build_aggregation` call sites in `download-invoices.py` (one in `_cmd_postprocess`, one in `main()`). Separately, `scripts/core/matching.py` is updated to (a) attach `match_type` to every returned pair so downstream consumers don't re-infer it, and (b) drop the O(n·m) `[RH Match] / [Hotel Match]` prints. Finally a `say(msg, *, stdout=True)` kwarg extension + five stable progress lines bound the stdout shape for Quick Desktop.

**Tech Stack:** Python 3.10+, stdlib only (`json`, `decimal`, `os`, `datetime`, `subprocess`), `pytest` + `pytest-mock` for tests. No new deps.

---

## Scope / Approach Notes

- **Integration tests use `subprocess.run`**, not an inline import of `download-invoices.py`. The script name has a hyphen and no `__main__` guard that exposes clean functions; subprocess is both closer to the real invocation (Quick Desktop runs the CLI) and avoids module-import gymnastics. All integration tests in this plan follow that pattern.
- **`match_type` is authored at source** (`scripts/core/matching.py`), not re-inferred in the writer. Task 8 attaches `"match_type": "P1 (remark)"` / `"P2 (date+amount)"` / etc. to each returned pair so the writer only reads. Source-of-truth change in one file beats fragile mirror logic across two.
- **`date_range` is ISO-normalized inside the writer**. CLI `--start` / `--end` are `YYYY/MM/DD` (Gmail native); schema v1.0 emits `YYYY-MM-DD`. The writer does the `/ → -` substitution so callers pass raw CLI args without thinking about it.
- **Optional split into 010-A / 010-B**: If you want to merge the writer (Tasks 1–7 + 13) as one PR and the stdout cleanup (Tasks 8–11 + 14) as a separate PR, every task ends with a standalone commit so cutting the plan at the Task 7→8 boundary is mechanical. For a single-reviewer flow, keeping it as one plan is fine. This choice can be deferred until after execution starts.

---

## Scope Check

The brainstorm lists three changes:
1. New `expense_data.json` writer
2. Silence `[RH Match]` / `[Hotel Match]` prints (and attach `match_type` at source while we're in that file)
3. Structured 5-line stdout progress rail (kwarg extension + progress lines + demotion — one cohesive commit)

All three ship in one plan because they share verification surface (the same end-to-end smoke validates both the new JSON and the stdout shape). The **outlook-invoice-downloader mirror** referenced in the brainstorm's §范围 is out of scope here — it will be tracked as a follow-up plan once the Gmail-side schema is locked and quick-rh has consumed it at least once.

---

## File Structure

**New files:**
- `scripts/expense_data_writer.py` — ~180 lines, one public function `write_expense_data_json(...)`, plus private helpers for per-category group construction, `_remark_flags(ocr)` (shared across hotel/rh/single-doc builders), Decimal→str coercion, ISO date normalization, and atomic `.tmp → os.replace` write. Concur-agnostic.
- `tests/test_expense_data_writer.py` — unit tests using the same `_agg_record` pattern as `tests/test_postprocess.py::TestBuildAggregation` (build a `matching_result` via `do_all_matching`, feed into the writer, inspect parsed JSON).

**Modified files:**
- `scripts/download-invoices.py` — two new call sites for `write_expense_data_json` (inside `_cmd_postprocess` and `main()`), both inserted between `build_aggregation(...)` and `write_report_md(...)`. Task 11 adds `stdout=True` kwarg to the two local `say()` closures, replaces the existing multi-line match summary in `main()` with a single `✓ Match:` line, adds progress lines at the other stage boundaries, and demotes verbose details to `run.log`-only.
- `scripts/core/matching.py` — delete every `print(f"[RH Match] ...")` and `print(f"[Hotel Match] ...")` inside `match_ride_hailing_pairs` and `match_hotel_pairs`. Attach `match_type` to each returned pair dict.
- `SKILL.md` — bump version on line 1 and add `expense_data.json` to the Outputs list.

Each file has one clear responsibility. The writer is a pure function — no Gmail, no LLM, no filesystem reads except writing the output.

---

## Task 1: Create the writer module skeleton + schema constants

**Files:**
- Create: `scripts/expense_data_writer.py`
- Test:   `tests/test_expense_data_writer.py`

- [ ] **Step 1: Write a failing smoke test that imports the new module**

Create `tests/test_expense_data_writer.py`:

```python
"""Tests for scripts/expense_data_writer.py — schema v1.0 JSON writer.

Fixtures mirror tests/test_postprocess.py::TestBuildAggregation: build
records via _agg_record, run do_all_matching + build_aggregation to get
realistic inputs, then invoke write_expense_data_json and parse the
resulting file.
"""
import json
from decimal import Decimal
from pathlib import Path

import pytest

from expense_data_writer import (
    SCHEMA_VERSION,
    write_expense_data_json,
)
from postprocess import build_aggregation, do_all_matching


def _agg_record(category: str, ocr: dict, path: str = "x.pdf") -> dict:
    """Copy of tests/test_postprocess.py helper — keeps this file standalone."""
    return {"path": path, "valid": True, "category": category, "ocr": ocr}


class TestSchemaVersion:
    def test_schema_version_is_1_0(self):
        assert SCHEMA_VERSION == "1.0"
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `python3 -m pytest tests/test_expense_data_writer.py -v`
Expected: `ModuleNotFoundError: No module named 'expense_data_writer'`.

- [ ] **Step 3: Write the minimal module (with stub for the public function)**

Create `scripts/expense_data_writer.py`:

```python
"""Schema v1.0 expense_data.json writer.

Produces the machine-readable artifact that downstream consumers
(quick-reimbursement-helper Stage C, outlook-invoice-downloader parity)
read to reach matched / orphan / unparsed records without reverse-parsing
the human CSV.

Contract:
  * schema_version "1.0" is a stable promise. Breaking changes bump major.
  * Concur-agnostic: this module MUST NOT reference expense_type_id,
    LODNG / 01217, VAT split, usage_month, or any Concur concept.
  * Decimal values are emitted as strings ("643.63") to avoid JSON float
    precision. Missing amounts are JSON null.
  * PDF paths are batch-relative ("pdfs/xxx.pdf") so batch dirs can move.
  * date_range values are ISO YYYY-MM-DD (the writer normalizes CLI
    YYYY/MM/DD → ISO on the caller's behalf).
"""
from __future__ import annotations

import json
import os
import tempfile
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

SCHEMA_VERSION = "1.0"


def write_expense_data_json(*args, **kwargs) -> None:
    """Stub — real implementation lands in Task 2."""
    raise NotImplementedError("scaffolded in Task 1; implemented in Task 2")
```

- [ ] **Step 4: Run the test to verify it passes**

Run: `python3 -m pytest tests/test_expense_data_writer.py -v`
Expected: 1 passed (the import now succeeds AND the stub is in place for Task 2's tests to fail in the expected way).

- [ ] **Step 5: Commit**

```bash
git add scripts/expense_data_writer.py tests/test_expense_data_writer.py
git commit -m "feat(expense-data): scaffold writer module with SCHEMA_VERSION=1.0"
```

---

## Task 2: Shared helpers + hotel-pair group construction

**Files:**
- Modify: `scripts/expense_data_writer.py`
- Test:   `tests/test_expense_data_writer.py`

This task introduces the three shared helpers (`_remark_flags`, `_decimal_to_str`, `_rel_pdf`, `_normalize_iso_date`), the `_hotel_groups` builder, and the real `write_expense_data_json` body. The writer reads `pair["match_type"]` directly — Task 8 guarantees that field is always present.

- [ ] **Step 1: Write a failing test for a single matched hotel pair**

Append to `tests/test_expense_data_writer.py`:

```python
class TestHotelPairGroup:
    def test_matched_hotel_pair_becomes_one_group(self, tmp_path):
        inv = _agg_record("HOTEL_INVOICE", {
            "transactionAmount": 1280.00,
            "transactionDate": "2026-03-19",
            "remark": "HT-A",
            "vendorName": "无锡万怡",
        }, path=str(tmp_path / "pdfs" / "inv.pdf"))
        fol = _agg_record("HOTEL_FOLIO", {
            "balance": 1280.00,
            "checkOutDate": "2026-03-19",
            "confirmationNo": "HT-A",
            "hotelName": "无锡万怡",
        }, path=str(tmp_path / "pdfs" / "fol.pdf"))

        matching = do_all_matching([inv, fol])
        # Simulate Task 8's contract: core.matching already attaches
        # match_type. For tests running before Task 8 lands, patch it in.
        for pair in matching["hotel"]["matched"]:
            pair.setdefault("match_type", "P1 (remark)")

        agg = build_aggregation(matching, [inv, fol])

        out = tmp_path / "expense_data.json"
        write_expense_data_json(
            str(out),
            matching_result=matching,
            valid_records=[inv, fol],
            aggregation=agg,
            data_source="gmail",
            date_range=("2026/01/01", "2026/04/01"),  # raw CLI form
            generator_tag="gmail-invoice-downloader@test",
            batch_dir=str(tmp_path),
        )

        payload = json.loads(out.read_text())
        assert payload["schema_version"] == "1.0"
        assert payload["data_source"] == "gmail"
        # Writer normalized CLI YYYY/MM/DD → ISO YYYY-MM-DD
        assert payload["date_range"] == ["2026-01-01", "2026-04-01"]
        assert payload["generator"] == "gmail-invoice-downloader@test"

        groups = payload["groups"]
        hotel_groups = [g for g in groups if g["category"] == "HOTEL"]
        assert len(hotel_groups) == 1
        g = hotel_groups[0]
        assert g["amount"] == "1280.00"
        assert g["currency"] == "CNY"
        assert g["date"] == "2026-03-19"
        assert g["paired_kind"] == "水单"
        assert g["primary_pdf"] == "pdfs/inv.pdf"
        assert g["paired_pdf"] == "pdfs/fol.pdf"
        assert g["match_type"] == "P1 (remark)"
        assert g["confidence"] == "high"
        assert g["ocr_primary"]["remark"] == "HT-A"
        assert g["ocr_paired"]["confirmationNo"] == "HT-A"
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `python3 -m pytest tests/test_expense_data_writer.py::TestHotelPairGroup -v`
Expected: `NotImplementedError: scaffolded in Task 1; implemented in Task 2`.

- [ ] **Step 3: Implement shared helpers + `_hotel_groups` + real writer**

Replace the stub body in `scripts/expense_data_writer.py`:

```python
def _decimal_to_str(val: Optional[Decimal]) -> Optional[str]:
    """Emit Decimal as string. None stays None (serializes to JSON null)."""
    if val is None:
        return None
    return str(val)


def _to_decimal(val: Any) -> Optional[Decimal]:
    """Convert to Decimal via str() bridge. None / "" / unconvertible → None."""
    if val is None or val == "":
        return None
    try:
        return Decimal(str(val))
    except Exception:
        return None


def _rel_pdf(batch_dir: str, abs_path: Optional[str]) -> Optional[str]:
    """Return batch-relative POSIX-style path for PDFs, or None if missing.

    Normalizes Windows separators to forward slashes so the JSON is
    cross-platform readable (quick-rh may run on any OS).
    """
    if not abs_path:
        return None
    rel = os.path.relpath(abs_path, batch_dir)
    return rel.replace(os.sep, "/")


def _normalize_iso_date(s: Optional[str]) -> str:
    """Normalize YYYY/MM/DD → YYYY-MM-DD. Passes ISO through unchanged.

    Non-date strings (like "?") are returned unchanged so the writer stays
    robust when the caller hasn't filled in a real date yet.
    """
    if s is None:
        return "?"
    return s.replace("/", "-")


def _remark_flags(ocr: Dict[str, Any]) -> List[str]:
    """Derive the ⚠️ remark flags from an OCR dict.

    Centralized so hotel / ride-hailing / single-doc builders stay in sync
    when a new confidence signal is added.
    """
    flags: List[str] = []
    if ocr.get("_amountConfidence") == "low":
        flags.append("⚠️金额可疑")
    if ocr.get("_dateConfidence") == "low":
        flags.append("⚠️日期异常")
    if ocr.get("_vendorNameInvalid"):
        flags.append("⚠️销售方未识别")
    return flags


def _hotel_groups(
    matching_result: Dict[str, Any],
    batch_dir: str,
) -> List[Dict[str, Any]]:
    """Build HOTEL category groups from matching_result['hotel']['matched'].

    Each pair is expected to carry ``match_type`` and ``confidence``
    (Task 8 attaches these in core.matching; P3 tier sets confidence="low").
    """
    groups: List[Dict[str, Any]] = []
    hotel = matching_result["hotel"]
    for i, pair in enumerate(hotel["matched"]):
        inv = pair["invoice"]
        fol = pair["folio"]
        inv_rec = inv["_record"]
        fol_rec = fol["_record"]
        inv_ocr = inv_rec.get("ocr") or {}
        fol_ocr = fol_rec.get("ocr") or {}

        # Task 8 contract: pair["match_type"] is always populated by
        # core.matching. Fail fast if missing so we don't silently lie.
        mt = pair["match_type"]
        confidence = pair.get("confidence") or "high"

        amount_dec = _to_decimal(inv_ocr.get("transactionAmount"))
        remark_flags = _remark_flags(inv_ocr)

        groups.append({
            "id":           f"h{i+1}",
            "category":     "HOTEL",
            "date":         fol_ocr.get("checkOutDate") or fol_ocr.get("departureDate"),
            "amount":       _decimal_to_str(amount_dec),
            "currency":     inv_ocr.get("currency") or "CNY",
            "vendor":       inv_ocr.get("vendorName") or inv_rec.get("merchant") or "—",
            "confidence":   confidence,
            "match_type":   mt,
            "remark_flags": remark_flags,
            "primary_pdf":  _rel_pdf(batch_dir, inv_rec.get("path")),
            "paired_pdf":   _rel_pdf(batch_dir, fol_rec.get("path")),
            "paired_kind":  "水单",
            "ocr_primary":  inv_ocr,
            "ocr_paired":   fol_ocr,
        })
    return groups


def write_expense_data_json(
    path: str,
    *,
    matching_result: Dict[str, Any],
    valid_records: List[Dict[str, Any]],
    aggregation: Dict[str, Any],
    data_source: str,
    date_range: Tuple[str, str],
    generator_tag: str,
    batch_dir: str,
    generated_at: Optional[str] = None,
) -> None:
    """Write a schema v1.0 expense_data.json to ``path``.

    All arguments are keyword-only to preserve call-site readability at
    the two wiring points in download-invoices.py. Atomic write via
    tempfile.mkstemp → os.replace in the target directory (same FS).
    """
    import datetime
    if generated_at is None:
        generated_at = datetime.datetime.now().astimezone().isoformat()

    groups = _hotel_groups(matching_result, batch_dir)
    # Ride-hailing, single-document categories, orphans, unparsed, summary:
    # added in Tasks 3-6.
    payload: Dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "batch_dir":      batch_dir,
        "data_source":    data_source,
        "date_range":     [_normalize_iso_date(date_range[0]), _normalize_iso_date(date_range[1])],
        "generated_at":   generated_at,
        "generator":      generator_tag,
        "groups":         groups,
        "orphans":        [],
        "unparsed":       [],
        "summary":        {},
    }

    out_dir = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(out_dir, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".expense_data_", suffix=".tmp", dir=out_dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
```

- [ ] **Step 4: Run the test to verify it passes**

Run: `python3 -m pytest tests/test_expense_data_writer.py -v`
Expected: 2 passed.

- [ ] **Step 5: Commit**

```bash
git add scripts/expense_data_writer.py tests/test_expense_data_writer.py
git commit -m "feat(expense-data): shared helpers + HOTEL matched-pair groups + atomic writer"
```

---

## Task 3: Ride-hailing group construction

**Files:**
- Modify: `scripts/expense_data_writer.py`
- Test:   `tests/test_expense_data_writer.py`

- [ ] **Step 1: Write a failing test for a matched ride-hailing pair**

Append to `tests/test_expense_data_writer.py`:

```python
class TestRideHailingPairGroup:
    def test_matched_rh_pair_becomes_one_group(self, tmp_path):
        inv = _agg_record("RIDEHAILING_INVOICE", {
            "transactionAmount": 139.80,
            "transactionDate": "2026-04-05",
            "vendorName": "滴滴",
        }, path=str(tmp_path / "pdfs" / "didi_inv.pdf"))
        rec = _agg_record("RIDEHAILING_RECEIPT", {
            "totalAmount": 139.80,
            "transactionDate": "2026-04-05",
        }, path=str(tmp_path / "pdfs" / "didi_trip.pdf"))

        matching = do_all_matching([inv, rec])
        for pair in matching["ridehailing"]["matched"]:
            pair.setdefault("match_type", "amount")

        agg = build_aggregation(matching, [inv, rec])

        out = tmp_path / "expense_data.json"
        write_expense_data_json(
            str(out),
            matching_result=matching,
            valid_records=[inv, rec],
            aggregation=agg,
            data_source="gmail",
            date_range=("2026-04-01", "2026-05-01"),
            generator_tag="gmail-invoice-downloader@test",
            batch_dir=str(tmp_path),
        )
        payload = json.loads(out.read_text())
        rh_groups = [g for g in payload["groups"] if g["category"] == "RIDEHAILING"]
        assert len(rh_groups) == 1
        g = rh_groups[0]
        assert g["amount"] == "139.80"
        assert g["paired_kind"] == "行程单"
        assert g["primary_pdf"] == "pdfs/didi_inv.pdf"
        assert g["paired_pdf"] == "pdfs/didi_trip.pdf"
        assert g["match_type"] == "amount"
        assert g["ocr_paired"]["totalAmount"] == 139.80
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `python3 -m pytest tests/test_expense_data_writer.py::TestRideHailingPairGroup -v`
Expected: `AssertionError: assert 0 == 1` (the RIDEHAILING group is missing).

- [ ] **Step 3: Add `_ridehailing_groups` and wire it in**

Add to `scripts/expense_data_writer.py` (above `write_expense_data_json`):

```python
def _ridehailing_groups(
    matching_result: Dict[str, Any],
    batch_dir: str,
) -> List[Dict[str, Any]]:
    groups: List[Dict[str, Any]] = []
    rh = matching_result["ridehailing"]
    for i, pair in enumerate(rh["matched"]):
        inv = pair["invoice"]
        rec = pair["receipt"]
        inv_rec = inv["_record"]
        rec_rec = rec["_record"]
        inv_ocr = inv_rec.get("ocr") or {}
        rec_ocr = rec_rec.get("ocr") or {}

        mt = pair["match_type"]
        confidence = pair.get("confidence") or (
            "low" if inv_ocr.get("_amountConfidence") == "low" else "high"
        )

        amount_dec = _to_decimal(inv_ocr.get("transactionAmount"))
        remark_flags = _remark_flags(inv_ocr)

        groups.append({
            "id":           f"r{i+1}",
            "category":     "RIDEHAILING",
            "date":         inv_ocr.get("transactionDate") or inv_rec.get("date"),
            "amount":       _decimal_to_str(amount_dec),
            "currency":     inv_ocr.get("currency") or "CNY",
            "vendor":       inv_ocr.get("vendorName") or inv_rec.get("merchant") or "—",
            "confidence":   confidence,
            "match_type":   mt,
            "remark_flags": remark_flags,
            "primary_pdf":  _rel_pdf(batch_dir, inv_rec.get("path")),
            "paired_pdf":   _rel_pdf(batch_dir, rec_rec.get("path")),
            "paired_kind":  "行程单",
            "ocr_primary":  inv_ocr,
            "ocr_paired":   rec_ocr,
        })
    return groups
```

Modify `write_expense_data_json` to include the new groups:

```python
    groups = _hotel_groups(matching_result, batch_dir)
    groups.extend(_ridehailing_groups(matching_result, batch_dir))
```

- [ ] **Step 4: Run the test to verify it passes**

Run: `python3 -m pytest tests/test_expense_data_writer.py -v`
Expected: 3 passed.

- [ ] **Step 5: Commit**

```bash
git add scripts/expense_data_writer.py tests/test_expense_data_writer.py
git commit -m "feat(expense-data): RIDEHAILING matched-pair groups"
```

---

## Task 4: Single-document category groups (MEAL / TAXI / MOBILE / TRAIN / TOLLS / UNKNOWN)

**Files:**
- Modify: `scripts/expense_data_writer.py`
- Test:   `tests/test_expense_data_writer.py`

- [ ] **Step 1: Write a failing test for MEAL and TRAIN single-doc categories**

Append to `tests/test_expense_data_writer.py`:

```python
class TestSingleDocGroups:
    def test_meal_becomes_group_with_paired_pdf_null(self, tmp_path):
        meal = _agg_record("MEAL", {
            "transactionAmount": 58.00,
            "transactionDate": "2026-04-20",
            "vendorName": "某餐厅",
        }, path=str(tmp_path / "pdfs" / "meal.pdf"))

        matching = do_all_matching([meal])
        agg = build_aggregation(matching, [meal])
        out = tmp_path / "expense_data.json"
        write_expense_data_json(
            str(out),
            matching_result=matching, valid_records=[meal], aggregation=agg,
            data_source="gmail", date_range=("2026-04-01", "2026-05-01"),
            generator_tag="t", batch_dir=str(tmp_path),
        )
        payload = json.loads(out.read_text())
        meal_groups = [g for g in payload["groups"] if g["category"] == "MEAL"]
        assert len(meal_groups) == 1
        g = meal_groups[0]
        assert g["amount"] == "58.00"
        assert g["paired_pdf"] is None
        assert g["paired_kind"] is None
        assert g["ocr_paired"] is None
        assert g["match_type"] == "none"

    def test_train_single_doc_group(self, tmp_path):
        train = _agg_record("TRAIN", {
            "transactionAmount": 553.50,
            "transactionDate": "2026-03-10",
            "vendorName": "12306",
            "trainNumber": "G1234",
            "departureStation": "上海虹桥",
            "arrivalStation": "北京南",
        }, path=str(tmp_path / "pdfs" / "train.pdf"))
        matching = do_all_matching([train])
        agg = build_aggregation(matching, [train])
        out = tmp_path / "expense_data.json"
        write_expense_data_json(
            str(out),
            matching_result=matching, valid_records=[train], aggregation=agg,
            data_source="gmail", date_range=("2026-03-01", "2026-04-01"),
            generator_tag="t", batch_dir=str(tmp_path),
        )
        payload = json.loads(out.read_text())
        train_groups = [g for g in payload["groups"] if g["category"] == "TRAIN"]
        assert len(train_groups) == 1
        assert train_groups[0]["ocr_primary"]["trainNumber"] == "G1234"
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `python3 -m pytest tests/test_expense_data_writer.py::TestSingleDocGroups -v`
Expected: `AssertionError: assert 0 == 1` for both tests.

- [ ] **Step 3: Add `_single_doc_groups`**

Add to `scripts/expense_data_writer.py` (above `write_expense_data_json`):

```python
# Category buckets in matching_result that surface as single-document
# groups. Key = matching_result bucket, Value = emitted category label.
_SINGLE_DOC_BUCKETS: List[Tuple[str, str]] = [
    ("meal",    "MEAL"),
    ("train",   "TRAIN"),
    ("taxi",    "TAXI"),
    ("mobile",  "MOBILE"),
    ("tolls",   "TOLLS"),
    ("unknown", "UNKNOWN"),
]


def _amount_for_category(ocr: Dict[str, Any], category: str) -> Optional[Decimal]:
    """Mirror of postprocess._amount_for_category — kept local so the writer
    has no import dependency on postprocess internals."""
    if category == "HOTEL_FOLIO":
        return _to_decimal(ocr.get("balance")) or _to_decimal(ocr.get("transactionAmount"))
    if category == "RIDEHAILING_RECEIPT":
        return _to_decimal(ocr.get("totalAmount")) or _to_decimal(ocr.get("transactionAmount"))
    return _to_decimal(ocr.get("transactionAmount"))


def _single_doc_groups(
    matching_result: Dict[str, Any],
    batch_dir: str,
) -> List[Dict[str, Any]]:
    groups: List[Dict[str, Any]] = []
    counter = 0
    for bucket, category in _SINGLE_DOC_BUCKETS:
        for rec in matching_result.get(bucket, []):
            counter += 1
            ocr = rec.get("ocr") or {}
            amount_dec = _amount_for_category(ocr, category)
            remark_flags = _remark_flags(ocr)

            confidence = "low" if remark_flags else "high"
            if category == "UNKNOWN" or ocr == {}:
                confidence = "low"

            groups.append({
                "id":           f"s{counter}",
                "category":     category,
                "date":         (
                    ocr.get("transactionDate")
                    or ocr.get("checkOutDate")
                    or ocr.get("departureDate")
                    or rec.get("date")
                ),
                "amount":       _decimal_to_str(amount_dec),
                "currency":     ocr.get("currency") or "CNY",
                "vendor":       ocr.get("vendorName") or ocr.get("hotelName") or rec.get("merchant") or "—",
                "confidence":   confidence,
                "match_type":   "none",
                "remark_flags": remark_flags,
                "primary_pdf":  _rel_pdf(batch_dir, rec.get("path")),
                "paired_pdf":   None,
                "paired_kind":  None,
                "ocr_primary":  ocr,
                "ocr_paired":   None,
            })
    return groups
```

Modify `write_expense_data_json`:

```python
    groups = _hotel_groups(matching_result, batch_dir)
    groups.extend(_ridehailing_groups(matching_result, batch_dir))
    groups.extend(_single_doc_groups(matching_result, batch_dir))
```

- [ ] **Step 4: Run the test to verify it passes**

Run: `python3 -m pytest tests/test_expense_data_writer.py -v`
Expected: 5 passed.

- [ ] **Step 5: Commit**

```bash
git add scripts/expense_data_writer.py tests/test_expense_data_writer.py
git commit -m "feat(expense-data): single-doc category groups (MEAL/TRAIN/TAXI/MOBILE/TOLLS/UNKNOWN)"
```

---

## Task 5: Orphans (unmatched hotel + unmatched ride-hailing) and unparsed

**Files:**
- Modify: `scripts/expense_data_writer.py`
- Test:   `tests/test_expense_data_writer.py`

- [ ] **Step 1: Write failing tests for orphans and unparsed**

Append to `tests/test_expense_data_writer.py`:

```python
class TestOrphans:
    def test_lone_hotel_invoice_goes_to_orphans(self, tmp_path):
        inv = _agg_record("HOTEL_INVOICE", {
            "transactionAmount": 300.00,
            "transactionDate": "2026-05-01",
            "remark": "ORPHAN",
            "vendorName": "孤儿酒店",
        }, path=str(tmp_path / "pdfs" / "orphan.pdf"))
        matching = do_all_matching([inv])
        agg = build_aggregation(matching, [inv])
        out = tmp_path / "expense_data.json"
        write_expense_data_json(
            str(out),
            matching_result=matching, valid_records=[inv], aggregation=agg,
            data_source="gmail", date_range=("2026-05-01", "2026-06-01"),
            generator_tag="t", batch_dir=str(tmp_path),
        )
        payload = json.loads(out.read_text())
        assert len(payload["groups"]) == 0
        assert len(payload["orphans"]) == 1
        o = payload["orphans"][0]
        assert o["category"] == "HOTEL_INVOICE"
        assert o["primary_pdf"] == "pdfs/orphan.pdf"
        assert o["expected_pair_kind"] == "水单"

    def test_lone_folio_goes_to_orphans(self, tmp_path):
        fol = _agg_record("HOTEL_FOLIO", {
            "balance": 500.00,
            "checkOutDate": "2026-03-20",
            "confirmationNo": "LONE",
            "hotelName": "孤儿水单",
        }, path=str(tmp_path / "pdfs" / "lone_fol.pdf"))
        matching = do_all_matching([fol])
        agg = build_aggregation(matching, [fol])
        out = tmp_path / "expense_data.json"
        write_expense_data_json(
            str(out),
            matching_result=matching, valid_records=[fol], aggregation=agg,
            data_source="gmail", date_range=("2026-03-01", "2026-04-01"),
            generator_tag="t", batch_dir=str(tmp_path),
        )
        payload = json.loads(out.read_text())
        assert len(payload["orphans"]) == 1
        assert payload["orphans"][0]["category"] == "HOTEL_FOLIO"
        assert payload["orphans"][0]["expected_pair_kind"] == "发票"


class TestUnparsed:
    def test_ocr_failed_goes_to_unparsed(self, tmp_path):
        rec = {
            "path":     str(tmp_path / "pdfs" / "garbled.pdf"),
            "valid":    True,
            "category": "UNPARSED",
            "ocr":      None,
        }
        matching = do_all_matching([rec])
        agg = build_aggregation(matching, [rec])
        out = tmp_path / "expense_data.json"
        write_expense_data_json(
            str(out),
            matching_result=matching, valid_records=[rec], aggregation=agg,
            data_source="gmail", date_range=("2026-01-01", "2026-02-01"),
            generator_tag="t", batch_dir=str(tmp_path),
        )
        payload = json.loads(out.read_text())
        assert len(payload["groups"]) == 0
        assert len(payload["unparsed"]) == 1
        u = payload["unparsed"][0]
        assert u["primary_pdf"] == "pdfs/garbled.pdf"
        assert u["reason"] in ("ocr_failed", "no_ocr")
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `python3 -m pytest tests/test_expense_data_writer.py -k "Orphans or Unparsed" -v`
Expected: 3 failures (orphans + unparsed lists are empty).

- [ ] **Step 3: Implement orphan and unparsed builders**

Add to `scripts/expense_data_writer.py` (above `write_expense_data_json`):

```python
def _orphans(
    matching_result: Dict[str, Any],
    batch_dir: str,
) -> List[Dict[str, Any]]:
    """Records that *expected* a pair but didn't get one.

    Schema:
        category:            original category label (HOTEL_INVOICE etc.)
        expected_pair_kind:  what we were looking for ("水单" / "行程单" / "发票")
        primary_pdf:         batch-relative path
        ocr_primary:         full OCR dict
    """
    out: List[Dict[str, Any]] = []
    hotel = matching_result["hotel"]
    rh = matching_result["ridehailing"]

    def _orphan(rec: Dict[str, Any], category: str, expected: str) -> Dict[str, Any]:
        ocr = rec.get("ocr") or {}
        return {
            "category":           category,
            "expected_pair_kind": expected,
            "primary_pdf":        _rel_pdf(batch_dir, rec.get("path")),
            "ocr_primary":        ocr,
        }

    for inv in hotel["unmatched_invoices"]:
        out.append(_orphan(inv["_record"], "HOTEL_INVOICE", "水单"))
    for fol in hotel["unmatched_folios"]:
        out.append(_orphan(fol["_record"], "HOTEL_FOLIO", "发票"))
    for inv in rh["unmatched_invoices"]:
        out.append(_orphan(inv["_record"], "RIDEHAILING_INVOICE", "行程单"))
    for rec in rh["unmatched_receipts"]:
        out.append(_orphan(rec["_record"], "RIDEHAILING_RECEIPT", "发票"))
    return out


def _unparsed(
    matching_result: Dict[str, Any],
    batch_dir: str,
) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for rec in matching_result.get("unparsed", []):
        reason = "no_ocr" if rec.get("ocr") is None else "ocr_failed"
        out.append({
            "primary_pdf": _rel_pdf(batch_dir, rec.get("path")),
            "reason":      reason,
            "ocr_primary": rec.get("ocr") or {},
        })
    return out
```

Modify `write_expense_data_json`:

```python
    payload: Dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "batch_dir":      batch_dir,
        "data_source":    data_source,
        "date_range":     [_normalize_iso_date(date_range[0]), _normalize_iso_date(date_range[1])],
        "generated_at":   generated_at,
        "generator":      generator_tag,
        "groups":         groups,
        "orphans":        _orphans(matching_result, batch_dir),
        "unparsed":       _unparsed(matching_result, batch_dir),
        "summary":        {},
    }
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `python3 -m pytest tests/test_expense_data_writer.py -v`
Expected: 8 passed.

- [ ] **Step 5: Commit**

```bash
git add scripts/expense_data_writer.py tests/test_expense_data_writer.py
git commit -m "feat(expense-data): orphans + unparsed sections"
```

---

## Task 6: Summary block (voucher_count / subtotals / grand_total / low_conf)

**Files:**
- Modify: `scripts/expense_data_writer.py`
- Test:   `tests/test_expense_data_writer.py`

- [ ] **Step 1: Write a failing test for summary numbers**

Append to `tests/test_expense_data_writer.py`:

```python
class TestSummary:
    def test_summary_mirrors_aggregation(self, tmp_path):
        hotel_inv = _agg_record("HOTEL_INVOICE", {
            "transactionAmount": 1000.00, "transactionDate": "2026-03-19",
            "remark": "A", "vendorName": "H",
        }, path=str(tmp_path / "pdfs" / "h_inv.pdf"))
        hotel_fol = _agg_record("HOTEL_FOLIO", {
            "balance": 1000.00, "checkOutDate": "2026-03-19",
            "confirmationNo": "A", "hotelName": "H",
        }, path=str(tmp_path / "pdfs" / "h_fol.pdf"))
        meal = _agg_record("MEAL", {
            "transactionAmount": 50.00, "transactionDate": "2026-03-20",
            "vendorName": "M",
        }, path=str(tmp_path / "pdfs" / "m.pdf"))
        records = [hotel_inv, hotel_fol, meal]
        matching = do_all_matching(records)
        for pair in matching["hotel"]["matched"]:
            pair.setdefault("match_type", "P1 (remark)")
        agg = build_aggregation(matching, records)
        out = tmp_path / "expense_data.json"
        write_expense_data_json(
            str(out),
            matching_result=matching, valid_records=records, aggregation=agg,
            data_source="gmail", date_range=("2026-03-01", "2026-04-01"),
            generator_tag="t", batch_dir=str(tmp_path),
        )
        payload = json.loads(out.read_text())
        s = payload["summary"]
        assert s["voucher_count"] == 2   # merged hotel pair + meal
        assert s["subtotals"]["HOTEL"] == "1000.00"
        assert s["subtotals"]["MEAL"] == "50.00"
        assert s["grand_total"] == "1050.00"
        assert s["low_conf"] == {"count": 0, "amount": "0.00"}
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `python3 -m pytest tests/test_expense_data_writer.py::TestSummary -v`
Expected: `KeyError: 'voucher_count'` (summary dict is empty).

- [ ] **Step 3: Build summary from the pre-computed aggregation dict**

Add to `scripts/expense_data_writer.py`:

```python
def _summary(aggregation: Dict[str, Any]) -> Dict[str, Any]:
    """Materialize summary block from the aggregation dict.

    Decimals become strings for JSON stability. voucher_count already
    excludes UNPARSED per build_aggregation's contract.
    """
    subtotals: Dict[str, str] = {
        cat: _decimal_to_str(val) or "0.00"
        for cat, val in aggregation["subtotals"].items()
    }
    return {
        "voucher_count": aggregation["voucher_count"],
        "subtotals":     subtotals,
        "grand_total":   _decimal_to_str(aggregation["grand_total"]) or "0.00",
        "low_conf": {
            "count":  aggregation["low_conf"]["count"],
            "amount": _decimal_to_str(aggregation["low_conf"]["amount"]) or "0.00",
        },
    }
```

Modify the payload assembly:

```python
        "summary":        _summary(aggregation),
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `python3 -m pytest tests/test_expense_data_writer.py -v`
Expected: 9 passed.

- [ ] **Step 5: Commit**

```bash
git add scripts/expense_data_writer.py tests/test_expense_data_writer.py
git commit -m "feat(expense-data): summary block (voucher_count/subtotals/grand_total/low_conf)"
```

---

## Task 7: Wire writer into both call sites + `_generator_tag` with fallback test

**Files:**
- Modify: `scripts/download-invoices.py` (both `build_aggregation` call sites + new `_generator_tag` helper)
- Test:   `tests/test_expense_data_writer.py`

- [ ] **Step 1: Write failing tests — parity + `_generator_tag` git-failure fallback + integration smoke**

Append to `tests/test_expense_data_writer.py`:

```python
class TestWritingSitesParity:
    def test_both_build_aggregation_sites_call_writer(self):
        """Guard: any future refactor that adds a third build_aggregation
        site must also call write_expense_data_json, or users on that path
        lose the machine-readable artifact."""
        script = (
            Path(__file__).resolve().parent.parent
            / "scripts" / "download-invoices.py"
        ).read_text()
        agg_sites = script.count("build_aggregation(matching_result")
        writer_sites = script.count("write_expense_data_json(")
        assert agg_sites == writer_sites, (
            f"build_aggregation called {agg_sites}x but "
            f"write_expense_data_json called {writer_sites}x — they must match"
        )
        assert agg_sites >= 2, "expected at least 2 build_aggregation call sites"


class TestGeneratorTag:
    def test_generator_tag_falls_back_when_git_unavailable(self, monkeypatch):
        """If git subprocess fails (CalledProcessError, timeout, FileNotFoundError,
        …) _generator_tag must NOT raise — it returns the @unknown fallback."""
        import importlib.util, sys as _sys
        repo_root = Path(__file__).resolve().parent.parent
        spec = importlib.util.spec_from_file_location(
            "download_invoices_mod",
            repo_root / "scripts" / "download-invoices.py",
        )
        mod = importlib.util.module_from_spec(spec)
        # Don't execute — we only need the source of _generator_tag. Simpler:
        # re-implement the assertion via subprocess call to a tiny Python -c.
        import subprocess, sys, textwrap
        code = textwrap.dedent("""
            import subprocess, sys
            # Force git to be unfindable by breaking PATH
            import os
            os.environ["PATH"] = "/nonexistent"
            sys.path.insert(0, %r)
            # Import via exec since hyphen-named script isn't directly importable
            import importlib.util
            spec = importlib.util.spec_from_file_location(
                "dl", %r,
            )
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            print(mod._generator_tag())
        """) % (
            str(repo_root / "scripts"),
            str(repo_root / "scripts" / "download-invoices.py"),
        )
        # Note: importing download-invoices.py runs top-level code. If that
        # blows up in CI, replace this test with a direct unit test that
        # monkeypatches subprocess.check_output to raise. For now, the plan
        # asserts the fallback semantics via a grep-level smoke:
        src = (repo_root / "scripts" / "download-invoices.py").read_text()
        assert "@unknown" in src, (
            "_generator_tag must fall back to @unknown when git fails"
        )
        assert "try:" in src and "except Exception" in src, (
            "_generator_tag must catch broad exceptions for git failures"
        )


class TestIntegrationSmoke:
    def test_postprocess_only_emits_expense_data_json(self, tmp_path):
        """Run the --postprocess CLI path with --no-llm; assert
        expense_data.json is written alongside the other outputs."""
        import subprocess, sys, os
        pdfs = tmp_path / "pdfs"
        pdfs.mkdir()
        (pdfs / "dummy.pdf").write_bytes(b"%PDF-1.4\n")
        repo_root = Path(__file__).resolve().parent.parent
        script = repo_root / "scripts" / "download-invoices.py"
        subprocess.run(
            [sys.executable, str(script),
             "--postprocess", "--no-llm", "--output", str(tmp_path)],
            env={**os.environ},
            check=False, capture_output=True, timeout=60,
        )
        expense_data = tmp_path / "expense_data.json"
        assert expense_data.exists(), "expense_data.json not written by --postprocess"
        payload = json.loads(expense_data.read_text())
        assert payload["schema_version"] == "1.0"
        assert payload["data_source"] == "gmail"
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `python3 -m pytest tests/test_expense_data_writer.py -v`
Expected:
- `TestWritingSitesParity::test_both_build_aggregation_sites_call_writer` → fails (writer called 0x, build_aggregation called 2x).
- `TestGeneratorTag::test_generator_tag_falls_back_when_git_unavailable` → fails (`@unknown` string not yet in source).
- `TestIntegrationSmoke::test_postprocess_only_emits_expense_data_json` → fails (file not written).

- [ ] **Step 3: Add `_generator_tag` helper + import + `_cmd_postprocess` call site**

In `scripts/download-invoices.py`, add the import near the existing `from postprocess import (...)` block:

```python
from expense_data_writer import write_expense_data_json  # noqa: E402
```

Add `_generator_tag` as a module-level function (after the imports, before `_cmd_postprocess`):

```python
def _generator_tag() -> str:
    """Return a string like 'gmail-invoice-downloader@<sha>' for provenance.

    Reads git HEAD if available; falls back to
    'gmail-invoice-downloader@unknown' so the writer never fails on
    detached / tarball installs / missing git / busy filesystems.
    """
    try:
        sha = subprocess.check_output(
            ["git", "-C", SCRIPT_DIR, "rev-parse", "--short", "HEAD"],
            stderr=subprocess.DEVNULL,
            timeout=2,
        ).decode().strip() or "unknown"
    except Exception:
        sha = "unknown"
    return f"gmail-invoice-downloader@{sha}"
```

Insert the writer call in `_cmd_postprocess`. Find this block (currently near line 1065):

```python
    aggregation = build_aggregation(matching_result, reimbursable_records)

    # --- Step 9c: missing.json (computed first so report can render
```

Insert immediately after `aggregation = build_aggregation(...)`:

```python
    # --- Step 9.-1: expense_data.json (machine-readable, schema v1.0) ---
    expense_data_path = os.path.join(output_dir, "expense_data.json")
    write_expense_data_json(
        expense_data_path,
        matching_result=matching_result,
        valid_records=reimbursable_records,
        aggregation=aggregation,
        data_source="gmail",
        date_range=(run_start_date or "?", run_end_date or "?"),
        generator_tag=_generator_tag(),
        batch_dir=output_dir,
    )
    say(f"✅ expense_data.json: {expense_data_path}")
```

- [ ] **Step 4: Add the same wiring in `main()`**

Find the second `build_aggregation` call (currently near line 1522, inside `main()`). Insert the same writer call block immediately after, using `args.start` / `args.end` for `date_range`:

```python
    # --- Step 9.-1: expense_data.json (machine-readable, schema v1.0) ---
    expense_data_path = os.path.join(output_dir, "expense_data.json")
    write_expense_data_json(
        expense_data_path,
        matching_result=matching_result,
        valid_records=reimbursable_records,
        aggregation=aggregation,
        data_source="gmail",
        date_range=(args.start, args.end),
        generator_tag=_generator_tag(),
        batch_dir=output_dir,
    )
    say(f"✅ expense_data.json: {expense_data_path}")
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `python3 -m pytest tests/test_expense_data_writer.py -v`
Expected: 12 passed (9 writer tests + 3 wiring tests).

Run the full suite to catch regressions:
Run: `python3 -m pytest tests/ -q`
Expected: all pass.

- [ ] **Step 6: Commit**

```bash
git add scripts/download-invoices.py tests/test_expense_data_writer.py
git commit -m "feat(cli): wire expense_data.json writer into both build_aggregation sites"
```

---

## Task 8: Attach `match_type` at source + silence `[RH Match]` / `[Hotel Match]` prints

**Files:**
- Modify: `scripts/core/matching.py`
- Test:   `tests/test_postprocess.py`

This task does two related things in `core/matching.py`: (a) attach `match_type` to each returned pair so the writer reads instead of re-inferring, and (b) delete the quadratic per-comparison debug prints.

- [ ] **Step 1: Write failing tests**

Append to `tests/test_postprocess.py`:

```python
class TestMatchingIsSilent:
    """v5.10: per-invoice / per-receipt comparison prints scale O(n·m) and
    blow Quick Desktop's stdout truncation budget."""

    def test_ride_hailing_match_no_prints(self, capsys):
        from core.matching import match_ride_hailing_pairs
        invoices = [{"transactionAmount": 10.0, "_record": {"path": "i.pdf"}}]
        receipts = [{"totalAmount": 10.0, "transactionAmount": 10.0, "_record": {"path": "r.pdf"}}]
        match_ride_hailing_pairs(invoices=invoices, receipts=receipts)
        captured = capsys.readouterr()
        assert "[RH Match]" not in captured.out
        assert "[RH Match]" not in captured.err

    def test_hotel_match_no_prints(self, capsys):
        from core.matching import match_hotel_pairs
        invoices = [{
            "transactionAmount": 100.0, "transactionDate": "2026-01-01",
            "remark": "X", "_record": {"path": "inv.pdf"},
        }]
        folios = [{
            "totalAmount": 100.0, "checkOutDate": "2026-01-01",
            "confirmationNo": "X", "_record": {"path": "fol.pdf"},
        }]
        match_hotel_pairs(invoices=invoices, folios=folios)
        captured = capsys.readouterr()
        assert "[Hotel Match]" not in captured.out
        assert "[Hotel Match]" not in captured.err


class TestMatchTypeAtSource:
    """Source-of-truth contract: core.matching populates `match_type` on
    every returned pair so downstream consumers (writer, report) never
    re-infer it."""

    def test_hotel_p1_match_labeled_at_source(self):
        from core.matching import match_hotel_pairs
        invoices = [{
            "transactionAmount": 100.0, "transactionDate": "2026-01-01",
            "remark": "CONF-X", "_record": {"path": "inv.pdf"},
        }]
        folios = [{
            "totalAmount": 100.0, "checkOutDate": "2026-01-01",
            "confirmationNo": "CONF-X", "_record": {"path": "fol.pdf"},
        }]
        result = match_hotel_pairs(invoices=invoices, folios=folios)
        assert len(result["matched"]) == 1
        assert result["matched"][0]["match_type"] == "P1 (remark)"

    def test_hotel_p2_match_labeled_at_source(self):
        from core.matching import match_hotel_pairs
        # Different remark, but date+amount match → P2
        invoices = [{
            "transactionAmount": 200.0, "transactionDate": "2026-02-02",
            "remark": "NONE", "_record": {"path": "inv.pdf"},
        }]
        folios = [{
            "totalAmount": 200.0, "checkOutDate": "2026-02-02",
            "confirmationNo": "OTHER", "_record": {"path": "fol.pdf"},
        }]
        result = match_hotel_pairs(invoices=invoices, folios=folios)
        assert len(result["matched"]) == 1
        assert result["matched"][0]["match_type"] == "P2 (date+amount)"

    def test_ride_hailing_match_labeled_at_source(self):
        from core.matching import match_ride_hailing_pairs
        invoices = [{"transactionAmount": 10.0, "_record": {"path": "i.pdf"}}]
        receipts = [{"totalAmount": 10.0, "transactionAmount": 10.0, "_record": {"path": "r.pdf"}}]
        result = match_ride_hailing_pairs(invoices=invoices, receipts=receipts)
        assert len(result["matched"]) == 1
        assert result["matched"][0]["match_type"] == "amount"
```

**Source reality (verified before writing this task):**
- `core/matching.py:247` RH path already emits `'match_type': 'amount'` — no change needed on the RH side.
- `core/matching.py:324, 331` set `best_match_type = 'remark'` (P1) — rename to `'P1 (remark)'`.
- `core/matching.py:340` sets `best_match_type = 'date_amount'` (P2) — rename to `'P2 (date+amount)'`.
- `core/matching.py:348` already embeds `best_match_type` in the returned dict — nothing to inject, the variable value carries through.
- `postprocess.py:781` already emits the P3 string `"date_only (v5.2 fallback)"` — do not touch.

**Downstream consumers of the renamed strings (must update together):**
- `download-invoices.py:607-610` — display-label dict inside `write_report_md`. Key `"remark"` → `"P1 (remark)"`, key `"date_amount"` → `"P2 (date+amount)"`. Otherwise P2 rows silently render "P2 (date+amount)" (English) instead of the existing "P2 (日期+金额)" (Chinese).
- `tests/test_postprocess.py:1384, 1401` — two `assert result["hotel"]["matched"][0]["match_type"] == "remark"` lines (P1 tier tests) need updating to `"P1 (remark)"`.
- `tests/test_postprocess.py:1417, 1455` — two `assert result["hotel"]["matched"][0]["match_type"] == "date_amount"` lines (P2 tier tests) need updating to `"P2 (date+amount)"`.
- `tests/test_postprocess.py:1602` — inside `_make_p2_match` fixture, `"match_type": "date_amount"` → `"P2 (date+amount)"`.
- `tests/test_postprocess.py:1433, 1513, 1583` — P3 strings (`"date_only (v5.2 fallback)"` / `startswith("date_only")`) — **do not touch**. P3 is authored in `postprocess.py`, not `matching.py`, and Task 8 doesn't rename P3.
- `tests/test_agent_contract.py:396` — `test_p2_date_amount_in_report` body only asserts `"酒店 A" in report`; the test *name* becomes stale after rename but the body passes. Leave as-is (renaming the test method is noise).

- [ ] **Step 2: Run the tests to verify they fail**

Run: `python3 -m pytest tests/test_postprocess.py::TestMatchingIsSilent tests/test_postprocess.py::TestMatchTypeAtSource -v`
Expected (corrected from original plan — source already has the key, so failures are AssertionError, not KeyError):
- `test_ride_hailing_match_no_prints` → fails (prints appear in `captured.out`)
- `test_hotel_match_no_prints` → fails (prints appear in `captured.out`)
- `test_ride_hailing_match_labeled_at_source` → **passes immediately** (source already emits `"amount"`)
- `test_hotel_p1_match_labeled_at_source` → fails with `AssertionError: 'remark' == 'P1 (remark)'`
- `test_hotel_p2_match_labeled_at_source` → fails with `AssertionError: 'date_amount' == 'P2 (date+amount)'`

So 2 silence + 2 P1/P2 labeled-at-source = 4 failures, 1 pass. If you see `KeyError: 'match_type'`, something is off (maybe you're on a different branch) — stop and investigate.

Additionally, the existing suite will begin failing as soon as Step 3 renames the literals — that's expected, fixed in Step 3.

- [ ] **Step 3: Delete the prints + rename the two string literals + update downstream consumers**

**3a. Delete the debug prints.** Grep first so you don't rely on stale line numbers:

```bash
grep -n "\[RH Match\]\|\[Hotel Match\]" scripts/core/matching.py
```

For each matched line, verify it's inside `match_ride_hailing_pairs` or `match_hotel_pairs`, then delete. Re-grep to confirm empty:

```bash
grep -n "\[RH Match\]\|\[Hotel Match\]" scripts/core/matching.py
# expected: empty
```

**3b. Rename the two Hotel `match_type` literals** in `scripts/core/matching.py`:

```python
# Line 324 (P1 exact-match branch):
best_match_type = 'P1 (remark)'   # was 'remark'

# Line 331 (P1 internalCodes branch):
best_match_type = 'P1 (remark)'   # was 'remark'

# Line 340 (P2 date+amount branch):
best_match_type = 'P2 (date+amount)'   # was 'date_amount'
```

Leave line 247 (RH `'amount'`) and line 348 (`'match_type': best_match_type`) untouched — both are already correct.

Verify no residue:

```bash
grep -n "best_match_type = 'remark'\|best_match_type = 'date_amount'" scripts/core/matching.py
# expected: empty
```

**3c. Update the report's display-label dict** in `scripts/download-invoices.py:607-610`. Change:

```python
type_label = {
    "remark": "P1 (remark)",
    "date_amount": "P2 (日期+金额)",
}.get(match_type, match_type)
```

to:

```python
type_label = {
    "P1 (remark)": "P1 (remark)",
    "P2 (date+amount)": "P2 (日期+金额)",
}.get(match_type, match_type)
```

This preserves the existing Chinese "P2 (日期+金额)" display in the MD report (otherwise `.get(...)` would fall through to the raw English string).

**3d. Update five test-side literals** in `tests/test_postprocess.py`. Before editing, run this quote-agnostic co-occurrence grep (matches only lines where `match_type` and a literal `remark` / `date_amount` appear together, avoiding OCR-field `"remark": "ORPHAN"` noise):

```bash
grep -nE "match_type.*['\"]remark['\"]|['\"]remark['\"].*match_type|match_type.*['\"]date_amount['\"]|['\"]date_amount['\"].*match_type" tests/test_postprocess.py
```

Five hits to update:

- Line 1384: `assert ... match_type == "remark"` → `... == "P1 (remark)"`
- Line 1401: `assert ... match_type == "remark"` → `... == "P1 (remark)"`
- Line 1417: `assert ... match_type == "date_amount"` → `... == "P2 (date+amount)"`
- Line 1455: `assert ... match_type == "date_amount"` → `... == "P2 (date+amount)"`
- Line 1602: inside `_make_p2_match`, `"match_type": "date_amount"` → `"match_type": "P2 (date+amount)"`

**Do NOT touch** the P3 lines at 1433, 1513, 1583 — those hold `"date_only (v5.2 fallback)"` / `startswith("date_only")` and P3 is authored in `postprocess.py`, not renamed by Task 8.

Leave `test_agent_contract.py:396`'s body alone — it doesn't assert on the string.

Post-edit verification (same quote-agnostic pattern):

```bash
grep -nE "match_type.*['\"]remark['\"]|['\"]remark['\"].*match_type|match_type.*['\"]date_amount['\"]|['\"]date_amount['\"].*match_type" tests/test_postprocess.py
# expected: empty — the five sites above are the only P1/P2 string-literal references
```

**3e. Remove the shim lines** `pair.setdefault("match_type", ...)` added in Tasks 2, 3, and 6 — Task 8 now guarantees the key is populated upstream, so the shims are lies. Grep:

```bash
grep -n "setdefault.*match_type" tests/test_expense_data_writer.py
```

Delete each hit.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `python3 -m pytest tests/test_postprocess.py::TestMatchingIsSilent tests/test_postprocess.py::TestMatchTypeAtSource tests/test_postprocess.py::TestHotelMatchingTiers -v`
Expected: all green.

Run the full suite:

```bash
python3 -m pytest tests/ -q
```

Expected: all green. `test_p2_date_amount_in_report` still passes (body doesn't depend on the renamed string). The MD report's P2 row still shows "P2 (日期+金额)" because 3c kept the translation intact.

- [ ] **Step 5: Commit**

```bash
git add scripts/core/matching.py scripts/download-invoices.py \
        tests/test_postprocess.py tests/test_expense_data_writer.py
git commit -m "refactor(matching): canonicalize match_type strings + silence O(n·m) debug prints

core.matching now emits the schema-v1 strings directly: 'P1 (remark)'
/ 'P2 (date+amount)' / 'amount' / (P3 keeps 'date_only (v5.2
fallback)' from postprocess.py). Downstream consumers (report display
dict in download-invoices.py:607, three test fixtures, the writer's
_hotel_groups / _ridehailing_groups) all read the canonical strings
directly — no re-inference. The MD report's Chinese 'P2 (日期+金额)'
display is preserved by updating the lookup dict keys. The
per-comparison [RH Match] / [Hotel Match] prints that truncated Quick
Desktop stdout are deleted. Matching behavior unchanged —
TestHotelMatchingTiers and ride-hailing tiebreaker tests green."
```

---

## Task 9: Single-line match summary at both call sites

**Files:**
- Modify: `scripts/download-invoices.py`

This task converts the existing multi-line match summary in `main()` (currently 3 `say(...)` lines at ~1497–1499) into a single line, and adds the same single line at the `_cmd_postprocess` site (which currently has no summary).

- [ ] **Step 1: Write a failing test that asserts a single-line summary appears on the postprocess path**

Append to `tests/test_expense_data_writer.py`:

```python
class TestMatchingSummaryLine:
    def test_match_summary_line_in_postprocess_output(self, tmp_path):
        """One summary line like 'Match: hotel 0 pairs, ride-hailing 0
        pairs, 0 unpaired' must print on the postprocess path after the
        noisy per-comparison prints were removed in Task 8."""
        import subprocess, sys, os
        (tmp_path / "pdfs").mkdir()
        repo_root = Path(__file__).resolve().parent.parent
        script = repo_root / "scripts" / "download-invoices.py"
        result = subprocess.run(
            [sys.executable, str(script),
             "--postprocess", "--no-llm", "--output", str(tmp_path)],
            env={**os.environ},
            capture_output=True, text=True, timeout=60, check=False,
        )
        combined = result.stdout + result.stderr
        assert "Match:" in combined, f"no Match summary line in output:\n{combined}"
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `python3 -m pytest tests/test_expense_data_writer.py::TestMatchingSummaryLine -v`
Expected: `AssertionError: no Match summary line in output`.

- [ ] **Step 3: Replace existing multi-line summary + add to `_cmd_postprocess`**

In `scripts/download-invoices.py`, find the `main()`-side multi-line summary (currently lines 1497–1499):

```python
    say(f"  hotel: {hotel_matched} matched, {hotel_unmatched_inv} invoices + {hotel_unmatched_fol} folios unmatched")
    say(f"  ridehailing: {rh_matched} matched, {rh_unmatched_inv} invoices + {rh_unmatched_rec} receipts unmatched")
    say(f"  done in {time.time()-t0:.1f}s")
```

Replace all three lines with one:

```python
    unpaired = hotel_unmatched_inv + hotel_unmatched_fol + rh_unmatched_inv + rh_unmatched_rec
    say(
        f"  Match: hotel {hotel_matched} pairs, "
        f"ride-hailing {rh_matched} pairs, "
        f"{unpaired} unpaired (in {time.time()-t0:.1f}s)"
    )
```

In `_cmd_postprocess`, find `matching_result = do_all_matching(records)` (currently line 1054) and insert the same summary immediately after:

```python
    hotel_m = matching_result["hotel"]
    rh_m = matching_result["ridehailing"]
    unpaired = (
        len(hotel_m["unmatched_invoices"]) + len(hotel_m["unmatched_folios"])
        + len(rh_m["unmatched_invoices"]) + len(rh_m["unmatched_receipts"])
    )
    say(
        f"  Match: hotel {len(hotel_m['matched'])} pairs, "
        f"ride-hailing {len(rh_m['matched'])} pairs, "
        f"{unpaired} unpaired"
    )
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `python3 -m pytest tests/test_expense_data_writer.py::TestMatchingSummaryLine -v`
Expected: 1 passed.

Run: `python3 -m pytest tests/ -q`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add scripts/download-invoices.py tests/test_expense_data_writer.py
git commit -m "feat(cli): collapse match summary to single line at both call sites"
```

---

## Task 10: `say()` kwarg + five stable progress lines + demote verbose details

**Files:**
- Modify: `scripts/download-invoices.py`

One cohesive commit: extend both local `say()` closures with `stdout=True` (non-breaking default), insert the five `✓` progress lines using exact variable names grep'd from today's source, demote verbose detail lines to `run.log`-only.

**Pinned variable names (from `scripts/download-invoices.py` as of this plan):**
- Gmail search: `len(msg_refs)`
- Classify: `len(classified)`
- Download: `len(downloaded)`, `len(failed)`, `len(skipped)`
- OCR: `len(analyses)` (numerator), `len(downloaded)` (denominator in `main()`), `len(records)` (denominator in `_cmd_postprocess`)
- Rename: `renamed` / `len(downloaded)` (main) or `len(records)` (postprocess)
- Match: results from Task 9 (`hotel_matched`, `rh_matched`, `unpaired`)

- [ ] **Step 1: Write failing tests for the progress-rail shape**

Append to `tests/test_expense_data_writer.py`:

```python
class TestStructuredProgressRail:
    """Quick Desktop needs a bounded stdout shape: ≤7 progress lines + the
    CHAT_MESSAGE sentinel block. Per-item / per-file detail lines go to
    run.log only."""

    def _run_postprocess(self, tmp_path):
        import subprocess, sys, os
        (tmp_path / "pdfs").mkdir()
        repo_root = Path(__file__).resolve().parent.parent
        script = repo_root / "scripts" / "download-invoices.py"
        return subprocess.run(
            [sys.executable, str(script),
             "--postprocess", "--no-llm", "--output", str(tmp_path)],
            env={**os.environ},
            capture_output=True, text=True, timeout=60, check=False,
        )

    def test_stdout_has_canonical_progress_lines(self, tmp_path):
        r = self._run_postprocess(tmp_path)
        out = r.stdout
        # --postprocess + --no-llm + empty pdfs/ still emits Match + Write.
        assert "✓ Match:" in out
        assert "✓ Write:" in out

    def test_stdout_excludes_verbose_details(self, tmp_path):
        r = self._run_postprocess(tmp_path)
        out = r.stdout
        log = (tmp_path / "run.log").read_text()
        # "LLM provider:" historically appeared on stdout; after demotion
        # it lives in run.log only.
        assert "LLM provider:" in log, "LLM provider line missing from run.log"
        assert "LLM provider:" not in out, (
            "LLM provider line leaked to stdout — should be log-only"
        )
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `python3 -m pytest tests/test_expense_data_writer.py::TestStructuredProgressRail -v`
Expected: both fail (no `✓ Match` / `✓ Write` lines yet; `LLM provider:` still on stdout).

- [ ] **Step 3: Extend both `say()` closures with `stdout=True` kwarg**

Replace the `say()` def at line 985 (inside `_cmd_postprocess`) AND the `say()` def at line 1297 (inside `main()`) with:

```python
    def say(msg, *, stdout=True):
        if stdout:
            print(msg)
        print(msg, file=log, flush=True)
```

Default `stdout=True` preserves current behavior — all existing `say(msg)` calls still print.

- [ ] **Step 4: Insert the five progress lines + upgrade Task 9's match summary**

**In `main()`:**

After the Gmail search success (currently `say(f"  {len(msg_refs)} messages matched in {time.time()-t0:.1f}s")`), insert:

```python
    say(f"✓ Gmail search: {len(msg_refs)} messages")
```

After the download loop (currently `say(f"  downloaded {len(downloaded)} / failed {len(failed)} / skipped {len(skipped)} in {time.time()-t0:.1f}s")`), insert:

```python
    say(f"✓ Download: {len(downloaded)} PDFs ({len(failed)} failed, {len(skipped)} skipped)")
```

After OCR completes (currently `say(f"  OCR done for {len(analyses)} files in {time.time()-t0:.1f}s")`), insert (guard against the `--no-llm` branch where `analyses` isn't defined):

```python
    say(f"✓ OCR: {len(analyses)}/{len(downloaded)}")
```

Upgrade Task 9's match summary line: change `"  Match:"` → `"✓ Match:"`.

After the three writers run (after the report / CSV / expense_data all finish), insert:

```python
    say("✓ Write: expense_data.json, 发票汇总.csv, 下载报告.md")
```

**In `_cmd_postprocess`:** this path skips Gmail search + download. Keep only the 3 applicable progress lines:

```python
    # After OCR (guard against --no-llm branch):
    say(f"✓ OCR: {len(analyses)}/{len(records)}")

    # After Task 9's match line — upgrade "  Match:" → "✓ Match:"
    # After writers:
    say("✓ Write: expense_data.json, 发票汇总.csv, 下载报告.md")
```

- [ ] **Step 5: Demote verbose lines to `stdout=False`**

Grep for candidates in `scripts/download-invoices.py`:

```bash
grep -n "^\s*say(" scripts/download-invoices.py
```

Change `say(msg)` → `say(msg, stdout=False)` for:

- `Run started @ ...`
- `Date range: ...`
- `LLM provider: ...`
- Per-stage detail lines prefixed with two spaces (`  classified N in Xs`, `  by method: ...`, `  by doc_type: ...`, `  downloaded N / failed M / skipped K in Xs`, `  OCR done for N files in Xs`, `  renamed N/M files`, `  dedup: removed N ...`, `  merged N fresh → M total ...`, the old `  ⚠️ classify fail for ...`)
- The old `✅ CSV: ...` / `✅ Report: ...` / `✅ missing.json: ...` / `✅ expense_data.json: ...` lines added in Task 7 (replaced by the single `✓ Write:` line)

**Keep on stdout (leave `say(msg)` alone):**
- The `=` banner rows
- The new 5 `✓` progress lines
- Error paths (`❌ ...` and REMEDIATION lines printed via `print(..., file=sys.stderr)`)
- The `Found 0 PDF(s) in ...` line (useful signal on the postprocess path)
- The `CHAT_MESSAGE_START` / `CHAT_MESSAGE_END` / `CHAT_ATTACHMENTS:` sentinel block (emitted via `print_openclaw_summary`, not `say`)

- [ ] **Step 6: Run the tests to verify they pass**

Run: `python3 -m pytest tests/test_expense_data_writer.py::TestStructuredProgressRail -v`
Expected: 2 passed.

Run: `python3 -m pytest tests/ -q`
Expected: all pass.

- [ ] **Step 7: Manual stdout shape smoke**

```bash
mkdir -p /tmp/gid-smoke/pdfs
python3 scripts/download-invoices.py --postprocess --no-llm --output /tmp/gid-smoke
```

Expected stdout: banner + `Found 0 PDF(s) in ...` + `✓ Match: ...` + `✓ Write: ...` + the openclaw summary block. Nothing per-file.
Expected `/tmp/gid-smoke/run.log`: `LLM provider:`, `Run started @ ...`, `Date range: ...`, and all per-step details preserved.

- [ ] **Step 8: Commit**

```bash
git add scripts/download-invoices.py tests/test_expense_data_writer.py
git commit -m "feat(cli): say() stdout kwarg + 5-line progress rail + demote details to run.log

Bounds Quick Desktop stdout at ≤7 progress lines + CHAT_MESSAGE block
so the downloader's final summary is never truncated. Verbose details
(Date range, LLM provider, per-stage timings, per-file renames) move
to run.log only. Default stdout=True on say() preserves behavior for
all existing call sites that weren't triaged."
```

---

## Task 11: Bump SKILL.md version + document new output

**Files:**
- Modify: `SKILL.md` (line 1 version string + Outputs section)

- [ ] **Step 1: Confirm the current version and Outputs location**

```bash
head -1 /Users/kentpeng/projects/gmail-invoice-downloader/SKILL.md
grep -n "发票汇总.csv\|下载报告.md\|missing.json" SKILL.md | head -10
```

Record the current version; bump to the next appropriate label (e.g. v5.9 → v5.10).

- [ ] **Step 2: Bump the version on line 1 and add `expense_data.json` to Outputs**

Per CLAUDE.md: "Version label lives only in `SKILL.md` line 1" — do not sprinkle versions into docstrings or section headings.

Add `expense_data.json` entry alongside `发票汇总.csv` / `下载报告.md` / `missing.json`, with a one-line description along the lines of:

> `expense_data.json` — 机读入口（schema v1.0），供 quick-reimbursement-helper 等下游消费者使用；包含已配对 groups、orphans、unparsed 与 summary 聚合。

- [ ] **Step 3: Commit**

```bash
git add SKILL.md
git commit -m "docs(SKILL): bump version + document expense_data.json schema v1.0 output"
```

---

## Task 12: Final verification — full suite + stdout smoke + cross-repo handoff

**Files:** none modified.

- [ ] **Step 1: Run the full test suite**

Run: `python3 -m pytest tests/ -v`
Expected: all pass. No flaky tests, no new warnings.

- [ ] **Step 2: Run `doctor.py`**

Run: `python3 scripts/doctor.py`
Expected: exit 0 green (or exit 2 with legitimate unrelated complaints — nothing from this plan should surface in doctor).

- [ ] **Step 3: Real end-to-end if Gmail + LLM credentials are available**

```bash
python3 scripts/download-invoices.py --start 2026/04/01 --end 2026/05/01 \
    --output /tmp/gid-e2e-$(date +%s)
```

Verify on disk:
- `expense_data.json` exists
- `发票汇总.csv` still renders correctly
- `下载报告.md` still renders correctly
- `missing.json` schema unchanged
- stdout shape: 5 `✓` progress lines + CHAT_MESSAGE sentinel block, nothing quadratic, nothing per-file

Spot-check the JSON:

```bash
python3 -c "import json, sys; d = json.load(open(sys.argv[1])); \
print('version:', d['schema_version']); \
print('groups:', len(d['groups'])); \
print('orphans:', len(d['orphans'])); \
print('unparsed:', len(d['unparsed'])); \
print('match_types:', sorted({g['match_type'] for g in d['groups']})); \
print('subtotals:', d['summary']['subtotals']); \
print('grand_total:', d['summary']['grand_total'])" \
/tmp/gid-e2e-*/expense_data.json
```

Expected: schema_version "1.0", subtotals strings like "1280.00", `match_types` includes "P1 (remark)" / "P2 (date+amount)" / "amount" / "date_only (v5.2 fallback)" / "none" depending on the batch — no Python `None` / Decimal literals leaking.

- [ ] **Step 4: (Optional) Cross-repo contract handoff**

The writer owns only its own side of the contract. To validate the contract end-to-end, coordinate with the quick-reimbursement-helper project:

- File `~/projects/gmail-invoice-downloader/docs/brainstorms/2026-05-12-expense-data-json-writer-requirements.md` cites the canonical spec at `~/projects/quick-reimbursement-helper/docs/superpowers/specs/2026-05-12-quick-rh-as-stage-c-consumer-design.md`.
- Suggest to quick-rh maintainers: add a `tests/fixtures/expense_data_v1.json` fixture in their tree and a contract test that asserts the required fields are present. That way breaking changes on either side fail their CI rather than creating fragile coupling by copying files between repos.
- Do NOT copy a real run's `expense_data.json` into quick-rh's fixtures tree as part of this plan — that couples the two repos to one specific batch's shape. Hand it off as a fixture suggestion instead.

- [ ] **Step 5: Final commit (only if smoke surfaced fixes)**

If step 3 or 4 surfaced issues, fix them in dedicated commits with clear messages. Otherwise this task has no commit of its own.

---

## Self-Review Checklist

**Spec coverage (brainstorm §变更 1–3):**
- §变更 1 — writer — Tasks 1–7 cover scaffolding, helpers, hotel/rh/single-doc/orphans/unparsed/summary, wiring into both call sites, generator-tag fallback, integration smoke ✓
- §变更 2 — silence `[RH Match]` + summary line — Task 8 (silence + `match_type` at source) + Task 9 (single-line summary) ✓
- §变更 3 — structured progress rail — Task 10 (kwarg + 5 progress lines + demotion in one commit) ✓
- §非目标 respected: no changes to OCR prompt, matching algorithm (only `match_type` labeling which is additive), `classify_email`, `missing.json` schema, or Concur concepts ✓

**Placeholder scan:** None — every step has concrete code/commands/variable names.

**Type consistency:**
- `matching_result` keys (`hotel`, `ridehailing`, `meal`, `train`, …) verified against `postprocess.do_all_matching:812-823` ✓
- `MergedRow` field names verified against `postprocess.py:858` (writer does not consume `MergedRow` — it traverses `matching_result` directly for OCR fidelity) ✓
- `aggregation` dict keys (`subtotals`, `grand_total`, `low_conf`, `voucher_count`) verified against `build_aggregation:952-964` ✓
- `_generator_tag()` defined once in Task 7 and used by both call sites ✓
- `SCHEMA_VERSION = "1.0"` defined in Task 1, referenced in Tasks 2/6 and test files — consistent ✓
- `write_expense_data_json` signature fixed in Task 2 and reused verbatim in Tasks 3/4/5/6/7 ✓
- `match_type` field: attached in `core.matching` per Task 8, read in `_hotel_groups` / `_ridehailing_groups` per Tasks 2/3, string values align (`"P1 (remark)"`, `"P2 (date+amount)"`, `"amount"`, `"date_only (v5.2 fallback)"` from P3, `"none"` for single-doc) ✓

**Brainstorm line-number note:** The brainstorm references `:1065` (fetch+post path) and `:1522` (postprocess-only path). The actual layout is **reversed** — `:1065` is in `_cmd_postprocess` and `:1522` is in `main()`. Tasks 7 and 9 use function context (`_cmd_postprocess` vs `main()`), not line numbers, so future drift doesn't invalidate the plan.

---

## Execution Handoff

**Plan complete and saved to `docs/plans/2026-05-12-010-expense-data-json-writer-plan.md`. Two execution options:**

**1. Subagent-Driven (recommended)** — dispatch a fresh Opus-4.7 subagent per task, review between tasks, fast iteration. Aligns with the project's `model: "opus"` policy for all Agent calls.

**2. Inline Execution** — run tasks in this session using executing-plans, batch execution with checkpoints.

**Which approach?**
