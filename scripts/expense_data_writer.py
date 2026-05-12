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
