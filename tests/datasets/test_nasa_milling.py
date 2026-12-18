import hashlib
import io
import zipfile

import numpy as np
import pytest
from scipy.io import savemat

from forge.datasets import nasa_milling as nasa


def archive(files):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as z:
        for name, content in files.items():
            z.writestr(name, content)
    return stream.getvalue()


@pytest.mark.parametrize("name", ["../evil", "/tmp/evil", "C:/evil", r"folder\..\evil"])
def test_refuse_traversal_even_for_unused_entries(name):
    with pytest.raises(ValueError, match="dangereux"):
        nasa._member(archive({name: b"", "mill.zip": b"valid"}), "mill.zip")


def test_bad_archive(tmp_path):
    path = tmp_path / "archive"
    path.write_bytes(b"wrong")
    with pytest.raises(ValueError, match="SHA-256"):
        nasa.download_nasa(tmp_path, path)
    assert not (tmp_path / "mill.mat").exists()


def test_reader_and_inner_integrity(tmp_path, monkeypatch):
    data = np.empty(3, dtype=[(key, object) for key in (*nasa.FIELDS.values(), *nasa.CHANNELS)])
    for key in nasa.FIELDS.values():
        data[key] = [1, 1, 1]
    data["run"] = [1, 2, 3]
    data["VB"] = [np.array([]), float("nan"), 0.0]
    for channel in nasa.CHANNELS:
        for i in range(len(data)):
            data[channel][i] = np.arange(5) + i
    mat = io.BytesIO()
    savemat(mat, {"mill": data})
    inner = archive({"mill.mat": mat.getvalue(), "Readme.pdf": b"fixture"})
    outer = archive({"3. Milling/mill.zip": inner})
    path = tmp_path / "outer"
    path.write_bytes(outer)
    pins = tmp_path / "pins"
    monkeypatch.setattr(nasa, "MANIFEST", pins)
    for payload in (b"incorrect", inner):
        pins.write_text(
            f"{hashlib.sha256(outer).hexdigest()}  3. Milling.zip\n{hashlib.sha256(payload).hexdigest()}  mill.zip\n"
        )
        if payload != inner:
            with pytest.raises(ValueError, match="mill.zip"):
                nasa.download_nasa(tmp_path, path)
    nasa.download_nasa(tmp_path, path)
    assert nasa.load_runs(tmp_path).vb_mm.isna().tolist() == [True, True, False]
    np.testing.assert_array_equal(nasa.load_run_signals(tmp_path, 1, 2)["smcAC"], np.arange(5) + 1)
    with pytest.raises(ValueError, match="absent"):
        nasa.load_run_signals(tmp_path, 2, 1)


@pytest.mark.external
def test_external_counts():
    report = nasa.summary(nasa.DEFAULT)
    saved = nasa.ReportEnvelope.read("docs/evidence/C06/runs_summary.json")
    assert report.source == nasa.Source.NASA
    assert report.metrics == saved.metrics and report.data_sha256 == saved.data_sha256
    assert 0 < report.metrics["measured"] < report.metrics["runs"]


def test_mirror_used_only_after_http_failure_and_announced(monkeypatch, capsys):
    calls = []

    def get(url, **kwargs):
        calls.append(url)
        request = nasa.httpx.Request("GET", url)
        if url == nasa.URL:
            return nasa.httpx.Response(403, request=request)
        return nasa.httpx.Response(200, content=b"payload", request=request)

    monkeypatch.setattr(nasa.httpx, "get", get)
    assert nasa._fetch() == b"payload"
    assert calls == [nasa.URL, nasa.MIRROR]
    assert nasa.MIRROR in capsys.readouterr().err
