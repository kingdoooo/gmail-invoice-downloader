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
