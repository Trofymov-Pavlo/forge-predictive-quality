import json
from datetime import UTC, datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from forge.contracts import ReportEnvelope, Source, collect_versions, current_git_commit

SHA = "a" * 64


def envelope(**overrides):
    fields = dict(
        source=Source.SIM,
        data_sha256=SHA,
        seed=7,
        git_commit=None,
        versions=collect_versions(),
        config={"scenario": "test"},
        partitions={"train": [0, 1]},
        metrics={"mae_um": 1.5},
        limitations=["données simulées"],
    )
    return ReportEnvelope(**{**fields, **overrides})


def test_round_trip(tmp_path):
    report = envelope()
    path = report.write(tmp_path / "r.json")
    assert ReportEnvelope.read(path) == report
    data = json.loads(path.read_text())
    assert data["source"] == "SIM" and data["schema_version"] == 1


def test_versions_include_python_and_core_libraries():
    versions = collect_versions()
    assert {"python", "forge", "torch", "pandas"} <= set(versions)
    assert "absent" not in versions.values()


@pytest.mark.parametrize(
    "overrides,field",
    [
        ({"source": "NTN"}, "source"),
        ({"data_sha256": "abc"}, "data_sha256"),
        ({"limitations": []}, "limitations"),
        ({"created_at": datetime(2026, 1, 1)}, "created_at"),
        ({"unexpected": 1}, "unexpected"),
    ],
)
def test_invalid_envelope(overrides, field):
    with pytest.raises(ValidationError, match=field):
        envelope(**overrides)


def test_created_at_normalised_to_utc():
    paris = timezone(timedelta(hours=1))
    report = envelope(created_at=datetime(2026, 3, 2, 7, 0, tzinfo=paris))
    assert report.created_at == datetime(2026, 3, 2, 6, 0, tzinfo=UTC)
    assert report.created_at.utcoffset() == timedelta(0)


def test_git_commit_outside_repository(tmp_path):
    assert current_git_commit(tmp_path) is None


def test_git_commit_inside_repository():
    commit = current_git_commit()
    assert commit is not None and len(commit.removesuffix("-dirty")) == 40
