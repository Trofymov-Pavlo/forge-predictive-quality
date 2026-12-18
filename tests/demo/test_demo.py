import pytest

from forge.demo.cli import prepare


def test_prepare_reuses_current_bundle(tmp_path):
    name = "a" * 64
    (tmp_path / name).mkdir()
    (tmp_path / "current").write_text(name)
    assert prepare(tmp_path) == name


def test_prepare_promotes_existing_bundle_without_training(tmp_path, monkeypatch):
    name = "b" * 64
    (tmp_path / name).mkdir()
    monkeypatch.setattr("forge.demo.cli.train", lambda config: pytest.fail("no training"))
    monkeypatch.setattr("forge.demo.cli.promote", lambda n, root: (root / "current").write_text(n))
    assert prepare(tmp_path) == name
    assert (tmp_path / "current").read_text() == name


def test_prepare_trains_when_registry_is_empty(tmp_path, monkeypatch):
    name = "c" * 64
    monkeypatch.setattr("forge.demo.cli.train", lambda config: tmp_path / name)
    monkeypatch.setattr("forge.demo.cli.promote", lambda n, root: (root / "current").write_text(n))
    assert prepare(tmp_path) == name
