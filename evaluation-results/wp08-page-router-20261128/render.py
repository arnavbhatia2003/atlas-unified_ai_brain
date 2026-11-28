"""Render PDF pages to PNG for labelling (offline). Usage: render.py <pdf> <pages> <outdir> [dpi]"""
import sys
from pathlib import Path
import pypdfium2 as pdfium

pdf = pdfium.PdfDocument(sys.argv[1])
out = Path(sys.argv[3])
out.mkdir(parents=True, exist_ok=True)
dpi = int(sys.argv[4]) if len(sys.argv) > 4 else 100
for p in [int(x) for x in sys.argv[2].split(",")]:
    image = pdf[p - 1].render(scale=dpi / 72).to_pil().convert("RGB")
    image.save(out / f"{Path(sys.argv[1]).stem[:12]}-p{p}.png")
    print(p, image.size)
