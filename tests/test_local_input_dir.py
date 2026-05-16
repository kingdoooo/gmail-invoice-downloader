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


    def test_suffix_does_not_collide_with_existing_name(self, cli_module, tmp_path):
        """Generated _1 suffix must not overwrite an original file named _1."""
        src = tmp_path / "src"
        dst = tmp_path / "dst"
        dst.mkdir()
        (src / "a").mkdir(parents=True)
        (src / "b").mkdir(parents=True)
        (src / "a" / "report.pdf").write_bytes(b"%PDF-a")
        (src / "b" / "report.pdf").write_bytes(b"%PDF-b")
        (src / "report_1.pdf").write_bytes(b"%PDF-orig1")

        paths = sorted([
            str(src / "a" / "report.pdf"),
            str(src / "b" / "report.pdf"),
            str(src / "report_1.pdf"),
        ])
        mapping = cli_module._copy_pdfs_flat(paths, str(src), str(dst))
        dest_names = sorted(m["dest_basename"] for m in mapping)
        # All three files get distinct names; report_1.pdf is NOT overwritten
        assert len(dest_names) == 3
        assert len(set(dest_names)) == 3
        # All files exist on disk
        for m in mapping:
            assert os.path.isfile(m["dest_path"])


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
        # Also patch the name in the CLI module (from-import binds a local ref)
        monkeypatch.setattr("download_invoices_cli.analyze_pdf_batch", fake_analyze)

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
        # PDFs were copied (rename_by_ocr may rename them, so check count)
        pdf_dir = out / "pdfs"
        assert pdf_dir.exists()
        pdfs_in_output = list(pdf_dir.glob("*.pdf"))
        assert len(pdfs_in_output) == 2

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
        pdf_dir = out / "pdfs"
        assert pdf_dir.exists()
        pdfs_in_output = list(pdf_dir.glob("*.pdf"))
        assert len(pdfs_in_output) == 1


class TestGmailModeReportRegression:
    """Ensure adding mode kwarg to write_report_md doesn't break Gmail output."""

    def test_gmail_mode_header_unchanged(self, cli_module, tmp_path):
        """Default mode='gmail' produces identical header to pre-change behavior."""
        report_path = str(tmp_path / "report.md")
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


class TestOpenClawSummaryLocalMode:
    """Direct tests for print_openclaw_summary with mode='local'."""

    @staticmethod
    def _capture(**kwargs):
        from postprocess import print_openclaw_summary
        sink = []
        kwargs.setdefault("writer", lambda s: sink.append(s))
        print_openclaw_summary(**kwargs)
        return sink

    @staticmethod
    def _default_paths(tmp_path):
        return {
            "output_dir": str(tmp_path),
            "zip_path": str(tmp_path / "package.zip"),
            "csv_path": str(tmp_path / "发票汇总.csv"),
            "md_path": str(tmp_path / "下载报告.md"),
            "log_path": str(tmp_path / "run.log"),
        }

    def test_local_mode_title(self, cli_module, tmp_path):
        """Non-empty local summary uses '本地发票处理简报' title."""
        from postprocess import do_all_matching, build_aggregation
        rec = {
            "path": "/tmp/test.pdf", "valid": True, "category": "MEAL",
            "ocr": {"transactionDate": "2026-03-15", "transactionAmount": 50.0,
                    "vendorName": "TestCafe", "currency": "CNY"},
        }
        matching = do_all_matching([rec])
        agg = build_aggregation(matching, [rec])
        lines = self._capture(
            aggregation=agg, **self._default_paths(tmp_path),
            missing_status="stop", date_range=("?", "?"),
            mode="local", input_dir_path="/tmp/invoices",
        )
        text = "\n".join(lines)
        assert "本地发票处理简报" in text
        assert "发票下载简报" not in text

    def test_local_mode_empty_result(self, cli_module, tmp_path):
        """Empty local result shows input dir, not date range."""
        from postprocess import do_all_matching, build_aggregation
        matching = do_all_matching([])
        agg = build_aggregation(matching, [])
        lines = self._capture(
            aggregation=agg, **self._default_paths(tmp_path),
            missing_status="stop", date_range=("?", "?"),
            mode="local", input_dir_path="/tmp/invoices",
        )
        text = "\n".join(lines)
        assert "未识别到有效凭证" in text
        assert "/tmp/invoices" in text
        assert "日期范围" not in text

    def test_local_mode_suppresses_supplemental(self, cli_module, tmp_path):
        """Local mode does NOT suggest --supplemental command."""
        from postprocess import do_all_matching, build_aggregation
        rec = {
            "path": "/tmp/test.pdf", "valid": True, "category": "MEAL",
            "ocr": {"transactionDate": "2026-03-15", "transactionAmount": 50.0,
                    "vendorName": "TestCafe", "currency": "CNY"},
        }
        matching = do_all_matching([rec])
        agg = build_aggregation(matching, [rec])
        lines = self._capture(
            aggregation=agg, **self._default_paths(tmp_path),
            missing_status="run_supplemental", date_range=("?", "?"),
            mode="local", input_dir_path="/tmp/invoices",
        )
        text = "\n".join(lines)
        assert "--supplemental" not in text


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
