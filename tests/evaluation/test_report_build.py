"""Reproduce the publication without local artifacts or a training run."""

import json
import re
import shutil
from pathlib import Path

import pytest

from forge.cli import main
from forge.evaluation import report_build as publication

DOCS = Path("docs")
OUTPUTS = ("REPORT.md", "REPORT_EN.md", "MODEL_CARD.md")


@pytest.fixture
def docs(tmp_path):
    root = tmp_path / "docs"
    for item in [
        "SIMULATOR.md",
        "data/BOSCH.md",
        "evidence/C18/manifest.json",
        "evidence/C18/MODEL.md",
        *(f"evidence/{file}.json" for file in publication.FILES.values()),
    ]:
        (root / item).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(DOCS / item, root / item)
    return root


def test_regenerate_and_check_without_writes(docs, monkeypatch):
    monkeypatch.chdir(docs.parent)
    args = ["report", "build"]
    registrars = ["forge.evaluation.cli"]
    assert main(args + ["--check"], registrars) == 1
    assert not (docs / "REPORT.md").exists()
    assert main(args, registrars) == 0
    for name in OUTPUTS:
        assert (docs / name).read_bytes() == (
            Path(__file__).resolve().parents[2] / "docs" / name
        ).read_bytes()
    assert main(args + ["--check"], registrars) == 0
    for name in OUTPUTS:
        (docs / name).write_text("9999999")
        assert main(args + ["--check"], registrars) == 1
        assert (docs / name).read_text() == "9999999"
        publication.build(docs)


def test_all_published_numbers_come_from_json(docs):
    def tokens(text):
        return set(re.findall(r"\d+(?:\.\d+)?(?:e[+-]?\d+)?", text))

    def values(value):
        if isinstance(value, dict):
            for key, child in value.items():
                yield key
                yield from values(child)
        elif isinstance(value, list):
            for child in value:
                yield from values(child)
        else:
            yield f"{value:.4g}" if isinstance(value, float) else str(value)

    allowed = set()
    for path in docs.rglob("*.json"):
        doc = json.loads(path.read_bytes())
        for value in values(doc["metrics"]):
            allowed.update(tokens(value))
        if "bundle_id" in doc:
            allowed.update(tokens(doc["bundle_id"]))
    for text in publication.render(docs).values():
        visible = re.sub(r"\]\([^)]+\)", "]", text)
        assert not tokens(visible) - allowed


def test_metric_change_reaches_both_languages(docs):
    path = docs / "evidence/C19/latency.json"
    data = json.loads(path.read_bytes())
    data["metrics"]["sequential"]["p50_ms"] = 87.65
    path.write_text(json.dumps(data))
    result = publication.render(docs)
    for name in OUTPUTS[:2]:
        assert "87.65" in result[name]


@pytest.mark.parametrize(
    ("file", "field", "value"),
    [
        ("C13/anomaly_bosch", "source", "SIM"),
        ("C10/tabular_demo", "partitions", {}),
        ("C18/manifest", "bundle_id", "bad"),
        ("C19/latency", "config", {"bundle_id": "bad"}),
    ],
)
def test_reject_inconsistent_reports(docs, file, field, value):
    path = docs / f"evidence/{file}.json"
    path.write_text(json.dumps(json.loads(path.read_bytes()) | {field: value}))
    with pytest.raises(ValueError):
        publication.build(docs)
    assert not (docs / "REPORT.md").exists()


@pytest.mark.parametrize("file", ["evidence/C18/MODEL.md", "data/BOSCH.md", "SIMULATOR.md"])
def test_verify_cards(docs, file):
    (docs / file).write_text("obsolete")
    with pytest.raises(ValueError):
        publication.build(docs)


def test_reversed_conclusion_requires_review(docs):
    path = docs / "evidence/C16/decision_drift.json"
    data = json.loads(path.read_bytes())
    for row in data["metrics"]["table"]:
        if row["politique"] == "P2 Forge":
            row["coût /1000 pièces"] = 0
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="Conclusion économique"):
        publication.build(docs)
