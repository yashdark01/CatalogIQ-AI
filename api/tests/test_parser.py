"""Unit tests for bounded-batch CSV, XLSX, and JSON parser."""
from __future__ import annotations

import io
import json

import pytest
from openpyxl import Workbook

from app.services.parser import FileParseError, read_batches


def test_csv_batches_and_bom():
    raw = "\ufeffsupplier_sku,title,price\nSKU1,Widget A,10.50\nSKU2,Widget B,20.00\nSKU3,Widget C,30.00\n".encode("utf-8")
    batches = list(read_batches(raw, "products.csv", batch_size=2))
    assert len(batches) == 2
    assert len(batches[0]) == 2
    assert len(batches[1]) == 1
    assert batches[0][0] == (1, {"supplier_sku": "SKU1", "title": "Widget A", "price": "10.50"})


def test_csv_duplicate_headers_rejected():
    raw = b"title,title\nA,B\n"
    with pytest.raises(FileParseError, match="duplicate"):
        list(read_batches(raw, "dup.csv"))


def test_xlsx_parsing():
    wb = Workbook()
    ws = wb.active
    ws.append(["supplier_sku", "title", "brand", "price", "currency"])
    ws.append(["00123", "Smart Kettle", "Acme", 49.99, "USD"])
    buf = io.BytesIO()
    wb.save(buf)

    batches = list(read_batches(buf.getvalue(), "catalogue.xlsx"))
    assert len(batches) == 1
    row_num, row = batches[0][0]
    assert row_num == 1
    assert row["supplier_sku"] == "00123"
    assert row["title"] == "Smart Kettle"


def test_json_array_and_ndjson():
    arr = json.dumps([{"supplier_sku": "A1", "title": "Item 1"}]).encode()
    batches = list(read_batches(arr, "items.json"))
    assert batches[0][0] == (1, {"supplier_sku": "A1", "title": "Item 1"})

    ndjson = b'{"supplier_sku": "B1", "title": "Item 2"}\n{"supplier_sku": "B2", "title": "Item 3"}\n'
    batches2 = list(read_batches(ndjson, "items.json"))
    assert len(batches2[0]) == 2
