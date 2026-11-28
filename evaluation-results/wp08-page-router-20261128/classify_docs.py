"""Run the app's page classifier over whole PDFs (offline). Usage: classify_docs.py <pdf>..."""
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
import pypdfium2 as pdfium  # noqa: E402
from app.services.documents import classify_page, page_signals  # noqa: E402


def classes(path):
    pdf = pdfium.PdfDocument(path)
    out = {}
    for n in range(len(pdf)):
        page = pdf[n]
        tp = page.get_textpage()
        text = (tp.get_text_range() or "").strip()
        tp.close()
        s = page_signals(page, text)
        out[n + 1] = (classify_page(s), s)
        page.close()
    return out


if __name__ == "__main__":
    for path in sys.argv[1:]:
        groups = defaultdict(list)
        for n, (c, _) in classes(path).items():
            groups[c].append(n)
        print(Path(path).name, {c: (len(v), v[:15]) for c, v in groups.items()})
