"""Exercise the actual Streamlit script, including callbacks during a SIM replay."""

import json
import os
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient
from serving.test_api import bundle_path as bundle_path
from streamlit.testing.v1 import AppTest

from forge.config import load_scenario
from forge.registry import Bundle
from forge.replay import replay
from forge.serving.api import create_app


def view(page):
    app = AppTest.from_file("../../dashboard/app.py", default_timeout=15).run()
    app.radio[0].set_value(page).run()
    assert not app.exception and not app.error
    assert "aucune donnée NTN" in app.caption[0].value
    assert app.header[0].value == page
    return app


def test_replay(bundle_path, tmp_path, monkeypatch):
    db = tmp_path / "audit.sqlite"
    monkeypatch.setenv("FORGE_AUDIT", str(db))
    assert view("Atelier").info
    seen = []
    with TestClient(create_app(Bundle.load(bundle_path), db)) as api:

        def post(url, **kwargs):
            return api.post(urlsplit(url).path, json=kwargs["json"])

        monkeypatch.setattr(httpx, "post", post)

        class Observer:
            def request(self, method, path, **kwargs):
                response = api.request(method, path, **kwargs)
                if path != "/v1/cycles":
                    return response
                prediction = response.json()
                if prediction["decision"]["actions"] == ["accepter"]:
                    return response
                if len(seen) == 2:
                    # After exercising both buttons, let the simulation finish unattended.
                    api.post(
                        f"/v1/decisions/{prediction['decision_id']}/ack",
                        json={"accepted": True, "operator": "test-auto"},
                    ).raise_for_status()
                    return response
                app = view("Atelier")
                app.text_input[0].set_value("test").run()
                accepted = not seen
                key = ("Acquitter" if accepted else "Refuser") + prediction["decision_id"]
                app.button(key=key).click().run()
                assert not app.exception
                assert (
                    api.get(f"/v1/decisions/{prediction['decision_id']}/ack").json()["accepted"]
                    is accepted
                )
                seen.append(accepted)
                if len(seen) == 2:
                    assert view("Qualité").dataframe
                    log = view("Décisions")
                    assert log.json and "Refusé" in log.dataframe[0].value["Réponse"].values
                    assert view("Études").dataframe
                    assert view("Données").dataframe
                return response

        report = replay(
            load_scenario("configs/scenarios/test.yaml"),
            Observer(),
            mode="closed",
            speed=1e12,
            wait_ack=True,
        )
    assert report.metrics["refusals"] == 1
    if destination := os.getenv("FORGE_DASHBOARD_REPORT"):
        report.limitations.append(
            "FastAPI en mémoire, paquet de test. AppTest acquitte puis refuse, les interventions suivantes sont acquittées automatiquement. Aucune mesure de latence réseau."
        )
        report.write(Path(destination))
    assert seen == [True, False]
    assert len(view("Atelier").metric) == 2
    assert any(
        r["measured"] is not None for r in view("Qualité").session_state.journal["rows"].values()
    )


@pytest.mark.parametrize(
    ("page", "filename", "metrics", "column"),
    [
        ("Études", "C19/latency.json", {"sequential": {"p95_ms": 123.456}}, "p95_ms"),
        (
            "Données",
            "C04/data_quality_demo.json",
            {
                "sources": {
                    "fixture": {"read": 123.456, "kept": 9, "duplicates_removed": 0, "rejected": {}}
                }
            },
            "Lignes",
        ),
    ],
)
def test_report(page, filename, metrics, column, tmp_path, monkeypatch):
    monkeypatch.setenv("FORGE_EVIDENCE", str(tmp_path))
    monkeypatch.setenv("FORGE_AUDIT", str(tmp_path / "absent"))
    path = tmp_path / filename
    path.parent.mkdir()
    report = {
        "metrics": metrics,
        "source": "SIM",
        "created_at": "fixture",
        "limitations": ["limite test"],
    }
    path.write_text(json.dumps(report))
    app = view(page)
    assert app.dataframe[0].value[column][0] == 123.456
    assert any(c.value == "limite test" for c in app.caption)
    path.write_text(json.dumps(report | {"source": "NASA"}))
    app.run()
    assert app.error and not app.dataframe
