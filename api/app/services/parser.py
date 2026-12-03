"""Bounded-batch streaming parser for CSV, XLSX, and JSON/NDJSON supplier files."""
from __future__ import annotations

import csv
import io
import json
import time
import zipfile
from typing import BinaryIO, Iterator

from openpyxl import load_workbook

MAX_XLSX_ENTRIES = 200
MAX_XLSX_UNCOMPRESSED_BYTES = 50_000_000
MAX_XLSX_EXPANSION_RATIO = 100
MAX_WORKSHEET_ROWS = 100_000
MAX_WORKSHEET_COLS = 200
MAX_CELL_CHARS = 32_768
MAX_PARSE_SECONDS = 30.0


class FileParseError(Exception):
    """Unrecoverable file-level structural or encoding error."""


def _ext(filename: str) -> str:
    return "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""


def _validate_headers(headers: list[str]) -> list[str]:
    if len(headers) > MAX_WORKSHEET_COLS:
        raise FileParseError(f"Column count exceeds limit of {MAX_WORKSHEET_COLS}.")
    cleaned = [h.strip() for h in headers]
    if not cleaned or all(h == "" for h in cleaned):
        raise FileParseError("File contains an empty header row.")
    if any(h == "" for h in cleaned):
        raise FileParseError("File contains a blank column header.")
    if len(set(cleaned)) != len(cleaned):
        raise FileParseError("File contains duplicate column headers.")
    return cleaned


def _validate_magic_bytes(head: bytes, ext: str) -> None:
    if ext == ".xlsx":
        if not head.startswith(b"PK\x03\x04"):
            raise FileParseError("File content is not a valid XLSX archive.")
    elif ext in {".csv", ".json"}:
        if head.startswith((b"PK\x03\x04", b"%PDF-", b"\x7fELF", b"\x89PNG")):
            raise FileParseError(f"Binary payload does not match '{ext}' text format.")


def _validate_xlsx_archive(stream: BinaryIO) -> None:
    pos = stream.tell()
    try:
        head = stream.read(8)
        _validate_magic_bytes(head, ".xlsx")
        stream.seek(pos)
        try:
            with zipfile.ZipFile(stream, "r") as zf:
                infos = zf.infolist()
                if len(infos) > MAX_XLSX_ENTRIES:
                    raise FileParseError(
                        f"XLSX archive entry count ({len(infos)}) exceeds limit ({MAX_XLSX_ENTRIES})."
                    )
                total_uncompressed = 0
                total_compressed = 0
                for info in infos:
                    if info.flag_bits & 0x1:
                        raise FileParseError("Encrypted XLSX workbooks are not supported.")
                    total_uncompressed += int(info.file_size)
                    total_compressed += int(info.compress_size)
                    if total_uncompressed > MAX_XLSX_UNCOMPRESSED_BYTES:
                        raise FileParseError(
                            f"XLSX uncompressed size exceeds {MAX_XLSX_UNCOMPRESSED_BYTES} bytes."
                        )
                if total_compressed > 0 and (total_uncompressed / total_compressed) > MAX_XLSX_EXPANSION_RATIO:
                    raise FileParseError("XLSX archive compression expansion ratio exceeds safe limit.")
        except zipfile.BadZipFile as exc:
            raise FileParseError("Unable to open XLSX workbook.") from exc
    finally:
        stream.seek(pos)


def _check_cell_value(val):
    if isinstance(val, str) and len(val) > MAX_CELL_CHARS:
        raise FileParseError(f"Cell value exceeds maximum length of {MAX_CELL_CHARS} characters.")
    return val


def _iter_csv_rows(data: bytes) -> Iterator[tuple[int, dict]]:
    yield from (item for batch in read_csv_stream(io.BytesIO(data), batch_size=500) for item in batch)


def _iter_xlsx_rows(data: bytes) -> Iterator[tuple[int, dict]]:
    yield from _iter_xlsx_stream(io.BytesIO(data))


def _iter_json_rows(data: bytes) -> Iterator[tuple[int, dict]]:
    yield from _iter_json_stream(io.BytesIO(data))


def read_batches(
    data: bytes,
    filename: str,
    batch_size: int = 500,
) -> Iterator[list[tuple[int, dict]]]:
    """Yield bounded batches of (row_number, raw_dict) from CSV, XLSX, or JSON."""
    yield from read_stream_batches(io.BytesIO(data), filename, batch_size=batch_size)


def read_csv_stream(stream: BinaryIO, batch_size: int = 500) -> Iterator[list[tuple[int, dict]]]:
    """Stream CSV rows in bounded chunks without decoding the entire file into a single string."""
    pos = stream.tell()
    head = stream.read(8)
    _validate_magic_bytes(head, ".csv")
    stream.seek(pos)

    started = time.monotonic()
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
            if idx > MAX_WORKSHEET_ROWS:
                raise FileParseError(f"Row count exceeds limit of {MAX_WORKSHEET_ROWS}.")
            if (time.monotonic() - started) > MAX_PARSE_SECONDS:
                raise FileParseError("CSV parsing exceeded time limit.")
            if not values or all(v.strip() == "" for v in values):
                continue
            row = {
                headers[i]: _check_cell_value(values[i] if i < len(values) else "")
                for i in range(len(headers))
            }
            batch.append((idx, row))
            if len(batch) >= batch_size:
                yield batch
                batch = []
        if batch:
            yield batch
    finally:
        wrapper.detach()


def _iter_xlsx_stream(stream: BinaryIO) -> Iterator[tuple[int, dict]]:
    _validate_xlsx_archive(stream)
    started = time.monotonic()
    try:
        wb = load_workbook(stream, read_only=True, data_only=True)
    except FileParseError:
        raise
    except Exception as exc:
        raise FileParseError("Unable to open XLSX workbook.") from exc

    try:
        ws = wb.active
        if ws is None:
            raise FileParseError("XLSX workbook has no active sheet.")
        if getattr(ws, "max_row", None) and ws.max_row > MAX_WORKSHEET_ROWS + 1:
            raise FileParseError(f"XLSX row count ({ws.max_row}) exceeds limit of {MAX_WORKSHEET_ROWS}.")
        if getattr(ws, "max_column", None) and ws.max_column > MAX_WORKSHEET_COLS:
            raise FileParseError(f"XLSX column count ({ws.max_column}) exceeds limit of {MAX_WORKSHEET_COLS}.")

        rows_iter = ws.iter_rows(values_only=True)
        try:
            raw_headers = [str(c) if c is not None else "" for c in next(rows_iter)]
        except StopIteration as exc:
            raise FileParseError("XLSX sheet has no header row.") from exc

        headers = _validate_headers(raw_headers)
        for idx, values in enumerate(rows_iter, start=1):
            if idx > MAX_WORKSHEET_ROWS:
                raise FileParseError(f"XLSX row count exceeds limit of {MAX_WORKSHEET_ROWS}.")
            if (time.monotonic() - started) > MAX_PARSE_SECONDS:
                raise FileParseError("XLSX parsing exceeded time limit.")
            if not values or all(v is None or str(v).strip() == "" for v in values):
                continue
            row = {
                headers[i]: _check_cell_value(values[i] if i < len(values) else None)
                for i in range(len(headers))
            }
            yield idx, row
    finally:
        wb.close()


def _iter_json_array_stream(wrapper: io.TextIOWrapper, started: float) -> Iterator[tuple[int, dict]]:
    """Incrementally decode a JSON array of objects from a text stream with O(1-object) RAM."""
    decoder = json.JSONDecoder()
    buf = ""
    eof = False
    started_array = False
    idx = 0

    def _fill(min_chars: int = 65536) -> None:
        nonlocal buf, eof
        if eof:
            return
        chunk = wrapper.read(min_chars)
        if not chunk:
            eof = True
        else:
            buf += chunk

    while True:
        if (time.monotonic() - started) > MAX_PARSE_SECONDS:
            raise FileParseError("JSON parsing exceeded time limit.")
        buf = buf.lstrip()
        if not buf:
            _fill()
            buf = buf.lstrip()
            if not buf:
                if not started_array:
                    raise FileParseError("JSON file is empty.")
                raise FileParseError("Unexpected end of JSON array.")

        if not started_array:
            if buf[0] != "[":
                raise FileParseError("JSON root must be an array of objects or NDJSON.")
            started_array = True
            buf = buf[1:]
            continue

        if buf[0] == ",":
            buf = buf[1:]
            continue
        if buf[0] == "]":
            trailing = buf[1:].strip()
            if not trailing:
                _fill()
                trailing = buf[1:].strip()
            if trailing:
                raise FileParseError("Invalid trailing content after JSON array.")
            return

        while True:
            try:
                obj, end_pos = decoder.raw_decode(buf)
                buf = buf[end_pos:]
                break
            except json.JSONDecodeError as exc:
                if eof:
                    raise FileParseError("Invalid JSON array.") from exc
                prev_len = len(buf)
                _fill()
                if len(buf) == prev_len:
                    raise FileParseError("Invalid JSON array.") from exc

        idx += 1
        if idx > MAX_WORKSHEET_ROWS:
            raise FileParseError(f"JSON record count exceeds limit of {MAX_WORKSHEET_ROWS}.")
        if not isinstance(obj, dict):
            raise FileParseError(f"Record {idx} must be a JSON object.")
        yield idx, obj


def _iter_json_stream(stream: BinaryIO) -> Iterator[tuple[int, dict]]:
    pos = stream.tell()
    head = stream.read(8)
    _validate_magic_bytes(head, ".json")
    stream.seek(pos)

    started = time.monotonic()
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
            yield from _iter_json_array_stream(wrapper, started)
            return

        # Stream NDJSON line by line
        count = 0
        for line_no, line in enumerate(wrapper, start=1):
            if (time.monotonic() - started) > MAX_PARSE_SECONDS:
                raise FileParseError("JSON parsing exceeded time limit.")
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
            if count > MAX_WORKSHEET_ROWS:
                raise FileParseError(f"JSON record count exceeds limit of {MAX_WORKSHEET_ROWS}.")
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
