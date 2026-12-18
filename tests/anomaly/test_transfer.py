"""Leakage and model isolation in the BOSCH transfer study."""

import hashlib
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import torch

from forge.anomaly import transfer
from forge.anomaly.bosch import BoschConfig
from forge.contracts import ReportEnvelope, Source
from forge.datasets import bosch


def fixture_index():
    records = []
    for machine in ("M01", "M02", "M03"):
        for year, n in [(2019, 54), (2020, 6), (2021, 6)]:
            for number in range(n):
                name = f"{machine}-{year}-{number}"
                records.append(
                    dict(
                        machine=machine,
                        period_start=pd.Timestamp(year, 1, 1),
                        operation="OP00",
                        label="bad" if number == 0 else "good",
                        file=name,
                        sha256=hashlib.sha256(name.encode()).hexdigest(),
                    )
                )
    return pd.DataFrame(records)


def check_split(index, config):
    train, validation, pool, test = transfer.split(index, config)
    assert set(train.machine) == set(validation.machine) == {"M01", "M02"}
    assert train.label.eq("good").all()
    assert set(pool.machine) == set(test.machine) == {"M03"}
    assert set(pool.period_start.dt.year) == {2019}
    assert pool.label.eq("good").all()
    assert set(test.period_start.dt.year) == {2020, 2021}
    assert set(test.file) == set(
        index.loc[(index.machine == "M03") & (index.period_start.dt.year >= 2020), "file"]
    )
    assert not pd.concat([train, validation, pool, test]).sha256.duplicated().any()
    for k in transfer.BUDGETS:
        adapted = set(pool.file.iloc[:k])
        assert len(adapted) == k
        assert adapted.isdisjoint(test.file)
    return pool, test


def test_nested_budgets_are_order_independent():
    data = fixture_index()
    config = BoschConfig()
    pool, test = check_split(data, config)
    other, common = check_split(data.sample(frac=1, random_state=8), config)
    assert pool.file.tolist() == other.file.tolist()
    assert common.file.tolist() == test.file.tolist()
    data.loc[data.file.isin(test.file), "label"] = data.loc[data.file.isin(test.file), "label"].map(
        {"bad": "good", "good": "bad"}
    )
    assert transfer.split(data, config)[2].file.tolist() == pool.file.tolist()


def test_refuse_duplicates_and_short_pool():
    data = fixture_index()
    data.loc[data.index[-1], "sha256"] = data.iloc[0].sha256
    with pytest.raises(ValueError, match="dupliqué"):
        transfer.split(data, BoschConfig())
    data = fixture_index()
    data.loc[(data.machine == "M03") & (data.period_start.dt.year == 2019), "label"] = "bad"
    with pytest.raises(ValueError, match="trop peu"):
        transfer.split(data, BoschConfig())


def test_adaptation_never_reads_test_and_preserves_source():
    config = BoschConfig(autoencoder={"window": 64, "width": 2, "epochs": 1, "windows_per_file": 1})
    train, valid, pool, test = transfer.split(fixture_index(), config)
    seen = set()

    def load(row):
        seen.add(row["file"])
        assert row["file"] not in set(test.file)
        return np.random.default_rng(int(row["sha256"][:8], 16)).normal(size=(128, 3))

    model = transfer.fit_source(train, valid, config, load)
    assert seen == set(train.file) | set(valid.file)
    seen.clear()
    original = {key: value.clone() for key, value in model.network.state_dict().items()}
    scale = model.scales["OP00"].copy()
    normal = pool.iloc[:5]
    variants = transfer.adapt(model, normal)
    assert seen == set(normal.file)
    np.testing.assert_array_equal(scale, model.scales["OP00"])
    assert not np.array_equal(scale, variants["recalage"].scales["OP00"])
    for name, variant in {"source": model, **variants}.items():
        changed = any(
            not torch.equal(value, original[key])
            for key, value in variant.network.state_dict().items()
        )
        assert changed == (name in {"depuis zéro", "ajustement"})
    with pytest.raises(ValueError, match="normaux"):
        transfer.adapt(model, normal.assign(label="bad"))


def test_paired_bootstrap_uses_identical_draws():
    config = BoschConfig(n_boot=100)
    test = transfer.split(fixture_index(), config)[-1]
    scores = np.arange(len(test))
    result = transfer.intervals(test, scores, scores, config)
    assert result["ap"]["blocks"] == len(test)
    assert result["delta"]["low"] == result["delta"]["high"] == 0


@pytest.mark.external
def test_external_verified_bosch_cohort():
    config = BoschConfig()
    pool, test = check_split(bosch.BoschIndex.load(config.data), config)
    root = Path("docs/evidence/C29")
    report = ReportEnvelope.read(root / "transfer.json")
    assert report.source == Source.BOSCH
    assert report.data_sha256 == hashlib.sha256(bosch.MANIFEST.read_bytes()).hexdigest()
    assert report.partitions["adaptation_order"] == pool.file.tolist()
    assert (
        report.partitions["test_files_sha256"]
        == hashlib.sha256("\n".join(test.file).encode()).hexdigest()
    )
    assert report.partitions["test_bad"] == int(test.label.eq("bad").sum())
    assert (root / "transfer.png").read_bytes().startswith(b"\x89PNG")
    rows = report.metrics["results"]
    assert {(r["method"], r["k"]) for r in rows} == {("sans adaptation", 0), ("SPC RMS", 0)} | {
        (method, k)
        for k in transfer.BUDGETS
        if k
        for method in ("depuis zéro", "recalage", "ajustement")
    }
    for row in rows:
        assert row["ap"]["blocks"] == row["delta"]["blocks"] == len(test)
        assert 0 <= row["ap"]["low"] <= row["ap"]["high"] <= 1
        assert np.isfinite(row["delta"]["estimate"])
