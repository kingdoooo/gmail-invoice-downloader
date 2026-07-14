"""Schema v1.1 expense_data.json writer.

Produces the machine-readable artifact that downstream consumers
(quick-reimbursement-helper Stage C, outlook-invoice-downloader parity)
read to reach matched / orphan / unparsed records without reverse-parsing
the human CSV.

Contract:
  * schema_version "1.1" (v1.0 + groups[].locationCity). Additive changes bump minor; breaking changes bump major.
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
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple

from core.location_city import extract_location_city

SCHEMA_VERSION = "1.1"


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
    except (InvalidOperation, ValueError, TypeError):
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


def _normalize_iso_date(s: Optional[str]) -> Optional[str]:
    """Normalize YYYY/MM/DD → YYYY-MM-DD. None → None (JSON null)."""
    if s is None:
        return None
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
        if amount_dec is not None:
            amount_dec = amount_dec.quantize(Decimal("0.01"))
        # Invoice-side and folio-side OCR can independently flag low
        # confidence. Union with order-preserving dedup so downstream
        # consumers see every signal once.
        remark_flags = list(dict.fromkeys(_remark_flags(inv_ocr) + _remark_flags(fol_ocr)))
        # Folio first: locationCity means the actual stay location, and the
        # folio's city is where the hotel is; the invoice tax id is the
        # billing entity's registered address — fallback only.
        location_city = extract_location_city(fol_ocr, "HOTEL_FOLIO") or extract_location_city(inv_ocr, "HOTEL_INVOICE")

        groups.append({
            "id":           f"h{i+1}",
            "category":     "HOTEL",
            "date":         fol_ocr.get("checkOutDate") or fol_ocr.get("departureDate"),
            "locationCity": location_city,
            "amount":       _decimal_to_str(amount_dec),
            "currency":     inv_ocr.get("currency") or "CNY",
            "vendor":       inv_ocr.get("vendorName") or inv_rec.get("merchant") or "—",
            "confidence":   confidence,
            "match_type":   mt,
            "remark_flags": remark_flags,
            "primary_pdf":  _rel_pdf(batch_dir, inv_rec.get("path")),
            "paired_pdf":   _rel_pdf(batch_dir, fol_rec.get("path")),
            "paired_kind":  "水单",
            "ocr_primary":  dict(inv_ocr),
            "ocr_paired":   dict(fol_ocr),
        })
    return groups


def _ridehailing_groups(
    matching_result: Dict[str, Any],
    batch_dir: str,
) -> List[Dict[str, Any]]:
    """Build RIDEHAILING category groups from matching_result['ridehailing']['matched'].

    Each pair carries ``match_type = "amount"`` from core.matching. Confidence
    falls back to an OCR-derived signal when the matcher doesn't set one.
    """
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
        if amount_dec is not None:
            amount_dec = amount_dec.quantize(Decimal("0.01"))
        # Invoice-side and receipt-side OCR can independently flag low
        # confidence. Union with order-preserving dedup so downstream
        # consumers see every signal once.
        remark_flags = list(dict.fromkeys(_remark_flags(inv_ocr) + _remark_flags(rec_ocr)))
        # Receipt first: the trip receipt records where the ride happened;
        # the invoice tax id is the platform HQ's registration — fallback only.
        location_city = extract_location_city(rec_ocr, "RIDEHAILING_RECEIPT") or extract_location_city(inv_ocr, "RIDEHAILING_INVOICE")

        groups.append({
            "id":           f"r{i+1}",
            "category":     "RIDEHAILING",
            "date":         inv_ocr.get("transactionDate") or inv_rec.get("date"),
            "locationCity": location_city,
            "amount":       _decimal_to_str(amount_dec),
            "currency":     inv_ocr.get("currency") or "CNY",
            "vendor":       inv_ocr.get("vendorName") or inv_rec.get("merchant") or "—",
            "confidence":   confidence,
            "match_type":   mt,
            "remark_flags": remark_flags,
            "primary_pdf":  _rel_pdf(batch_dir, inv_rec.get("path")),
            "paired_pdf":   _rel_pdf(batch_dir, rec_rec.get("path")),
            "paired_kind":  "行程单",
            "ocr_primary":  dict(inv_ocr),
            "ocr_paired":   dict(rec_ocr),
        })
    return groups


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
    has no import dependency on postprocess internals.

    Uses explicit ``is None`` fallback (not ``or``) so a legitimate
    ``Decimal("0")`` primary value is preserved rather than silently
    falling through to the secondary field.
    """
    if category == "HOTEL_FOLIO":
        amt = _to_decimal(ocr.get("balance"))
        if amt is None:
            amt = _to_decimal(ocr.get("transactionAmount"))
        return amt
    if category == "RIDEHAILING_RECEIPT":
        amt = _to_decimal(ocr.get("totalAmount"))
        if amt is None:
            amt = _to_decimal(ocr.get("transactionAmount"))
        return amt
    return _to_decimal(ocr.get("transactionAmount"))


def _single_doc_groups(
    matching_result: Dict[str, Any],
    batch_dir: str,
) -> List[Dict[str, Any]]:
    """Build single-document category groups (MEAL / TRAIN / TAXI / MOBILE /
    TOLLS / UNKNOWN) from the raw-record buckets in ``matching_result``.

    These categories have no pair concept — ``paired_pdf`` / ``paired_kind``
    / ``ocr_paired`` are always None, and ``match_type`` is ``"none"``.
    The ``id`` counter is monotonic across all buckets so every single-doc
    group has a unique ``s<N>`` id in emission order.
    """
    groups: List[Dict[str, Any]] = []
    counter = 0
    for bucket, category in _SINGLE_DOC_BUCKETS:
        for rec in matching_result.get(bucket, []):
            counter += 1
            ocr = rec.get("ocr") or {}
            amount_dec = _amount_for_category(ocr, category)
            if amount_dec is not None:
                amount_dec = amount_dec.quantize(Decimal("0.01"))
            remark_flags = _remark_flags(ocr)

            confidence = "low" if remark_flags else "high"
            if category == "UNKNOWN" or ocr == {}:
                confidence = "low"

            location_city = extract_location_city(ocr, category)

            groups.append({
                "id":           f"s{counter}",
                "category":     category,
                "date":         (
                    ocr.get("transactionDate")
                    or ocr.get("checkOutDate")
                    or ocr.get("departureDate")
                    or rec.get("date")
                ),
                "locationCity": location_city,
                "amount":       _decimal_to_str(amount_dec),
                "currency":     ocr.get("currency") or "CNY",
                "vendor":       ocr.get("vendorName") or ocr.get("hotelName") or rec.get("merchant") or "—",
                "confidence":   confidence,
                "match_type":   "none",
                "remark_flags": remark_flags,
                "primary_pdf":  _rel_pdf(batch_dir, rec.get("path")),
                "paired_pdf":   None,
                "paired_kind":  None,
                "ocr_primary":  dict(ocr),
                "ocr_paired":   None,
            })
    return groups


def _orphans(
    matching_result: Dict[str, Any],
    batch_dir: str,
) -> List[Dict[str, Any]]:
    """Records that *expected* a pair but didn't get one.

    Schema:
        category:            original category label (HOTEL_INVOICE etc.)
        expected_pair_kind:  what we were looking for ("水单" / "行程单" / "发票")
        primary_pdf:         batch-relative path
        ocr_primary:         full OCR dict (copy so payload can't alias)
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
            "ocr_primary":        dict(ocr),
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
        ocr = rec.get("ocr") or {}
        out.append({
            "primary_pdf": _rel_pdf(batch_dir, rec.get("path")),
            "reason":      reason,
            "ocr_primary": dict(ocr),
        })
    return out


def _summary(aggregation: Dict[str, Any]) -> Dict[str, Any]:
    """Materialize summary block from the aggregation dict.

    Decimals become strings for JSON stability. voucher_count already
    excludes UNPARSED per build_aggregation's contract. build_aggregation
    quantizes subtotals, grand_total, and low_conf.amount to 2 dp, so
    _decimal_to_str (str()) emits canonical "1000.00" form directly.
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
    """Write a schema v1.1 expense_data.json to ``path``.

    All arguments are keyword-only to preserve call-site readability at
    the two wiring points in download-invoices.py. Atomic write via
    tempfile.mkstemp → os.replace in the target directory (same FS).
    """
    import datetime
    if generated_at is None:
        generated_at = datetime.datetime.now().astimezone().isoformat()

    groups = _hotel_groups(matching_result, batch_dir)
    groups.extend(_ridehailing_groups(matching_result, batch_dir))
    groups.extend(_single_doc_groups(matching_result, batch_dir))
    # Orphans, unparsed, summary: added in Tasks 5-6.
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
        "summary":        _summary(aggregation),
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
