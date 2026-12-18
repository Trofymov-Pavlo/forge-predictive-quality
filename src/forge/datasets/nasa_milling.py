"""NASA Milling. Only explicitly verified archives are installed."""

import hashlib
import io
import stat
import sys
import zipfile
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory

import httpx
import numpy as np
import pandas as pd
from scipy.io import loadmat

from forge.contracts import ReportEnvelope, Source, collect_versions, current_git_commit

URL = "https://phm-datasets.s3.amazonaws.com/NASA/3.+Milling.zip"
MIRROR = "https://data.nasa.gov/docs/legacy/mill.zip"  # même mill.zip, hébergé par data.nasa.gov
MANIFEST = Path(__file__).parent / "manifests/nasa_milling.sha256"
DEFAULT = Path("data/external/nasa_milling")
CHANNELS = ("smcAC", "smcDC", "vib_table", "vib_spindle", "AE_table", "AE_spindle")
FIELDS = {
    "case": "case",
    "run": "run",
    "vb_mm": "VB",
    "doc_mm": "DOC",
    "feed_mm_rev": "feed",
    "material": "material",
    "time_min": "time",
}


def _member(payload, name):
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        matches = []
        for entry in archive.infolist():
            path = PureWindowsPath(entry.filename)
            if path.anchor or ".." in path.parts or stat.S_ISLNK(entry.external_attr >> 16):
                raise ValueError(f"chemin dangereux : {entry.filename}")
            if not entry.is_dir() and path.name.casefold() == name.casefold():
                matches.append(entry)
        if len(matches) != 1:
            raise ValueError(f"entrée absente ou ambiguë : {name}")
        return archive.read(matches[0])


def _verified_files(payload):
    pins = {
        name: sha
        for sha, name in (line.split(maxsplit=1) for line in MANIFEST.read_text().splitlines())
    }
    digest = hashlib.sha256(payload).hexdigest()
    if digest != pins["mill.zip"]:
        if digest != pins["3. Milling.zip"]:
            raise ValueError("SHA-256 incorrect : archive NASA")
        payload = _member(payload, "mill.zip")
        if hashlib.sha256(payload).hexdigest() != pins["mill.zip"]:
            raise ValueError("SHA-256 incorrect : mill.zip")
    return {name: _member(payload, name) for name in ("mill.mat", "Readme.pdf")}


def _fetch():
    """Primary S3 URL first; on HTTP failure the data.nasa.gov copy, accepted only if hash-pinned."""
    try:
        return httpx.get(URL, timeout=90, follow_redirects=True).raise_for_status().content
    except httpx.HTTPError as error:
        print(f"NASA Milling : {URL} indisponible ({error}) ; essai de {MIRROR}", file=sys.stderr)
        return httpx.get(MIRROR, timeout=180, follow_redirects=True).raise_for_status().content


def download_nasa(dest, archive=None):
    if archive is None:
        payload = _fetch()
    else:
        payload = Path(archive).read_bytes()
    files = _verified_files(payload)
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=dest) as tmp:
        for name, content in files.items():
            (Path(tmp) / name).write_bytes(content)
        _records(tmp)
        for name in files:
            (Path(tmp) / name).replace(dest / name)
    return dest


def _records(dest):
    records = loadmat(Path(dest) / "mill.mat", variable_names=["mill"], squeeze_me=True)["mill"]
    if not set((*FIELDS.values(), *CHANNELS)).issubset(records.dtype.names or ()):
        raise ValueError("champs mill incomplets")
    return records.reshape(-1)


def _scalar(value):
    values = np.asarray(value).reshape(-1)
    if not len(values):
        return np.nan
    if len(values) != 1:
        raise ValueError("scalaire attendu")
    return float(values[0])


def load_runs(dest):
    records = _records(dest)
    frame = pd.DataFrame(
        {key: [_scalar(value) for value in records[field]] for key, field in FIELDS.items()}
    )
    for key in ("case", "run"):
        if not (frame[key] % 1 == 0).all():
            raise ValueError(f"identifiant invalide : {key}")
        frame[key] = frame[key].astype(int)
    if frame.duplicated(["case", "run"]).any():
        raise ValueError("couple case/run ambigu")
    return frame


def load_run_signals(dest, case, run):
    records = _records(dest)
    matches = [
        row for row in records if _scalar(row["case"]) == case and _scalar(row["run"]) == run
    ]
    if len(matches) != 1:
        raise ValueError("couple case/run absent ou ambigu")
    return {name: np.asarray(matches[0][name], dtype=float).reshape(-1).copy() for name in CHANNELS}


def summary(dest):
    frame = load_runs(dest)
    return ReportEnvelope(
        source=Source.NASA,
        data_sha256=hashlib.sha256((Path(dest) / "mill.mat").read_bytes()).hexdigest(),
        seed=None,
        git_commit=current_git_commit(),
        versions=collect_versions(),
        config={"url": URL, "channels": CHANNELS},
        partitions={"group": "case"},
        metrics={
            "cases": int(frame.case.nunique()),
            "runs": len(frame),
            "measured": int(frame.vb_mm.notna().sum()),
            "table": frame.groupby("case")
            .vb_mm.agg(["size", "count"])
            .reset_index()
            .to_dict("records"),
        },
        limitations=[
            "Conditions variables par cas. Les runs de cas différents ne constituent pas une série unique.",
            "Usure VB absente conservée nulle, sans imputation.",
        ],
    )


def _run(args):
    try:
        dest = download_nasa(args.dest, args.archive)
        report = summary(dest)
        report.write(args.out)
        print(args.out)
    except (OSError, ValueError, KeyError, httpx.HTTPError, zipfile.BadZipFile) as exc:
        print(f"NASA Milling : {exc}", file=sys.stderr)
        return 1
    return 0


def add_commands(datasets):
    parser = datasets.add_parser("nasa").add_subparsers(required=True).add_parser("download")
    parser.add_argument("--dest", type=Path, default=DEFAULT)
    parser.add_argument("--archive", type=Path, help="archive NASA externe déjà téléchargée")
    parser.add_argument("--out", type=Path, default=Path("artifacts/reports/runs_summary.json"))
    parser.set_defaults(func=_run)
