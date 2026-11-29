"""Layer 2 schema-discovery tests, built from the architecture doc's own
examples (Section 3 Signal tables, Section 4 industry detection, Examples 5-6).

Assertions are on classification *decisions* (role / anchor), not exact
confidence floats, per the testing-scope steering.
"""

from __future__ import annotations

import pytest

from app.engine.schema_discovery import FieldRole, discover_schema
from app.knowledge.identity import CanonicalConcept

MODELS = [
    "CR10-10", "HVAC-XV20i", "CR15-5", "CR32-2", "TP50", "NB40",
    "MAGNA3", "SP17", "CM10", "CRE20", "UPS25", "SEV80",
]
PLANTS = ["PLANT_1", "PLANT_2", "PLANT_3", "PLANT_4"]


def sample_records(n: int = 100) -> list[dict[str, object]]:
    """A manufacturing (SAP + ServiceNow-shaped) sample, per the doc's tables."""
    recs: list[dict[str, object]] = []
    for i in range(n):
        recs.append(
            {
                "serge": f"SN-{4521987 + i}",          # serial -> ANCHOR
                "equnr": str(100000421 + i),           # sequential -> internal id
                "typbz": MODELS[i % len(MODELS)],      # model -> descriptive
                "swerk": PLANTS[i % len(PLANTS)],      # plant -> location
                "herst": "Grundfos",                   # manufacturer (industry signal)
                "u_serial_no": f"SN-{4521987 + i}",    # serial -> ANCHOR
                "u_asset_tag": f"AT-{7000 + i}-A",      # asset tag -> probable
                "wo_number": f"WO-2024-{i + 1:03d}",   # work order -> transactional
                "factory_code": f"GF-{4521987 + i}-X",  # proprietary -> probable
            }
        )
    return recs


@pytest.fixture(scope="module")
def result():
    return discover_schema(sample_records())


def _field(result, name):
    return next(f for f in result.fields if f.field_name == name)


# --- Section 4: industry detection ----------------------------------------

def test_industry_detected_as_manufacturing(result):
    assert result.industry == "manufacturing"
    assert result.industry_confidence >= 0.5


# --- Section 3: Signal tables ---------------------------------------------

def test_serge_is_serial_anchor(result):
    f = _field(result, "serge")
    assert f.role == FieldRole.ANCHOR
    assert f.detected_concept == CanonicalConcept.SERIAL_NUMBER
    assert f.is_anchor is True


def test_equnr_is_internal_id_not_anchor(result):
    """The equnr trap: 100% unique but sequential -> not a physical identifier."""
    f = _field(result, "equnr")
    assert f.detected_concept == CanonicalConcept.SYSTEM_INTERNAL_ID
    assert f.role == FieldRole.INTERNAL_ID
    assert f.is_anchor is False


def test_typbz_is_descriptive_model(result):
    f = _field(result, "typbz")
    assert f.role == FieldRole.DESCRIPTIVE
    assert f.is_anchor is False


def test_swerk_is_descriptive_location(result):
    f = _field(result, "swerk")
    assert f.role == FieldRole.DESCRIPTIVE
    assert f.is_anchor is False


# --- Section 3 / Example 5: the work-order lookalike ----------------------

def test_wo_number_is_transactional_not_anchor(result):
    f = _field(result, "wo_number")
    assert f.detected_concept == CanonicalConcept.WORK_ORDER
    assert f.role == FieldRole.TRANSACTIONAL
    assert f.is_anchor is False


# --- Example 6: proprietary serial format ---------------------------------

def test_factory_code_is_probable_needs_human(result):
    f = _field(result, "factory_code")
    assert f.role == FieldRole.PROBABLE_ANCHOR
    assert f.needs_human is True
    assert f.is_anchor is False


# --- ServiceNow fields (doc admin table) ----------------------------------

def test_u_serial_no_is_anchor(result):
    f = _field(result, "u_serial_no")
    assert f.role == FieldRole.ANCHOR
    assert f.detected_concept == CanonicalConcept.SERIAL_NUMBER


def test_u_asset_tag_is_probable_weak_identifier(result):
    """Asset tag is a weak identifier (0.60) -> surfaced for human confirmation."""
    f = _field(result, "u_asset_tag")
    assert f.role == FieldRole.PROBABLE_ANCHOR
    assert f.needs_human is True


# --- overall shape ---------------------------------------------------------

def test_anchors_are_the_serials(result):
    anchor_fields = {f.field_name for f in result.anchors}
    assert anchor_fields == {"serge", "u_serial_no"}


def test_a_dependency_reference_never_merges_with_the_asset_it_names():
    """WP-19: a record whose depends_on value equals another asset's serial must not merge with that asset."""
    from app.engine.resolution import MergeDecision, resolve
    from app.services.pipeline import normalize_records
    # One record declares its dependency; a unique serial-shaped value otherwise passes the anchor vote.
    register = [{"record_id": f"reg-{i}", "asset_tag": f"TT-{5100 + i}", "serial_number": f"SN-{71000 + i}",
                 **({"depends_on": "SN-71000"} if i == 1 else {})} for i in range(3)]
    disc = discover_schema(register)
    assert next(f for f in disc.fields if f.field_name == "depends_on").role == FieldRole.DESCRIPTIVE
    result = resolve(normalize_records("register", register, disc))
    supply = result.cluster_of("register:reg-0")
    assert supply.members == ["register:reg-0"] and result.cluster_of("register:reg-1").decision != MergeDecision.AUTO_MERGED


def test_named_serial_and_tag_fields_with_structured_codes_are_anchors():
    """29 Nov: SN-GF-4471-style serials stayed probable, so no record merged across sources."""
    register = [{"record_id": f"AR-{i}", "serial_number": f"SN-GF-{4400 + i}", "asset_tag": f"P-{100 + i}",
                 "location": "Line 3"} for i in range(6)]
    by_name = {f.field_name: f for f in discover_schema(register).fields}
    assert by_name["serial_number"].role == FieldRole.ANCHOR
    assert by_name["serial_number"].detected_concept == CanonicalConcept.SERIAL_NUMBER
    # Event logs repeat one asset's serial; repetition must not demote the field.
    incidents = [{"record_id": f"INC-{i}", "serial_number": "SN-GF-4471", "description": "Vibration alarm"} for i in range(4)]
    assert {f.field_name: f for f in discover_schema(incidents).fields}["serial_number"].role == FieldRole.ANCHOR
    # A weak concept name (tag weight 0.60) is not enough on its own.
    assert by_name["asset_tag"].role != FieldRole.ANCHOR

