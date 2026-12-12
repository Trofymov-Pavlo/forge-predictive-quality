"""Drift states and the rule that turns indicator flags into one state per machine.

Indicators (each one a boolean flag, set by ``forge.monitoring.drift``):

* input side, no label needed: ``input_psi`` and ``input_ks`` (a monitored
  variable moved), ``prediction_psi`` (the predictions moved), ``domain_auc``
  (a classifier tells recent cycles from the reference);
* label side, once measurements arrive: ``residual_ewma``, ``residual_cusum``
  (the model's error moved), ``coverage_low`` (the conformal interval loses its
  coverage);
* data side: ``data_quality`` (too many cycles with a missing or degraded signal).
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum


class DriftState(StrEnum):
    OK = "ok"
    SURVEILLANCE = "surveillance"
    ALERT = "alerte"


INPUT_INDICATORS = ("input_psi", "input_ks", "prediction_psi", "domain_auc")
LABEL_INDICATORS = ("residual_ewma", "residual_cusum", "coverage_low")
DATA_INDICATORS = ("data_quality",)
INDICATORS = (*INPUT_INDICATORS, *LABEL_INDICATORS, *DATA_INDICATORS)

KIND_NONE = "aucune"
KIND_PROCESS = "procédé"  # what the model sees changed
KIND_MODEL = "modèle"  # what the model predicts is wrong now
KIND_BOTH = "procédé+modèle"
KIND_DATA = "données"  # acquisition problem only


@dataclass(frozen=True)
class DriftStatus:
    machine_id: str
    state: DriftState
    reasons: tuple[str, ...]
    kind: str
    scores: Mapping[str, float] = field(default_factory=dict)


def decide(flags: Mapping[str, bool]) -> tuple[DriftState, tuple[str, ...], str]:
    """State, reasons and kind of drift from the raised indicator flags.

    ``alerte``: the error or the coverage degraded (label side), or the inputs
    moved in two independent ways at once (``input_psi`` and ``domain_auc``).
    ``surveillance``: any other raised indicator. ``ok``: none.
    The kind says what is moving: the process (inputs), the model (its error),
    both, or only the acquisition.
    """
    unknown = set(flags) - set(INDICATORS)
    if unknown:
        raise ValueError(f"indicateurs inconnus : {sorted(unknown)}")
    raised = tuple(name for name in INDICATORS if flags.get(name))
    if not raised:
        return DriftState.OK, (), KIND_NONE
    label = any(name in LABEL_INDICATORS for name in raised)
    inputs = any(name in INPUT_INDICATORS for name in raised)
    if label or {"input_psi", "domain_auc"} <= set(raised):
        state = DriftState.ALERT
    else:
        state = DriftState.SURVEILLANCE
    if inputs and label:
        kind = KIND_BOTH
    elif label:
        kind = KIND_MODEL
    elif inputs:
        kind = KIND_PROCESS
    else:
        kind = KIND_DATA
    return state, raised, kind
