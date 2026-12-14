"""The decision rule, case by case, and the audit record."""

import math
from datetime import UTC, datetime

import pytest

from forge.decision import DecisionContext, DecisionParams, DecisionRecord, decide
from forge.decision import policy as rules

PARAMS = DecisionParams(
    inspect_risk=0.05,
    change_risk=0.3,
    risk_window=5,
    correction_threshold_um=3.0,
    correction_min_parts=5,
    horizon_parts=100,
    anomaly_persist=2,
    max_tool_life=350,
)


def context(**changes) -> DecisionContext:
    """A part with nothing to report."""
    values = {
        "cycle_id": "M1-0000001",
        "machine_id": "M1",
        "part_id": "SN1",
        "end_ts": datetime(2026, 3, 2, 6, tzinfo=UTC),
        "signal_status": "ok",
        "tolerance_um": 8.0,
        "pred_bore_um": 0.5,
        "lo_um": -2.5,
        "hi_um": 3.5,
        "state": "conforme_sur",
        "p_nonconforming": 0.001,
        "anomaly_score": 1.0,
        "anomaly_threshold": 2.5,
        "anomaly_hits": 0,
        "drift_state": "ok",
        "centre_um": 0.4,
        "centre_parts": 30,
        "slope_um_per_part": 0.0,
        "mean_risk": 0.001,
        "risk_parts": 5,
        "parts_since_change": 40,
        "gauge_failed": False,
    }
    return DecisionContext(**{**values, **changes})


CASES = {
    "nothing to report": ({}, ("accepter",), ()),
    "uncertain interval": ({"state": "incertain"}, ("controler",), (rules.UNCERTAIN,)),
    "probably out of tolerance": (
        {"state": "non_conforme_probable"},
        ("controler",),
        (rules.OUT_OF_TOLERANCE,),
    ),
    "risky part": ({"p_nonconforming": 0.05}, ("controler",), (rules.RISKY_PART,)),
    "missing signal is said": (
        {"signal_status": "missing", "anomaly_score": None},
        ("controler",),
        (rules.DEGRADED,),
    ),
    "off centre": (
        {"centre_um": 4.04},
        ("corriger_offset",),
        (rules.OFF_CENTRE,),
    ),
    "off centre without enough parts": ({"centre_um": 4.0, "centre_parts": 4}, ("accepter",), ()),
    "gauge failed": ({"gauge_failed": True}, ("changer_plaquette",), (rules.GAUGE_FAILED,)),
    "recent risk": ({"mean_risk": 0.3}, ("changer_plaquette",), (rules.RISKY_INSERT,)),
    "recent risk on too few parts": ({"mean_risk": 0.9, "risk_parts": 4}, ("accepter",), ()),
    "trend leaves the tolerance": (
        {"pred_bore_um": 6.0, "slope_um_per_part": 0.03},
        ("changer_plaquette",),
        (rules.TREND,),
    ),
    "end of life": ({"parts_since_change": 350}, ("changer_plaquette",), (rules.END_OF_LIFE,)),
    "anomaly alone": (
        {"anomaly_hits": 2, "anomaly_score": 9.0},
        ("changer_plaquette",),
        (rules.ANOMALY,),
    ),
    "moderate anomaly and drift alert": (
        {"anomaly_hits": 2, "anomaly_score": 3.0, "drift_state": "alerte"},
        ("changer_plaquette",),
        (rules.ANOMALY,),
    ),
    "strong anomaly and drift alert": (
        {"anomaly_hits": 2, "anomaly_score": 5.0, "drift_state": "alerte"},
        ("arreter_regleur", "changer_plaquette"),
        (rules.ANOMALY, rules.ANOMALY_AND_DRIFT),
    ),
    "change wins over correction": (
        {"centre_um": 6.0, "gauge_failed": True},
        ("changer_plaquette",),
        (rules.GAUGE_FAILED,),
    ),
    "inspect and correct": (
        {"centre_um": -5.0, "state": "incertain"},
        ("corriger_offset", "controler"),
        (rules.UNCERTAIN, rules.OFF_CENTRE),
    ),
}


@pytest.mark.parametrize(("changes", "actions", "reasons"), CASES.values(), ids=CASES)
def test_decision_table(changes, actions, reasons):
    decision = decide(context(**changes), PARAMS)
    assert decision.actions == actions
    assert decision.reasons == reasons


def test_correction_cancels_the_estimated_offset():
    assert decide(context(centre_um=-4.26), PARAMS).offset_delta_um == 4.3


def test_rules_can_be_switched_off():
    off = DecisionParams(
        inspect_risk=None, change_risk=None, correction_threshold_um=None, anomaly_persist=0
    )
    situation = context(p_nonconforming=1.0, mean_risk=1.0, centre_um=20.0, anomaly_hits=5)
    assert decide(situation, off).actions == ("accepter",)


def test_record_keeps_the_inputs_and_the_reasons():
    situation = context(state="incertain", anomaly_score=None, slope_um_per_part=math.nan)
    record = DecisionRecord.build(situation, decide(situation, PARAMS), "c16-abc")
    assert record.reasons == (rules.UNCERTAIN,)
    assert record.model_version == "c16-abc"
    assert record.inputs["slope_um_per_part"] is None  # NaN is not JSON
    assert "cycle_id" not in record.inputs
    assert DecisionRecord.model_validate_json(record.model_dump_json()) == record
