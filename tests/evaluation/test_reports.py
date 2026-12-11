"""Reports: ReportEnvelope round trip and Markdown tables (forge report table)."""

from forge import cli
from forge.contracts import ReportEnvelope, Source
from forge.evaluation.reports import read_report, report_table, write_report


def _report(metrics):
    return ReportEnvelope(
        source=Source.SIM,
        data_sha256="a" * 64,
        seed=42,
        git_commit="0123456789abcdef",
        versions={"python": "3.12"},
        config={},
        partitions={"test": ["2026-10-27", "2026-10-28"]},
        metrics=metrics,
        limitations=["exemple de test"],
    )


def test_round_trip_and_table_rows(tmp_path):
    report = _report(
        {
            "table": [
                {"modèle": "SPC", "mae": 2.345678},
                {"modèle": "GBM", "mae": 1.2, "note": "a|b"},
            ]
        }
    )
    path = write_report(report, tmp_path / "r.json")
    loaded = read_report(path)
    assert loaded.metrics == report.metrics and loaded.source == Source.SIM
    table = report_table(loaded)
    assert "Source : **SIM**" in table and "graine 42" in table
    assert "| modèle | mae | note |" in table
    assert "| SPC | 2.346 | — |" in table
    assert "a\\|b" in table


def test_flattened_metrics_and_cli(tmp_path, capsys):
    path = write_report(
        _report({"mae": 1.5, "by_group": {"M1": {"mae": 1.0}}}), tmp_path / "r.json"
    )
    assert cli.main(["report", "table", str(path)]) == 0
    out = capsys.readouterr().out
    assert "| mae | 1.5 |" in out and "| by_group.M1.mae | 1 |" in out
    (tmp_path / "bad.json").write_text("{}")
    assert cli.main(["report", "table", str(tmp_path / "bad.json")]) == 2
