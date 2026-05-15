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
