import json
import runpy
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    "body",
    [
        "",
        "<testcase><skipped/></testcase>",
        "<testcase><failure/></testcase>",
        "<testcase><error/></testcase>",
    ],
)
def test_junit_gate_rejects_incomplete_validation(tmp_path, body):
    check = runpy.run_path(str(ROOT / "scripts/check_junit.py"))["check"]
    path = tmp_path / "report.xml"
    path.write_text(f"<testsuite>{body}</testsuite>")
    with pytest.raises(ValueError):
        check(path)


def test_junit_gate_accepts_successful_cases(tmp_path):
    check = runpy.run_path(str(ROOT / "scripts/check_junit.py"))["check"]
    path = tmp_path / "report.xml"
    path.write_text('<testsuite><testcase name="passed"/></testsuite>')
    check(path)


def test_board_refuses_done_without_evidence(tmp_path):
    validate = runpy.run_path(str(ROOT / "scripts/check_cards.py"))["validate_board"]
    directory = tmp_path / "docs/cards"
    directory.mkdir(parents=True)
    (directory / "F01.md").write_text("A task")
    (directory / "board.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "cards": [
                    {
                        "id": "F01",
                        "path": "docs/cards/F01.md",
                        "priority": "P0",
                        "status": "done",
                        "depends_on": [],
                        "evidence": [],
                    }
                ],
            }
        )
    )
    with pytest.raises(AssertionError, match="No evidence"):
        validate(tmp_path)
