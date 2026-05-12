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
        # (Assignment, not setdefault — core.matching currently writes the
        # pre-Task-8 "remark" value, so setdefault would be a no-op.)
        for pair in matching["hotel"]["matched"]:
            pair["match_type"] = "P1 (remark)"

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
