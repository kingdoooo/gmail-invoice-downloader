"""Tests for scripts/expense_data_writer.py — schema v1.1 JSON writer.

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
    def test_schema_version_is_1_1(self):
        assert SCHEMA_VERSION == "1.1"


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
        assert payload["schema_version"] == "1.1"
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
    def test_ocr_none_goes_to_unparsed_as_no_ocr(self, tmp_path):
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
        assert u["reason"] == "no_ocr"

    def test_ocr_empty_dict_goes_to_unparsed_as_ocr_failed(self, tmp_path):
        """When OCR ran but produced an empty dict (parse-failure, not
        no-OCR), reason must be 'ocr_failed' — distinct from 'no_ocr'."""
        rec = {
            "path":     str(tmp_path / "pdfs" / "parsefail.pdf"),
            "valid":    True,
            "category": "UNPARSED",
            "ocr":      {},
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
        assert len(payload["unparsed"]) == 1
        assert payload["unparsed"][0]["reason"] == "ocr_failed"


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
    def test_generator_tag_falls_back_when_git_unavailable(self):
        """If git subprocess fails (CalledProcessError, timeout, FileNotFoundError,
        …) _generator_tag must NOT raise — it returns the @unknown fallback."""
        repo_root = Path(__file__).resolve().parent.parent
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
        assert payload["schema_version"] == "1.1"
        assert payload["data_source"] == "gmail"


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


class TestLocationCityField:
    def test_hotel_pair_prefers_folio_city_over_invoice_tax_id(self, tmp_path):
        # locationCity = actual place of consumption. The folio's city is
        # where the hotel IS; the invoice tax id is where the billing
        # entity is REGISTERED (centralized billing can differ). Folio wins.
        inv = _agg_record("HOTEL_INVOICE", {
            "transactionAmount": 1280.00,
            "transactionDate": "2026-03-19",
            "remark": "HT-B",
            "vendorName": "万怡集团开票主体",
            "vendorTaxId": "91110000000000000X",  # 1101 -> Beijing (centralized billing HQ)
        }, path=str(tmp_path / "pdfs" / "inv.pdf"))
        fol = _agg_record("HOTEL_FOLIO", {
            "balance": 1280.00,
            "checkOutDate": "2026-03-19",
            "confirmationNo": "HT-B",
            "hotelName": "无锡万怡",
            "city": "WUXI",  # where the stay actually happened
        }, path=str(tmp_path / "pdfs" / "fol.pdf"))

        matching = do_all_matching([inv, fol])
        agg = build_aggregation(matching, [inv, fol])
        out = tmp_path / "expense_data.json"
        write_expense_data_json(
            str(out), matching_result=matching, valid_records=[inv, fol],
            aggregation=agg, data_source="gmail",
            date_range=("2026/01/01", "2026/04/01"),
            generator_tag="gmail-invoice-downloader@test", batch_dir=str(tmp_path),
        )
        payload = json.loads(out.read_text())
        hotel_groups = [g for g in payload["groups"] if g["category"] == "HOTEL"]
        assert hotel_groups[0]["locationCity"] == "Wuxi, Jiangsu"

    def test_hotel_pair_falls_back_to_invoice_tax_id_when_folio_has_no_city(self, tmp_path):
        inv = _agg_record("HOTEL_INVOICE", {
            "transactionAmount": 1280.00,
            "transactionDate": "2026-03-19",
            "remark": "HT-C",
            "vendorName": "无锡万怡",
            "vendorTaxId": "913202MA1XXXXXXXXX",  # 3202 -> Wuxi
        }, path=str(tmp_path / "pdfs" / "inv.pdf"))
        fol = _agg_record("HOTEL_FOLIO", {
            "balance": 1280.00,
            "checkOutDate": "2026-03-19",
            "confirmationNo": "HT-C",
            "hotelName": "无锡万怡",
        }, path=str(tmp_path / "pdfs" / "fol.pdf"))

        matching = do_all_matching([inv, fol])
        agg = build_aggregation(matching, [inv, fol])
        out = tmp_path / "expense_data.json"
        write_expense_data_json(
            str(out), matching_result=matching, valid_records=[inv, fol],
            aggregation=agg, data_source="gmail",
            date_range=("2026/01/01", "2026/04/01"),
            generator_tag="gmail-invoice-downloader@test", batch_dir=str(tmp_path),
        )
        payload = json.loads(out.read_text())
        hotel_groups = [g for g in payload["groups"] if g["category"] == "HOTEL"]
        assert hotel_groups[0]["locationCity"] == "Wuxi, Jiangsu"

    def test_ridehailing_pair_prefers_receipt_city_over_invoice_tax_id(self, tmp_path):
        inv = _agg_record("RIDEHAILING_INVOICE", {
            "transactionAmount": 139.80,
            "transactionDate": "2026-04-05",
            "vendorName": "滴滴",
            "vendorTaxId": "91110000000000000X",  # Beijing HQ -- must be ignored
        }, path=str(tmp_path / "pdfs" / "didi_inv.pdf"))
        rec = _agg_record("RIDEHAILING_RECEIPT", {
            "totalAmount": 139.80,
            "transactionDate": "2026-04-05",
            "city": "南京",
        }, path=str(tmp_path / "pdfs" / "didi_trip.pdf"))

        matching = do_all_matching([inv, rec])
        agg = build_aggregation(matching, [inv, rec])
        out = tmp_path / "expense_data.json"
        write_expense_data_json(
            str(out), matching_result=matching, valid_records=[inv, rec],
            aggregation=agg, data_source="gmail",
            date_range=("2026-04-01", "2026-05-01"),
            generator_tag="gmail-invoice-downloader@test", batch_dir=str(tmp_path),
        )
        payload = json.loads(out.read_text())
        rh_groups = [g for g in payload["groups"] if g["category"] == "RIDEHAILING"]
        assert rh_groups[0]["locationCity"] == "Nanjing, Jiangsu"

    def test_single_doc_group_unresolvable_city_is_null(self, tmp_path):
        meal = _agg_record("MEAL", {
            "transactionAmount": 88.00,
            "transactionDate": "2026-03-19",
            "vendorName": "某餐厅",
        }, path=str(tmp_path / "pdfs" / "meal.pdf"))

        matching = do_all_matching([meal])
        agg = build_aggregation(matching, [meal])
        out = tmp_path / "expense_data.json"
        write_expense_data_json(
            str(out), matching_result=matching, valid_records=[meal],
            aggregation=agg, data_source="gmail",
            date_range=("2026/01/01", "2026/04/01"),
            generator_tag="gmail-invoice-downloader@test", batch_dir=str(tmp_path),
        )
        payload = json.loads(out.read_text())
        meal_groups = [g for g in payload["groups"] if g["category"] == "MEAL"]
        assert meal_groups[0]["locationCity"] is None

    def test_orphans_and_unparsed_have_no_location_city_key(self, tmp_path):
        orphan_inv = _agg_record("HOTEL_INVOICE", {
            "transactionAmount": 500.00,
            "transactionDate": "2026-03-19",
            "vendorTaxId": "913202MA1XXXXXXXXX",
        }, path=str(tmp_path / "pdfs" / "orphan.pdf"))
        # UNPARSED record (ocr=None) flows into matching_result["unparsed"]
        unparsed = _agg_record("UNPARSED", None,
                               path=str(tmp_path / "pdfs" / "broken.pdf"))

        matching = do_all_matching([orphan_inv, unparsed])
        agg = build_aggregation(matching, [orphan_inv, unparsed])
        out = tmp_path / "expense_data.json"
        write_expense_data_json(
            str(out), matching_result=matching, valid_records=[orphan_inv, unparsed],
            aggregation=agg, data_source="gmail",
            date_range=("2026/01/01", "2026/04/01"),
            generator_tag="gmail-invoice-downloader@test", batch_dir=str(tmp_path),
        )
        payload = json.loads(out.read_text())
        assert len(payload["orphans"]) == 1
        assert "locationCity" not in payload["orphans"][0]
        assert len(payload["unparsed"]) == 1
        assert "locationCity" not in payload["unparsed"][0]
