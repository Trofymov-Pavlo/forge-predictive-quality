"""The Forge decision rule (P2): a pure function of what is known at ``end_ts``.

``decide(context, params)`` turns the prediction, its conformal interval, the
anomaly counter, the drift state and the machine's recent history into one
``Decision``. It keeps no state and reads nothing else, so the closed loop of
C16 and the service of C19 give the same answer for the same context. Every
action carries the reason codes that caused it.

``p_nonconforming`` is a ranking score, not a probability: its thresholds are
tuned on tuning seeds, they are not expected costs.
"""

import math
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from forge.config import Strict

ACCEPT = "accepter"
INSPECT = "controler"
CORRECT = "corriger_offset"
CHANGE = "changer_plaquette"
STOP = "arreter_regleur"

# Why a part is sent to control.
DEGRADED = "mode_degrade_signal"
UNCERTAIN = "intervalle_incertain"
OUT_OF_TOLERANCE = "non_conforme_probable"
RISKY_PART = "risque_eleve"
# Why the insert is changed.
GAUGE_FAILED = "rugosite_ou_circularite_mesuree_hors_spec"
RISKY_INSERT = "risque_recent_eleve"
ANOMALY = "anomalie_vibration_ou_puissance"
TREND = "tendance_hors_tolerance"
END_OF_LIFE = "fin_de_vie_plaquette"
# Machine level.
ANOMALY_AND_DRIFT = "anomalie_forte_et_derive_en_alerte"
OFF_CENTRE = "derive_de_centrage"

DRIFT_ALERT = "alerte"


class DecisionParams(Strict):
    """Tuned on tuning seeds (see ``evaluate``); ``None`` or 0 switches a rule off."""

    inspect_risk: float | None = 0.01  # inspect the part if p_nonconforming reaches it
    change_risk: float | None = 0.2  # change the insert if the recent mean score reaches it
    risk_window: int = Field(default=5, gt=0)
    correction_threshold_um: float | None = 3.0  # correct the offset beyond this estimated centre
    correction_min_parts: int = Field(
        default=5, gt=0
    )  # confidence: parts since the last adjustment
    horizon_parts: int = Field(default=0, ge=0)  # H of the trend rule
    anomaly_persist: int = Field(default=2, ge=0)  # anomalous cycles among the last window
    anomaly_window: int = Field(default=5, gt=0)
    # A *strong* anomaly, which may stop the machine: this many times the C13 threshold.
    strong_anomaly_factor: float = Field(default=2.0, ge=1.0)  # fixed a priori, not tuned
    max_tool_life: int = Field(default=350, gt=0)  # backstop
    stop_minutes: float = Field(default=15.0, gt=0)


class DecisionContext(Strict):
    """Everything the rule may use for one finished cycle."""

    cycle_id: str
    machine_id: str
    part_id: str
    end_ts: datetime
    signal_status: str
    tolerance_um: float
    pred_bore_um: float
    lo_um: float
    hi_um: float
    state: str  # conforme_sur | incertain | non_conforme_probable
    p_nonconforming: float
    anomaly_score: float | None
    anomaly_threshold: float
    anomaly_hits: int  # cycles above the anomaly threshold among the last window
    drift_state: str  # ok | surveillance | alerte
    centre_um: float | None  # mean prediction since the last adjustment
    centre_parts: int
    slope_um_per_part: float | None
    mean_risk: float | None  # mean score since the last insert change, last risk_window parts
    risk_parts: int
    parts_since_change: int
    gauge_failed: bool  # roundness or Ra out of spec on a part of this insert


class Decision(Strict):
    inspect: bool = False
    offset_delta_um: float | None = None
    change_tool: bool = False
    stop_minutes: float | None = None
    reasons: tuple[str, ...] = ()

    @property
    def actions(self) -> tuple[str, ...]:
        chosen = [
            name
            for name, taken in (
                (STOP, self.stop_minutes is not None),
                (CHANGE, self.change_tool),
                (CORRECT, self.offset_delta_um is not None),
                (INSPECT, self.inspect),
            )
            if taken
        ]
        return tuple(chosen) or (ACCEPT,)


class DecisionRecord(BaseModel):
    """One audited decision; C19 stores and serves this schema."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    cycle_id: str
    machine_id: str
    part_id: str
    decided_at: datetime
    inputs: dict[str, float | int | str | bool | None]
    actions: tuple[str, ...]
    offset_delta_um: float | None
    stop_minutes: float | None
    reasons: tuple[str, ...]
    model_version: str

    @classmethod
    def build(cls, context: DecisionContext, decision: Decision, model_version: str):
        identifiers = {"cycle_id", "machine_id", "part_id", "end_ts"}
        inputs = {
            name: None if isinstance(value, float) and math.isnan(value) else value
            for name, value in context.model_dump().items()
            if name not in identifiers
        }
        return cls(
            cycle_id=context.cycle_id,
            machine_id=context.machine_id,
            part_id=context.part_id,
            decided_at=context.end_ts,
            inputs=inputs,
            actions=decision.actions,
            offset_delta_um=decision.offset_delta_um,
            stop_minutes=decision.stop_minutes,
            reasons=decision.reasons,
            model_version=model_version,
        )


def _inspection_reasons(context: DecisionContext, params: DecisionParams) -> list[str]:
    reasons = []
    if context.signal_status != "ok":
        reasons.append(DEGRADED)  # an absent or broken sensor is said, never filled in
    if context.state == "incertain":
        reasons.append(UNCERTAIN)
    elif context.state == "non_conforme_probable":
        reasons.append(OUT_OF_TOLERANCE)
    if params.inspect_risk is not None and context.p_nonconforming >= params.inspect_risk:
        reasons.append(RISKY_PART)
    return reasons


def _change_reasons(context: DecisionContext, params: DecisionParams) -> list[str]:
    reasons = []
    if context.gauge_failed:
        reasons.append(GAUGE_FAILED)
    if (
        params.change_risk is not None
        and context.risk_parts >= params.risk_window
        and context.mean_risk is not None
        and context.mean_risk >= params.change_risk
    ):
        reasons.append(RISKY_INSERT)
    if params.anomaly_persist and context.anomaly_hits >= params.anomaly_persist:
        reasons.append(ANOMALY)
    if (
        params.horizon_parts
        and context.centre_um is not None
        and context.slope_um_per_part is not None
    ):
        ahead = context.pred_bore_um + context.slope_um_per_part * params.horizon_parts
        if abs(context.pred_bore_um) <= context.tolerance_um < abs(ahead):
            reasons.append(TREND)
    if context.parts_since_change >= params.max_tool_life:
        reasons.append(END_OF_LIFE)
    return reasons


def decide(context: DecisionContext, params: DecisionParams) -> Decision:
    """Part: inspect or accept. Machine: stop and change, change, correct the offset, or nothing."""
    inspection = _inspection_reasons(context, params)
    change = _change_reasons(context, params)
    reasons = [*inspection, *change]
    stop_minutes = None
    strong = (
        context.anomaly_score is not None
        and context.anomaly_score >= params.strong_anomaly_factor * context.anomaly_threshold
    )
    if ANOMALY in change and strong and context.drift_state == DRIFT_ALERT:
        stop_minutes = params.stop_minutes
        reasons.append(ANOMALY_AND_DRIFT)
    offset = None
    # A new insert makes the estimated centre obsolete: never correct and change together.
    if (
        not change
        and params.correction_threshold_um is not None
        and context.centre_um is not None
        and context.centre_parts >= params.correction_min_parts
        and abs(context.centre_um) > params.correction_threshold_um
    ):
        offset = -round(context.centre_um, 1)
        reasons.append(OFF_CENTRE)
    return Decision(
        inspect=bool(inspection),
        offset_delta_um=offset,
        change_tool=bool(change),
        stop_minutes=stop_minutes,
        reasons=tuple(reasons),
    )
