import subprocess
import sys

import forge
from forge import cli


def test_external_skip_becomes_failure(pytester):
    pytester.makeconftest((__import__("pathlib").Path(__file__).parent / "conftest.py").read_text())
    pytester.makeini("[pytest]\nmarkers =\n    external: x\n")
    pytester.makepyfile(
        """
        import pytest

        @pytest.mark.external
        def test_needs_data():
            pytest.skip("data/external/bosch_cnc absent")

        def test_plain_skip_unchanged():
            pytest.skip("not external")
        """
    )
    result = pytester.runpytest_inprocess()
    result.assert_outcomes(failed=1, skipped=1)
    result.stdout.fnmatch_lines(["*Test external sauté*"])


def test_version_command():
    completed = subprocess.run(
        [sys.executable, "-m", "forge.cli", "--version"], capture_output=True, text=True
    )
    assert completed.returncode == 0
    assert completed.stdout.strip() == f"forge {forge.__version__}"


def test_registration_convention(tmp_path, monkeypatch, capsys):
    package = tmp_path / "fakemod"
    package.mkdir()
    (package / "__init__.py").write_text("")
    (package / "cli.py").write_text(
        "def register(subparsers):\n"
        "    p = subparsers.add_parser('hello')\n"
        "    p.set_defaults(func=lambda args: print('hi') or 0)\n"
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    assert cli.main(["hello"], registrars=["fakemod.cli"]) == 0
    assert capsys.readouterr().out == "hi\n"
    assert cli.main([], registrars=["fakemod.cli"]) == 0
