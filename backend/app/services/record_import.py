"""Bounded, loss-aware import of structured asset records."""
import csv
import io
import json
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from .connectors import _coerce_records

MAX_BYTES = 5 * 1024 * 1024
MAX_ROWS = 10000


def _tabular_records(rows):
    headers = next(rows, None)
    if not headers:
        raise ValueError("The file has no header row")
    headers = [str(v).strip() if v is not None else "" for v in headers]
    if len(headers) > 128:
        raise ValueError("Import at most 128 columns")
    if any(not h for h in headers) or len(set(headers)) != len(headers):
        raise ValueError("Column names must be nonempty and unique")
    result = []
    for number, row in enumerate(rows, start=1):
        if number > MAX_ROWS:
            raise ValueError("Import at most 10000 rows per file, including blank rows")
        if all(v is None or str(v).strip() == "" for v in row):
            continue
        if len(row) != len(headers):
            raise ValueError("Every row must have the same number of columns as the header")
        result.append({h: "" if v is None else str(v) for h, v in zip(headers, row)})
        if len(result) > MAX_ROWS:
            raise ValueError("Import at most 10000 records per file")
    return result


def parse_record_file(filename: str, data: bytes) -> list[dict]:
    if not data or len(data) > MAX_BYTES:
        raise ValueError("Import a nonempty file up to 5 MB")
    suffix = Path(filename).suffix.lower()
    try:
        if suffix == ".json":
            records = _coerce_records(json.loads(data.decode("utf-8-sig")))
        elif suffix == ".csv":
            records = _tabular_records(iter(csv.reader(io.StringIO(data.decode("utf-8-sig")), strict=True)))
        elif suffix == ".xlsx":
            from openpyxl import load_workbook
            with ZipFile(io.BytesIO(data)) as archive:
                if sum(item.file_size for item in archive.infolist()) > 25 * 1024 * 1024:
                    raise ValueError("Expanded workbook exceeds 25 MB; export the required sheet as CSV")
            try:
                workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=False)
            except Exception as exc:
                raise ValueError("XLSX could not be read; use a valid workbook or export UTF-8 CSV") from exc
            try:
                if len(workbook.worksheets) != 1:
                    raise ValueError("Use a workbook with one worksheet, or export the required sheet as CSV")
                if (workbook.active.max_column or 0) > 128 or (workbook.active.max_row or 0) > MAX_ROWS + 1:
                    raise ValueError("Import at most 10000 rows and 128 columns")
                def values():
                    for row in workbook.active.iter_rows():
                        if any(c.data_type in ("f", "e") for c in row):
                            raise ValueError("Formula and error cells are not accepted; export verified values first")
                        yield [c.value for c in row]
                records = _tabular_records(iter(values()))
            except ValueError:
                raise
            except Exception as exc:
                raise ValueError("XLSX rows could not be read; export verified values as CSV") from exc
            finally:
                workbook.close()
        else:
            raise ValueError("Supported structured files: JSON, UTF-8 CSV and XLSX")
    except (UnicodeError, csv.Error, BadZipFile, KeyError, json.JSONDecodeError) as exc:
        raise ValueError("File could not be read; check its format and encoding") from exc
    if not records or len(records) > MAX_ROWS:
        raise ValueError("Import between 1 and 10000 records")
    if any(not isinstance(r.get("record_id"), (str, int)) or isinstance(r["record_id"], bool) for r in records):
        raise ValueError("record_id must be a string or integer")
    identifiers = [str(r.get("record_id", "")).strip() for r in records]
    if any(not rid for rid in identifiers) or len(set(identifiers)) != len(identifiers):
        raise ValueError("Each row needs a nonempty, unique record_id that stays stable across imports")
    return [{**r, "record_id": rid} for r, rid in zip(records, identifiers)]
