import io
import json

import pytest

from app.services.record_import import parse_record_file


def test_csv_preserves_identifiers_quotes_and_newlines():
    rows = parse_record_file("register.csv", b'\xef\xbb\xbfrecord_id,serial_number,description\r\n001,00042,"Pump, level 2\nInstalled"\r\n')
    assert rows == [{"record_id": "001", "serial_number": "00042", "description": "Pump, level 2\nInstalled"}]


@pytest.mark.parametrize("data", [b"record_id,record_id\na,b", b"record_id,name\na,b,c", b"record_id,name\n,x", b"record_id\na\na"])
def test_bad_csv_is_rejected(data):
    with pytest.raises(ValueError):
        parse_record_file("bad.csv", data)


def test_json_system_map_and_duplicate_ids():
    assert parse_record_file("a.json", b'{"records":[{"record_id":"r1","count":3}]}')[0]["count"] == 3
    with pytest.raises(ValueError):
        parse_record_file("a.json", json.dumps([{"record_id": 1}, {"record_id": "1"}]).encode())


def test_xlsx_preserves_text_ids_and_rejects_formulas():
    from openpyxl import Workbook
    book = Workbook()
    book.active.append(["record_id", "serial_number"])
    book.active.append(["001", "00042"])
    stream = io.BytesIO(); book.save(stream)
    assert parse_record_file("a.xlsx", stream.getvalue())[0]["serial_number"] == "00042"
    book.active["B2"] = "=1+1"
    stream = io.BytesIO(); book.save(stream)
    with pytest.raises(ValueError, match="Formula"):
        parse_record_file("a.xlsx", stream.getvalue())
    book.close()


@pytest.mark.parametrize("name,data", [("a.csv", b""), ("a.csv", b"\xff"), ("a.xls", b"old"), ("a.xlsx", b"not a workbook")])
def test_invalid_files_fail_clearly(name, data):
    with pytest.raises(ValueError):
        parse_record_file(name, data)
