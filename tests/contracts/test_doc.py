from pathlib import Path

from forge.cli import main
from forge.contracts.doc import render

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / "docs/DATA_CONTRACT.md"


def test_versioned_doc_is_up_to_date():
    assert DOC.read_text(encoding="utf-8") == render(), "lancer `uv run forge contracts doc`"


def test_cli_check_detects_drift(tmp_path, capsys):
    path = tmp_path / "DATA_CONTRACT.md"
    assert main(["contracts", "doc", "--check", "--output", str(path)]) == 1
    assert main(["contracts", "doc", "--output", str(path)]) == 0
    assert main(["contracts", "doc", "--check", "--output", str(path)]) == 0
    path.write_text(path.read_text() + "edit\n")
    assert main(["contracts", "doc", "--check", "--output", str(path)]) == 1


def test_doc_lists_every_column():
    from forge.contracts import TABLES

    content = render()
    for table in TABLES.values():
        assert f"## {table.name}" in content
        for column in table.columns:
            assert f"| {column.name} |" in content
