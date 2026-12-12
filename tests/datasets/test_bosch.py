"""Bosch connector on a synthetic tree that mimics the repository layout; no network."""

import hashlib
import io
from pathlib import Path

import h5py
import numpy as np
import pytest

from forge import cli
from forge.datasets import bosch
from forge.evaluation.reports import read_report

ROOT = Path(__file__).resolve().parents[2]
REAL = ROOT / "data/external/bosch_cnc"


def _h5(n_samples: int, seed: int) -> bytes:
    buffer = io.BytesIO()
    values = np.random.default_rng(seed).normal(0, 500, (n_samples, 3))
    with h5py.File(buffer, "w") as handle:
        handle.create_dataset("vibration_data", data=values)
    return buffer.getvalue()


FILES = {
    "data/M01/OP00/good/M01_Feb_2019_OP00_000.h5": _h5(4000, 0),
    "data/M01/OP00/bad/M01_Aug_2019_OP00_001.h5": _h5(6000, 1),
    "data/M02/OP07/good/M02_Aug_2021_OP07_002.h5": _h5(2000, 2),
}


class Server:
    """Stands for raw.githubusercontent.com and the tree listing."""

    def __init__(self, files=FILES):
        self.files, self.requests, self.broken = dict(files), [], False

    def listing(self):
        return {path: bosch.git_blob_sha1(content) for path, content in FILES.items()}

    def fetch(self, path: str) -> bytes:
        self.requests.append(path)
        if self.broken:
            raise bosch.BoschError(f"réseau indisponible : {path}")
        return self.files[path]


@pytest.fixture
def downloaded(tmp_path):
    server, dest, manifest = Server(), tmp_path / "bosch", tmp_path / "bosch.sha256"
    bosch.download_bosch(dest, manifest=manifest, fetch=server.fetch, listing=server.listing)
    return server, dest, manifest


def test_git_blob_sha1_matches_git():
    assert bosch.git_blob_sha1(b"hello\n") == "ce013625030ba8dba906f756967f9e9ca394464a"


def test_first_download_writes_a_sha256_manifest(downloaded):
    _, dest, manifest = downloaded
    lines = manifest.read_text(encoding="utf-8").splitlines()
    assert lines == [f"{hashlib.sha256(c).hexdigest()}  {p}" for p, c in sorted(FILES.items())]
    bosch.verify_bosch(dest, manifest=manifest)


def test_download_resumes_with_the_missing_files_only(downloaded):
    server, dest, manifest = downloaded
    victim = sorted(FILES)[0]
    (dest / victim).unlink()
    server.requests.clear()
    bosch.download_bosch(dest, manifest=manifest, fetch=server.fetch)
    assert server.requests == [victim]


def test_content_differing_from_the_pinned_commit_is_refused(tmp_path):
    path = sorted(FILES)[0]
    server = Server(FILES | {path: _h5(10, 9)})
    manifest = tmp_path / "m.sha256"
    with pytest.raises(bosch.BoschError, match="commit épinglé"):
        bosch.download_bosch(
            tmp_path / "d", manifest=manifest, fetch=server.fetch, listing=server.listing
        )
    assert not (tmp_path / "d" / path).exists() and not manifest.exists()


def test_altered_and_missing_files_are_detected(downloaded):
    _, dest, manifest = downloaded
    first, second = sorted(FILES)[:2]
    (dest / first).write_bytes(b"altered")
    (dest / second).unlink()
    with pytest.raises(bosch.BoschError, match=r"1 manquant.*1 corrompu"):
        bosch.verify_bosch(dest, manifest=manifest)
    with pytest.raises(bosch.BoschError):
        bosch.BoschIndex.load(dest, manifest=manifest)


def test_network_failure_is_explicit_and_creates_no_data(tmp_path):
    server = Server()
    server.broken = True
    with pytest.raises(bosch.BoschError, match="réseau"):
        bosch.download_bosch(
            tmp_path / "d",
            manifest=tmp_path / "m.sha256",
            fetch=server.fetch,
            listing=server.listing,
        )
    assert not list((tmp_path / "d").rglob("*.h5")) and not (tmp_path / "m.sha256").exists()


def test_index_from_names_and_headers(downloaded):
    _, dest, manifest = downloaded
    index = bosch.BoschIndex.load(dest, manifest=manifest)
    assert list(index["file"]) == sorted(FILES)
    row = index[index["label"] == "bad"].iloc[0]
    assert (row["machine"], row["operation"], row["timeframe"]) == ("M01", "OP00", "Aug_2019")
    assert str(row["period_start"].date()) == "2019-08-01"
    assert row["n_samples"] == 6000 and row["duration_s"] == 3.0
    assert (dest / "index.parquet").is_file()
    assert bosch.BoschIndex.load(dest, manifest=manifest).equals(index)  # from the cache


def test_load_signal_is_float32_and_checks_the_file(downloaded):
    _, dest, manifest = downloaded
    row = bosch.BoschIndex.load(dest, manifest=manifest).iloc[0]
    signal = bosch.load_signal(row)
    assert signal.dtype == np.float32 and signal.shape == (row["n_samples"], 3)
    Path(row["path"]).write_bytes(_h5(int(row["n_samples"]), 99))
    with pytest.raises(bosch.BoschError, match="corrompu"):
        bosch.load_signal(row)


def test_summary_report_and_data_sheet_share_their_counts(downloaded, tmp_path):
    _, dest, manifest = downloaded
    report_path, sheet = tmp_path / "summary.json", tmp_path / "BOSCH.md"
    bosch.write_summary(dest, report_path, sheet, manifest=manifest)
    report = read_report(report_path)
    assert report.source.value == "BOSCH"
    assert report.metrics["totals"] == {
        "files": 3,
        "bad": 1,
        "hours": pytest.approx(6 / 3600),
        "bytes": sum(map(len, FILES.values())),
    }
    text = sheet.read_text(encoding="utf-8")
    assert "CC-BY-4.0" in text and "doi:10.1016/j.procir.2022.04.022" in text
    assert "| 3 fichiers | 1 `bad` |" in text


def test_cli_verify_returns_2_when_data_is_missing(tmp_path, capsys):
    assert cli.main(["datasets", "bosch", "verify", "--dest", str(tmp_path)]) == 2
    assert "manquant" in capsys.readouterr().err


@pytest.mark.external
def test_real_dataset_matches_the_manifest_and_published_counts():
    index = bosch.BoschIndex.load(REAL)  # verifies every checksum
    assert len(index) == 1702 and (index["label"] == "bad").sum() == 70
    assert sorted(index["machine"].unique()) == ["M01", "M02", "M03"]
    assert index["operation"].nunique() == 15 and index["timeframe"].nunique() == 6
    signal = bosch.load_signal(index.iloc[0])
    assert signal.shape == (index.iloc[0]["n_samples"], 3) and np.isfinite(signal).all()
