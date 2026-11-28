"""Dump raw pypdfium2 page signals for the candidate source PDFs (offline). Usage: signals.py <pdf> [pages]"""
import json, re, sys
import pypdfium2 as pdfium
import pypdfium2.raw as raw

BAD = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ue000-\uf8ff\ufffd\ufffe]")


def signals(page):
    width, height = page.get_size()
    area = max(width * height, 1.0)
    out = {"images": 0, "paths": 0, "text_objs": 0, "invisible": 0, "coverage": 0.0, "img_turn": 0, "rotation": page.get_rotation()}
    for obj in page.get_objects(max_depth=2):
        if obj.type == raw.FPDF_PAGEOBJ_IMAGE:
            out["images"] += 1
            left, bottom, right, top = obj.get_bounds()
            out["coverage"] = max(out["coverage"], round(min(1.0, (right - left) * (top - bottom) / area), 3))
            m = obj.get_matrix()
            if abs(m.b) > abs(m.a):
                out["img_turn"] += 1
        elif obj.type == raw.FPDF_PAGEOBJ_PATH:
            out["paths"] += 1
        elif obj.type == raw.FPDF_PAGEOBJ_TEXT:
            out["text_objs"] += 1
            if raw.FPDFTextObj_GetTextRenderMode(obj.raw) == raw.FPDF_TEXTRENDERMODE_INVISIBLE:
                out["invisible"] += 1
    tp = page.get_textpage()
    text = tp.get_text_range() or ""
    n = tp.count_chars()
    angles = [round(raw.FPDFText_GetCharAngle(tp.raw, i), 2) for i in range(0, n, max(1, n // 50))]
    tp.close()
    out.update(chars=len(text.strip()), bad=len(BAD.findall(text)), digits=sum(c.isdigit() for c in text),
               words=len(text.split()), angle_mode=max(set(angles), key=angles.count) if angles else None, sample=" ".join(text.split())[:80])
    return out


if __name__ == "__main__":
    pdf = pdfium.PdfDocument(sys.argv[1])
    pages = [int(p) for p in sys.argv[2].split(",")] if len(sys.argv) > 2 else range(1, len(pdf) + 1)
    for p in pages:
        print(p, json.dumps(signals(pdf[p - 1]), ensure_ascii=True))
