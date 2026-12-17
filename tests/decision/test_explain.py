"""Operator explanations on the full C16 decision table and controlled predictions."""

import pandas as pd
import pytest

from forge.decision.explain import AGE, ENERGY, GROUPS, LocalEffects, _wear_dominates, explain
from forge.decision.policy import ACCEPT, DecisionRecord, decide

from .test_policy import CASES, PARAMS, context


@pytest.mark.parametrize(("changes", "actions", "codes"), CASES.values(), ids=CASES)
def test_all_decisions(changes, actions, codes):
    features = context(**changes)
    decision = decide(features, PARAMS)
    reasons = explain(decision, features)
    record = DecisionRecord.build(features, decision, "v1")
    assert explain(record, features) == reasons
    assert decision.actions == actions
    assert tuple(r.code for r in reasons) == (codes or (ACCEPT,))
    assert all(
        r.text and "vérifier" not in r.text and "indisponible µm" not in r.text for r in reasons
    )


def test_offset_sign_and_units():
    features = context(centre_um=4.26)
    [reason] = explain(decide(features, PARAMS), features)
    assert "Corriger de -4,3 µm" in reason.text


def test_local_effects_train_only_and_missing_energy():
    row = dict.fromkeys([k for names in GROUPS.values() for k in names], 0.0)
    row.update(
        machine_id="M1",
        parts_since_tool_change=200,
        energy_since_tool_change_kj=180,
        power_mean_w=5,
        vb_mm=999,
    )
    frame = pd.DataFrame(
        [
            {**row, AGE: 100, ENERGY: 100, "power_mean_w": 3, "partition": "train"},
            {**row, AGE: 800, "partition": "test"},
        ]
    )

    def predict(batch):
        assert "vb_mm" not in batch
        assert set(batch.machine_id) == {"M1"}
        return (batch.power_mean_w - batch[AGE] * 0.02).to_numpy()

    with pytest.raises(ValueError, match="train"):
        LocalEffects(frame.tail(1), predict)
    effects = LocalEffects(frame, predict)
    assert effects.contributions(row) == {
        "plaquette": -2,
        "signal": 2,
        "mesures antérieures": 0,
        "réglages et contexte": 0,
    }
    assert "1,8 ×" in effects.describe(row)[-1].text
    row["missing_signal_cycles_since_tool_change"] = 1
    assert "énergie" not in effects.describe(row)[-1].text
    row[AGE] = 50
    assert all(r.code != "usure_possible" for r in effects.describe(row))


def test_wear_dominance_accounts_for_compensation_and_residual():
    truth = dict(vb_mm=0.2, thermal_um=1, insert_offset_um=-1, true_bore_dev_um=-1)
    assert _wear_dominates(truth, 3, -20)
    assert not _wear_dominates(truth, 4, -20)
    assert not _wear_dominates({**truth, "true_bore_dev_um": 5}, 3, -20)
