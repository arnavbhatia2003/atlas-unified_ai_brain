"""WP-08 page classifier on fixture pages built from raw PDF objects (offline)."""
import asyncio

from app.services import documents

TEXT = "BT /F1 10 Tf 40 740 Td (Inspection interval is 17 days at 25 C.) Tj ET "
HIDDEN = "BT 3 Tr /F1 10 Tf 40 740 Td (Scanned words in a hidden OCR layer.) Tj ET "
FULL_IMAGE = "q 612 0 0 792 0 0 cm /Im1 Do Q "
PART_IMAGE = "q 300 0 0 300 150 300 cm /Im1 Do Q "
RULES = "".join(f"40 {700 - 5 * i} m 560 {700 - 5 * i} l S " for i in range(90))


def fixture_pdf(pages):
    """pages: (content stream, extra page-dict entries). Resources hold one font and one 2x2 grey image."""
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"", b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
               b"<< /Type /XObject /Subtype /Image /Width 2 /Height 2 /ColorSpace /DeviceGray /BitsPerComponent 8 /Length 4 >>\nstream\n\x00\xff\xff\x00\nendstream"]
    kids = []
    for content, extra in pages:
        page_id = len(objects) + 1
        kids.append(f"{page_id} 0 R")
        objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] {extra} /Resources << /Font << /F1 3 0 R >> "
                       f"/XObject << /Im1 4 0 R >> >> /Contents {page_id + 1} 0 R >>".encode())
        stream = content.encode()
        objects.append(f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream")
    objects[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(pages)} >>".encode()
    data, offsets = bytearray(b"%PDF-1.4\n"), [0]
    for i, obj in enumerate(objects, 1):
        offsets.append(len(data))
        data.extend(f"{i} 0 obj\n".encode() + obj + b"\nendobj\n")
    xref = len(data)
    data.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode())
    for offset in offsets[1:]:
        data.extend(f"{offset:010} 00000 n \n".encode())
    data.extend(f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode())
    return bytes(data)


def test_each_page_class_comes_from_native_signals():
    data = fixture_pdf([("", ""), (TEXT, ""), (FULL_IMAGE, ""), (FULL_IMAGE + HIDDEN, ""), (TEXT + RULES, ""),
                        (TEXT + PART_IMAGE, ""), (FULL_IMAGE, "/Rotate 90")])
    parsed = documents._parse_pdf_textonly(data, "fixture.pdf", allow_empty=True)
    classes = parsed.raw["page_classes"]
    assert [c["class"] for c in classes] == ["blank", "native_text", "scanned", "ocr_layer", "table_heavy", "native_figures", "scanned"]
    assert [c["page"] for c in classes] == list(range(1, 8))
    assert classes[3]["invisible_text_objects"] == classes[3]["text_objects"] == 1 and classes[3]["image_coverage"] == 1.0
    assert classes[4]["paths"] == 90 and classes[5]["image_coverage"] < 0.8
    assert classes[6]["rotation"] == 90 and classes[2]["rotation"] == 0
    assert parsed.raw["blank_pages"] == [1] and parsed.raw["image_pages"] == [3, 4, 6, 7]


def test_blank_pages_are_skipped_and_reported_not_called_unreadable(monkeypatch):
    monkeypatch.setattr(documents, "_docling_enabled", lambda: False)
    monkeypatch.setenv("REMOTE_PARSER_CODESPACE", "")
    parsed = asyncio.run(documents.parse_pdf(fixture_pdf([(TEXT, ""), ("", ""), (FULL_IMAGE, "")]), "fixture.pdf"))
    assert parsed.raw["blank_pages"] == [2]
    assert parsed.raw["unreadable_pages"] == [3]
    assert "Blank page(s) skipped: 2" in parsed.raw["parse_warnings"]
    assert [c.page for c in parsed.chunks] == [1]
