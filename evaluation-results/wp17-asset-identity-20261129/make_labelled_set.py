"""Builds the WP-17 identity labelled set once: demo connector records plus synthetic noise.

Labels come from the generator's ground truth (which unit each record describes), written before any
resolution run. Run from the repository root: python evaluation-results/wp17-asset-identity-20261129/make_labelled_set.py
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "backend/tests/fixtures/identity/labelled_pairs.json"
demo = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in sorted((ROOT / "demo/connectors").glob("*.json"))}

# tag, serial, manufacturer, model, name, location (synthetic units)
UNITS = [
    ("P-201", "SN-KS-20817", "KSB", "Etanorm 050-032", "Cooling water pump P-201", "Line 1"),
    ("P-202", "SN-KS-20818", "KSB", "Etanorm 050-032", "Cooling water pump P-202", "Line 1"),
    ("C-301", "SN-AC-77310", "Atlas Copco", "GA 37", "Air compressor C-301", "Utility room"),
    ("C-302", "SN-AC-77301", "Atlas Copco", "GA 37", "Air compressor C-302", "Utility room"),
    ("M-410", "SN-SI-554012", "Siemens", "1LE1003", "Conveyor drive motor M-410", "Packing hall"),
    ("M-411", "SN-SI-554021", "Siemens", "1LE1003", "Conveyor drive motor M-411", "Packing hall"),
    ("HX-05", "SN-AL-9031", "Alfa Laval", "T5-MFG", "Plate heat exchanger HX-05", "Boiler house"),
    ("V-12", "SN-EM-61207", "Emerson", "Fisher ED", "Steam control valve V-12", "Boiler house"),
    ("srv-app-11", "SN-HP-5CG4410", "HPE", "ProLiant DL380", "Application server srv-app-11", "DC-West B03"),
    ("srv-app-12", "SN-HP-5CG4401", "HPE", "ProLiant DL380", "Application server srv-app-12", "DC-West B03"),
    ("fw-edge-1", "SN-FG-60F1180", "Fortinet", "FortiGate 60F", "Edge firewall fw-edge-1", "DC-West A01"),
    ("ups-2", "SN-EA-UPS9921", "Eaton", "9PX 6000", "UPS unit ups-2", "DC-West A02"),
]
systems = {
    "Plant asset register": list(demo["1-plant-asset-register"]),
    "CMMS work orders": list(demo["2-cmms-work-orders"]),
    "SCADA incident log": list(demo["3-scada-incident-log"]),
    "Network topology": list(demo["4-network-topology"]),
    "Compliance register": list(demo["5-compliance-register"]),
    "ERP fixed assets": [], "Field inspection app": [], "Spare parts catalogue": [],
}
unit_of = {}  # record key -> ground-truth unit
def add(system, record, unit):
    systems[system].append(record)
    unit_of[f"{system}:{record['record_id']}"] = unit

for system, rows in list(systems.items()):  # demo ground truth: P-101, db-prod-02, sw-core-7
    for r in rows:
        unit = {"SN-GF-4471": "P-101"}.get(r.get("serial_number"), r.get("asset_tag"))
        unit_of[f"{system}:{r['record_id']}"] = unit

for i, (tag, serial, maker, model, name, site) in enumerate(UNITS):
    add("Plant asset register", {"record_id": f"AR-{tag}", "asset_name": f"{name} — {maker} {model}", "serial_number": serial,
                                 "asset_tag": tag, "manufacturer": maker, "model": model, "location": site}, tag)
    # Renamed fields in a second system.
    add("ERP fixed assets", {"record_id": f"FA-{1000 + i}", "Equipment No.": tag, "Serial No.": serial, "Description": name,
                             "Model No.": model, "Site": site}, tag)
for tag, text in [("P-201", "Replaced impeller wear ring on cooling water pump P-201"), ("P-202", "Re-packed gland on cooling water pump P-202"),
                  ("C-301", "Changed oil separator on air compressor C-301"), ("C-302", "Replaced inlet filter on air compressor C-302"),
                  ("M-410", "Greased bearings on conveyor drive motor M-410"), ("HX-05", "Cleaned plates on heat exchanger HX-05"),
                  ("srv-app-11", "Applied firmware update to application server srv-app-11"), ("fw-edge-1", "Renewed firewall licence on fw-edge-1")]:
    add("CMMS work orders", {"record_id": f"WO-2{len(systems['CMMS work orders']):03d}", "asset_tag": tag, "description": text,
                             "status": "completed", "date": "2026-08-14"}, tag)
for tag, serial, text in [("P-201", "SN-KS-20817", "High discharge pressure alarm on the cooling water pump"),
                          ("M-411", "SN-SI-554021", "Motor winding temperature high on the conveyor drive"),
                          ("V-12", "SN-EM-61207", "Valve position deviation on the steam control valve"),
                          ("ups-2", "SN-EA-UPS9921", "UPS on battery for 4 minutes after a mains dip")]:
    add("SCADA incident log", {"record_id": f"INC-{len(systems['SCADA incident log']) + 1}", "serial_number": serial,
                               "description": text, "date": "2026-08-20"}, tag)
# Field app: separator variants of real serials (same unit), near-collision serials of other units, and typo serials with a tag.
for tag, serial in [("C-301", "SNAC77310"), ("M-410", "SN SI 554012"), ("HX-05", "sn-al-9031"), ("fw-edge-1", "SN/FG/60F1180")]:
    add("Field inspection app", {"record_id": f"FI-{len(systems['Field inspection app']) + 1}", "serial": serial,
                                 "note": f"Inspection of {dict((u[0], u[4]) for u in UNITS)[tag].lower()}"}, tag)
for unit, serial, text in [("HX-06", "SN-AL-9013", "Inspection of plate heat exchanger"), ("V-13", "SN-EM-61270", "Inspection of steam control valve"),
                           ("srv-app-13", "SN-HP-5CG4411", "Inspection of application server"), ("ups-3", "SN-EA-UPS9912", "Inspection of UPS unit")]:
    add("Field inspection app", {"record_id": f"FI-{len(systems['Field inspection app']) + 1}", "serial": serial, "note": text}, unit)
for tag, serial in [("P-202", "SN-KS-20881"), ("C-302", "SN-AC-77031")]:
    add("Field inspection app", {"record_id": f"FI-{len(systems['Field inspection app']) + 1}", "asset_tag": tag, "serial": serial,
                                 "note": f"Inspection of {tag}; serial plate read in the field"}, tag)
# Catalogue: model numbers only (an equipment model, not an installed unit).
for i, (maker, model) in enumerate(sorted({(u[2], u[3]) for u in UNITS[:10]})):
    add("Spare parts catalogue", {"record_id": f"SP-{i + 1}", "manufacturer": maker, "part_model": model,
                                  "description": f"{maker} {model} replacement unit"}, f"model:{model}")

key = {v: k for k, v in unit_of.items()}
def rec(system, rid):
    k = f"{system}:{rid}"
    assert k in unit_of, k
    return k
pairs = []
def pair(a, b, category):
    pairs.append({"a": a, "b": b, "same": unit_of[a] == unit_of[b], "category": category})

R, E, W, S, F, C = "Plant asset register", "ERP fixed assets", "CMMS work orders", "SCADA incident log", "Field inspection app", "Spare parts catalogue"
for a, b in [("AR-P101", "WO-1001"), ("AR-P101", "WO-1002"), ("AR-P101", "INC-1"), ("AR-P101", "INC-2"), ("AR-DB02", "INC-3"), ("AR-SW07", "INC-4")]:
    pair(rec(R, a), rec(W if b.startswith("WO") else S, b), "same asset across systems (demo)")
pair(rec(R, "AR-P101"), rec("Compliance register", "REG-1"), "same asset across systems (demo)")
pair(rec(R, "AR-DB02"), rec("Compliance register", "REG-2"), "same asset across systems (demo)")
pair(rec(R, "AR-DB02"), rec("Network topology", "TOPO-1"), "same asset across systems (demo)")
for a, b in [((R, "AR-P101"), (R, "AR-DB02")), ((R, "AR-DB02"), (R, "AR-SW07")), ((S, "INC-3"), (S, "INC-4"))]:
    pair(rec(*a), rec(*b), "different assets (demo)")
for r in systems[E]:
    pair(rec(R, f"AR-{r['Equipment No.']}"), rec(E, r["record_id"]), "same asset, renamed fields")
for r in systems[W][2:]:
    pair(rec(R, f"AR-{r['asset_tag']}"), rec(W, r["record_id"]), "same asset across systems (synthetic)")
for r in systems[S][4:]:
    pair(rec(R, f"AR-{unit_of[rec(S, r['record_id'])]}"), rec(S, r["record_id"]), "same asset across systems (synthetic)")
for r in systems[F][:4]:
    pair(rec(R, f"AR-{unit_of[rec(F, r['record_id'])]}"), rec(F, r["record_id"]), "same serial, different separators")
for r, near in zip(systems[F][4:8], ["HX-05", "V-12", "srv-app-11", "ups-2"]):
    pair(rec(R, f"AR-{near}"), rec(F, r["record_id"]), "near-collision serial")
for r in systems[F][8:]:
    pair(rec(R, f"AR-{r['asset_tag']}"), rec(F, r["record_id"]), "same tag, conflicting serial")
for r in systems[C]:
    for u in UNITS[:10]:
        if u[3] == r["part_model"]:
            pair(rec(R, f"AR-{u[0]}"), rec(C, r["record_id"]), "shared model number only")
for x, y in [("P-201", "P-202"), ("C-301", "C-302"), ("M-410", "M-411"), ("srv-app-11", "srv-app-12")]:
    pair(rec(R, f"AR-{x}"), rec(R, f"AR-{y}"), "same model, near-collision serial")
    pair(rec(R, f"AR-{x}"), rec(E, next(r["record_id"] for r in systems[E] if r["Equipment No."] == y)), "same model, near-collision serial")
for a, b in [("P-201", "WO-2003"), ("C-301", "WO-2005")]:  # the other unit's work order
    pair(rec(R, f"AR-{a}"), rec(W, b), "different assets, similar work order")

OUT.parent.mkdir(parents=True, exist_ok=True)
OUT.write_text(json.dumps({"source": "demo/connectors plus synthetic noise (WP-17)", "systems": systems, "pairs": pairs},
                          indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
print(len(pairs), "pairs;", sum(p["same"] for p in pairs), "same;", sum(not p["same"] for p in pairs), "different")
