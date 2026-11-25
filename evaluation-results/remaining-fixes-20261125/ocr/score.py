"""Part 3: score page-2 form transcriptions (JSON) and page-3 text against gold-p2p3.json. No model call.
Field accuracy: exact match after normalisation (case, spaces, dots in times, '.05' == '0.05', trace == T).
Character accuracy: mean over fields of max(0, 1 - Levenshtein(pred, gold) / len(gold)) on normalised strings.
Usage: score.py <probe.json> [...]   (prints one JSON line per file and writes <probe>.score.json)"""
import json, re, sys
from pathlib import Path
GOLD = json.loads((Path(__file__).parent / "gold-p2p3.json").read_text(encoding="utf-8"))


def norm(value):
    text = str(value if value is not None else "").strip().lower().replace("°f", "").replace("°", "")
    text = re.sub(r"[\s.:]+(?=[ap]\.?m?\.?$)", "", text)  # "6 P.M." -> "6pm"
    text = re.sub(r"(?<=\d)[\s.]*([ap])\.?m?\.?$", r"\1", text)  # 6pm / 6 p.m. / 6P -> 6p
    text = text.replace("trace", "t").replace("\u2212", "-").replace("\u2013", "-")
    try:
        return format(float(text), "g")
    except ValueError:
        return re.sub(r"[\s.,;:'\"-]+", " ", text).strip()


def lev(a, b):
    row = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        prev, row[0] = row[0], i
        for j, cb in enumerate(b, 1):
            prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + (ca != cb))
    return row[-1]


def char_acc(pred, gold):
    return max(0.0, 1 - lev(pred, gold) / max(1, len(gold)))


def parse_json(text):
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    start, end = text.find("{"), text.rfind("}")
    return json.loads(text[start:end + 1])


def fields_p2(data):
    rows = {}
    for row in data.get("rows", []) or []:
        try:
            rows.setdefault(int(re.sub(r"\D", "", str(row.get("date"))) or 0), row)
        except ValueError:
            pass
    gold, out = GOLD["p2"], []
    for key, value in gold["header"].items():
        out.append((f"header.{key}", (data.get("header") or {}).get(key), value))
    for date, cells in gold["rows"].items():
        for key, value in cells.items():
            out.append((f"row{date}.{key}", (rows.get(int(date)) or {}).get(key), value))
    for column, dates in gold["x_marks"].items():
        marked = sorted(d for d, r in rows.items() if any(column.split()[0] in str(x).lower() for x in r.get("x_marks") or []))
        out.append((f"x.{column}", ",".join(map(str, marked)), ",".join(map(str, dates))))
    remarks = " ".join(map(str, data.get("remarks") or []))
    for i, value in enumerate(gold["remarks"]):
        # remarks are scored by containment of the normalised gold line in the joined remarks
        n = norm(value)
        best = max((char_acc(norm(remarks)[k:k + len(n)], n) for k in range(max(1, len(norm(remarks)) - len(n) + 1))), default=0.0)
        out.append((f"remark{i + 1}", remarks, value, best))
    return out


def score_p2(text):
    try:
        data = parse_json(text)
    except (ValueError, json.JSONDecodeError):
        data = {}
    rows = []
    for item in fields_p2(data):
        name, pred, gold = item[:3]
        acc = item[3] if len(item) == 4 else char_acc(norm(pred), norm(gold))
        rows.append({"field": name, "pred": pred, "gold": gold, "exact": acc == 1.0, "char": round(acc, 3)})
    return {"parsed": bool(data), "fields": len(rows), "exact": sum(r["exact"] for r in rows),
            "char_accuracy": round(sum(r["char"] for r in rows) / len(rows), 3), "detail": rows}


def score_p3(text):
    flat = re.sub(r"\s+", " ", text.lower().replace("-", " "))
    rows = [{"field": k, "keywords": v, "exact": all(w in flat for w in v)} for k, v in GOLD["p3"].items()]
    return {"fields": len(rows), "exact": sum(r["exact"] for r in rows), "detail": rows}


def score_ocr_text_p2(text):
    """Plain OCR text has no row/column binding: row and X-mark fields score 0 unless bound, header and remarks
    score by the best-matching substring of the whole page text (a lenient upper bound)."""
    flat = norm(text.replace("\n", " "))
    rows = []
    for item in fields_p2({}):
        name, gold = item[0], item[2]
        if name.startswith(("header.", "remark")):
            n = norm(gold)
            acc = max((char_acc(flat[k:k + len(n)], n) for k in range(max(1, len(flat) - len(n) + 1))), default=0.0)
        else:
            acc = 0.0
        rows.append({"field": name, "gold": gold, "exact": acc == 1.0, "char": round(acc, 3)})
    return {"fields": len(rows), "exact": sum(r["exact"] for r in rows),
            "char_accuracy": round(sum(r["char"] for r in rows) / len(rows), 3), "detail": rows}


if __name__ == "__main__" and sys.argv[1] == "--docling":
    stored = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))["pages"]
    result = {"p2": score_ocr_text_p2(stored["2"]), "p3": score_p3(stored["3"])}
    Path(sys.argv[2]).with_suffix(".score.json").write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({k: {x: y for x, y in v.items() if x != "detail"} for k, v in result.items()}))
elif __name__ == "__main__":
    for name in sys.argv[1:]:
        item = json.loads(Path(name).read_text(encoding="utf-8"))
        if item.get("status") != "completed":
            result = {"status": item.get("status"), "http": item.get("http_status")}
        else:
            result = (score_p2 if item.get("page") == 2 else score_p3)(item["text"])
        Path(name).with_suffix(".score.json").write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
        print(json.dumps({"file": name, **{k: v for k, v in result.items() if k != "detail"}}))
