"""Bounded-batch parser for CSV, XLSX, and JSON supplier files."""
from __future__ import annotations

import csv
import io
import json
from typing import BinaryIO, Iterator

from openpyxl import load_workbook


class FileParseError(Exception):
    """Unrecoverable file-level structural or encoding error."""


def _ext(filename: str) -> str:
    return "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""


def _validate_headers(headers: list[str]) -> list[str]:
    cleaned = [h.strip() for h in headers]
    if not cleaned or all(h == "" for h in cleaned):
        raise FileParseError("File contains an empty header row.")
    if any(h == "" for h in cleaned):
        raise FileParseError("File contains a blank column header.")
    if len(set(cleaned)) != len(cleaned):
        raise FileParseError("File contains duplicate column headers.")
    return cleaned


def _iter_csv_rows(data: bytes) -> Iterator[tuple[int, dict]]:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise FileParseError("File is not valid UTF-8 text.") from exc

    reader = csv.reader(io.StringIO(text))
    try:
        raw_headers = next(reader)
    except StopIteration as exc:
        raise FileParseError("CSV file has no header row.") from exc

    headers = _validate_headers(raw_headers)
    for idx, values in enumerate(reader, start=1):
        if not values or all(v.strip() == "" for v in values):
            continue
        row = {
            headers[i]: (values[i] if i < len(values) else "")
            for i in range(len(headers))
        }
        yield idx, row


def _iter_xlsx_rows(data: bytes) -> Iterator[tuple[int, dict]]:
    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as exc:
        raise FileParseError("Unable to open XLSX workbook.") from exc

    try:
        ws = wb.active
        if ws is None:
            raise FileParseError("XLSX workbook has no active sheet.")
        rows_iter = ws.iter_rows(values_only=True)
        try:
            raw_headers = [str(c) if c is not None else "" for c in next(rows_iter)]
        except StopIteration as exc:
            raise FileParseError("XLSX sheet has no header row.") from exc

        headers = _validate_headers(raw_headers)
        for idx, values in enumerate(rows_iter, start=1):
            if not values or all(v is None or str(v).strip() == "" for v in values):
                continue
            row = {
                headers[i]: (values[i] if i < len(values) else None)
                for i in range(len(headers))
            }
            yield idx, row
    finally:
        wb.close()


def _iter_json_rows(data: bytes) -> Iterator[tuple[int, dict]]:
    try:
        text = data.decode("utf-8-sig").strip()
    except UnicodeDecodeError as exc:
        raise FileParseError("JSON file is not valid UTF-8 text.") from exc

    if not text:
        raise FileParseError("JSON file is empty.")

    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        # Try NDJSON (one JSON object per line)
        rows = []
        for line_no, line in enumerate(text.splitlines(), start=1):
            stripped = line.strip()
            if not stripped:
                continue
            try:
                obj = json.loads(stripped)
            except json.JSONDecodeError as exc:
                raise FileParseError(f"Invalid JSON on line {line_no}.") from exc
            if not isinstance(obj, dict):
                raise FileParseError(f"Line {line_no} must be a JSON object.")
            rows.append((line_no, obj))
        if not rows:
            raise FileParseError("JSON file contains no records.")
        for item in rows:
            yield item
        return

    if not isinstance(parsed, list):
        raise FileParseError("JSON root must be an array of objects or NDJSON.")
    for idx, item in enumerate(parsed, start=1):
        if not isinstance(item, dict):
            raise FileParseError(f"Record {idx} must be a JSON object.")
        yield idx, item


def read_batches(
    data: bytes,
    filename: str,
    batch_size: int = 500,
) -> Iterator[list[tuple[int, dict]]]:
    """Yield bounded batches of (row_number, raw_dict) from CSV, XLSX, or JSON."""
    ext = _ext(filename)
    if ext == ".csv":
        row_iter = _iter_csv_rows(data)
    elif ext == ".xlsx":
        row_iter = _iter_xlsx_rows(data)
    elif ext == ".json":
        row_iter = _iter_json_rows(data)
    else:
        raise FileParseError(f"Unsupported file extension: '{ext}'.")

    batch: list[tuple[int, dict]] = []
    for item in row_iter:
        batch.append(item)
        if len(batch) >= batch_size:
            yield batch
            batch = []
    if batch:
        yield batch


def read_csv_stream(stream: BinaryIO, batch_size: int = 500) -> Iterator[list[tuple[int, dict]]]:
    """Stream CSV rows in bounded chunks without decoding the entire file into a single string."""
    wrapper = io.TextIOWrapper(stream, encoding="utf-8-sig", errors="strict")
    try:
        reader = csv.reader(wrapper)
        try:
            raw_headers = next(reader)
        except StopIteration as exc:
            raise FileParseError("CSV file has no header row.") from exc
        except UnicodeDecodeError as exc:
            raise FileParseError("File is not valid UTF-8 text.") from exc

        headers = _validate_headers(raw_headers)
        batch: list[tuple[int, dict]] = []
        for idx, values in enumerate(reader, start=1):
            if not values or all(v.strip() == "" for v in values):
                continue
            row = {headers[i]: (values[i] if i < len(values) else "") for i in range(len(headers))}
            batch.append((idx, row))
            if len(batch) >= batch_size:
                yield batch
                batch = []
        if batch:
            yield batch
    finally:
        wrapper.detach()


def _iter_xlsx_stream(stream: BinaryIO) -> Iterator[tuple[int, dict]]:
    try:
        wb = load_workbook(stream, read_only=True, data_only=True)
    except Exception as exc:
        raise FileParseError("Unable to open XLSX workbook.") from exc

    try:
        ws = wb.active
        if ws is None:
            raise FileParseError("XLSX workbook has no active sheet.")
        rows_iter = ws.iter_rows(values_only=True)
        try:
            raw_headers = [str(c) if c is not None else "" for c in next(rows_iter)]
        except StopIteration as exc:
            raise FileParseError("XLSX sheet has no header row.") from exc

        headers = _validate_headers(raw_headers)
        for idx, values in enumerate(rows_iter, start=1):
            if not values or all(v is None or str(v).strip() == "" for v in values):
                continue
            row = {
                headers[i]: (values[i] if i < len(values) else None)
                for i in range(len(headers))
            }
            yield idx, row
    finally:
        wb.close()


def _iter_json_stream(stream: BinaryIO) -> Iterator[tuple[int, dict]]:
    wrapper = io.TextIOWrapper(stream, encoding="utf-8-sig", errors="strict")
    try:
        first_non_ws = ""
        while True:
            ch = wrapper.read(1)
            if not ch:
                break
            if not ch.isspace():
                first_non_ws = ch
                break
        if not first_non_ws:
            raise FileParseError("JSON file is empty.")

        wrapper.seek(0)
        if first_non_ws == "[":
            try:
                parsed = json.load(wrapper)
            except json.JSONDecodeError as exc:
                raise FileParseError("Invalid JSON array.") from exc
            if not isinstance(parsed, list):
                raise FileParseError("JSON root must be an array of objects or NDJSON.")
            for idx, item in enumerate(parsed, start=1):
                if not isinstance(item, dict):
                    raise FileParseError(f"Record {idx} must be a JSON object.")
                yield idx, item
            return

        # Stream NDJSON line by line
        count = 0
        for line_no, line in enumerate(wrapper, start=1):
            stripped = line.strip()
            if not stripped:
                continue
            try:
                obj = json.loads(stripped)
            except json.JSONDecodeError as exc:
                raise FileParseError(f"Invalid JSON on line {line_no}.") from exc
            if not isinstance(obj, dict):
                raise FileParseError(f"Line {line_no} must be a JSON object.")
            count += 1
            yield line_no, obj
        if count == 0:
            raise FileParseError("JSON file contains no records.")
    except UnicodeDecodeError as exc:
        raise FileParseError("JSON file is not valid UTF-8 text.") from exc
    finally:
        wrapper.detach()


def read_stream_batches(
    stream: BinaryIO,
    filename: str,
    batch_size: int = 500,
) -> Iterator[list[tuple[int, dict]]]:
    """Yield bounded batches of (row_number, raw_dict) from a seekable BinaryIO stream."""
    stream.seek(0)
    ext = _ext(filename)
    if ext == ".csv":
        yield from read_csv_stream(stream, batch_size=batch_size)
        return
    if ext == ".xlsx":
        row_iter = _iter_xlsx_stream(stream)
    elif ext == ".json":
        row_iter = _iter_json_stream(stream)
    else:
        raise FileParseError(f"Unsupported file extension: '{ext}'.")

    batch: list[tuple[int, dict]] = []
    for item in row_iter:
        batch.append(item)
        if len(batch) >= batch_size:
            yield batch
            batch = []
    if batch:
        yield batch
