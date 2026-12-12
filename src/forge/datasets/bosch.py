"""Bosch CNC milling vibrations (card C05). Source: BOSCH, real data, CC-BY-4.0.

Tnani, Feil, Diepold, Procedia CIRP 107 (2022) 131-136, doi:10.1016/j.procir.2022.04.022.

The files of one pinned commit are downloaded one by one, so an interrupted
download resumes. The first download checks each file against the git object id
of the pinned commit and writes the versioned SHA-256 manifest; afterwards the
manifest is the only reference, checked at every use. A missing or altered file
is an error: nothing is ever replaced by simulated data.
"""

import hashlib
import io
import re
import sys
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import h5py
import httpx
import numpy as np
import pandas as pd

COMMIT = "d60581d6a3ab6015dcc5488c3d76112bb8e1bcb1"
REPOSITORY = "boschresearch/CNC_Machining"
RAW_URL = f"https://raw.githubusercontent.com/{REPOSITORY}/{COMMIT}/"
TREE_URL = f"https://api.github.com/repos/{REPOSITORY}/git/trees/{COMMIT}?recursive=1"
MANIFEST = Path(__file__).with_name("manifests") / "bosch_cnc.sha256"
SAMPLING_HZ = 2000
H5_KEY = "vibration_data"  # utils/data_loader_utils.py of the Bosch repository
FILE_PATTERN = re.compile(
    r"^data/(?P<machine>M\d\d)/(?P<operation>OP\d\d)/(?P<label>good|bad)/"
    r"(?P=machine)_(?P<timeframe>[A-Z][a-z]{2}_\d{4})_(?P=operation)_\d{3}\.h5$"
)
ATTEMPTS = 4


class BoschError(RuntimeError):
    """Download, integrity or content problem with the BOSCH data."""


def git_blob_sha1(content: bytes) -> str:
    """Object id git gives to a file with this content."""
    return hashlib.sha1(b"blob %d\0" % len(content) + content).hexdigest()


def _sha256(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


# ====================================================================== network


def _get(client: httpx.Client, url: str) -> httpx.Response:
    for attempt in range(1, ATTEMPTS + 1):
        try:
            response = client.get(url)
            response.raise_for_status()
            return response
        except httpx.HTTPError as error:
            if attempt == ATTEMPTS:
                raise BoschError(f"téléchargement impossible ({url}) : {error}") from error
            time.sleep(2**attempt)


def _listing(client: httpx.Client) -> dict[str, str]:
    """``{path: git object id}`` of the data files of the pinned commit."""
    tree = _get(client, TREE_URL).json()
    if tree.get("truncated"):
        raise BoschError("liste des fichiers tronquée par l'API GitHub")
    return {e["path"]: e["sha"] for e in tree["tree"] if FILE_PATTERN.match(e["path"])}


# ====================================================================== manifest


def read_manifest(manifest: Path = MANIFEST) -> dict[str, str]:
    """``{relative path: sha256}`` in ``sha256sum`` format."""
    if not Path(manifest).is_file():
        raise BoschError(f"manifeste absent : {manifest} (lancer le téléchargement)")
    entries = {}
    for line in Path(manifest).read_text(encoding="utf-8").splitlines():
        digest, path = line.split("  ", 1)
        entries[path] = digest
    return entries


def download_bosch(
    dest: str | Path,
    manifest: Path = MANIFEST,
    fetch: Callable[[str], bytes] | None = None,
    listing: Callable[[], dict[str, str]] | None = None,
    jobs: int = 8,
) -> dict:
    """Fetch the files that are missing or differ; returns counts, bytes and seconds."""
    dest, manifest = Path(dest), Path(manifest)
    started = time.perf_counter()
    with httpx.Client(timeout=120, follow_redirects=True) as client:
        fetch = fetch or (lambda path: _get(client, RAW_URL + path).content)
        first = not manifest.is_file()
        expected = (listing or (lambda: _listing(client)))() if first else read_manifest(manifest)

        def matches(content: bytes, reference: str) -> bool:
            actual = git_blob_sha1(content) if first else hashlib.sha256(content).hexdigest()
            return actual == reference

        def one(item) -> tuple[str, str, int]:
            path, reference = item
            target = dest / path
            if target.is_file():
                content = target.read_bytes()
                if matches(content, reference):
                    return path, hashlib.sha256(content).hexdigest(), 0
            content = fetch(path)
            if not matches(content, reference):
                raise BoschError(f"{path} : contenu différent du commit épinglé {COMMIT[:12]}")
            target.parent.mkdir(parents=True, exist_ok=True)
            partial = target.with_suffix(".part")
            partial.write_bytes(content)
            partial.replace(target)
            return path, hashlib.sha256(content).hexdigest(), len(content)

        pool = ThreadPoolExecutor(max_workers=jobs)
        try:
            results = list(pool.map(one, sorted(expected.items())))
        finally:
            pool.shutdown(cancel_futures=True)  # first error: do not fetch the rest
    if first:
        manifest.parent.mkdir(parents=True, exist_ok=True)
        lines = "".join(f"{digest}  {path}\n" for path, digest, _ in results)
        manifest.write_text(lines, encoding="utf-8")
    return {
        "files": len(results),
        "downloaded": sum(size > 0 for *_, size in results),
        "downloaded_bytes": sum(size for *_, size in results),
        "seconds": time.perf_counter() - started,
    }


def verify_bosch(dest: str | Path, manifest: Path = MANIFEST) -> dict[str, str]:
    """Check every file of the manifest; returns it, or raises with what is wrong."""
    dest, entries = Path(dest), read_manifest(manifest)
    missing = [p for p in entries if not (dest / p).is_file()]
    present = [p for p in entries if p not in set(missing)]
    with ThreadPoolExecutor() as pool:
        digests = pool.map(lambda p: _sha256(dest / p), present)
        corrupted = [p for p, d in zip(present, digests, strict=True) if d != entries[p]]
    if missing or corrupted:
        examples = ", ".join((missing + corrupted)[:3])
        raise BoschError(
            f"données BOSCH invalides dans {dest} : {len(missing)} manquant(s), "
            f"{len(corrupted)} corrompu(s), dont {examples}"
        )
    return entries


# ====================================================================== index


def _describe(dest: Path, path: str, digest: str) -> dict:
    parts = FILE_PATTERN.match(path)
    if parts is None:
        raise BoschError(f"nom de fichier inattendu : {path}")
    with h5py.File(dest / path, "r") as handle:
        if H5_KEY not in handle:
            raise BoschError(f"{path} : clé HDF5 {H5_KEY!r} absente")
        shape = handle[H5_KEY].shape
    if len(shape) != 2 or shape[1] != 3:
        raise BoschError(f"{path} : forme {shape}, attendu (n, 3)")
    return {
        "file": path,
        **parts.groupdict(),
        # month named in the file, used to order the periods (see docs/data/BOSCH.md)
        "period_start": pd.to_datetime(parts["timeframe"], format="%b_%Y"),
        "n_samples": int(shape[0]),
        "duration_s": shape[0] / SAMPLING_HZ,
        "bytes": (dest / path).stat().st_size,
        "sha256": digest,
    }


class BoschIndex:
    """One row per file, cached in ``<dest>/index.parquet``."""

    @staticmethod
    def load(dest: str | Path, manifest: Path = MANIFEST) -> pd.DataFrame:
        dest = Path(dest)
        entries = verify_bosch(dest, manifest)
        cache = dest / "index.parquet"
        index = pd.read_parquet(cache) if cache.is_file() else None
        if index is None or dict(zip(index["file"], index["sha256"], strict=True)) != entries:
            index = pd.DataFrame([_describe(dest, p, d) for p, d in sorted(entries.items())])
            index.to_parquet(cache, index=False)
        return index.assign(path=[str(dest / p) for p in index["file"]])


def load_signal(row) -> np.ndarray:
    """Signal ``(n, 3)`` float32 of one index row (X, Y, Z), after checking the file."""
    content = Path(row["path"]).read_bytes()
    if hashlib.sha256(content).hexdigest() != row["sha256"]:
        raise BoschError(f"fichier corrompu : {row['path']}")
    with h5py.File(io.BytesIO(content), "r") as handle:
        return handle[H5_KEY][:].astype(np.float32)


# ====================================================================== summary and data sheet


def _counts(index: pd.DataFrame, column: str) -> list[dict]:
    rows = []
    for key, group in index.groupby(column, sort=False):
        bad = int((group["label"] == "bad").sum())
        rows.append(
            {
                column: key,
                "good": len(group) - bad,
                "bad": bad,
                "durée médiane (s)": round(float(group["duration_s"].median()), 1),
                "durée totale (h)": round(float(group["duration_s"].sum()) / 3600, 2),
            }
        )
    return rows


def _table(rows: list[dict]) -> str:
    head = list(rows[0])
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    lines += ["| " + " | ".join(str(row[k]) for k in head) + " |" for row in rows]
    return "\n".join(lines)


def data_sheet(report) -> str:
    metrics, totals = report.metrics, report.metrics["totals"]
    limitations = "\n".join(f"- {item}" for item in report.limitations)
    return f"""# Données BOSCH : vibrations de fraisage en production

<!-- Généré par `forge datasets bosch summary` ; ne pas modifier à la main. -->

Source : **BOSCH** (données réelles, non simulées) · empreinte du manifeste \
`{report.data_sha256[:12]}`

## Provenance

- Dépôt : <https://github.com/{REPOSITORY}>, commit `{COMMIT}`.
- Licence des données : **CC-BY-4.0** (Robert Bosch GmbH). Ce dépôt ne les redistribue pas.
- Citation : Tnani, Feil, Diepold. *Smart Data Collection System for Brownfield CNC Milling \
Machines: A New Benchmark Dataset for Data-Driven Machine Monitoring*. Procedia CIRP 107 (2022) \
131–136, doi:10.1016/j.procir.2022.04.022.
- Format : un fichier HDF5 par processus, clé `{H5_KEY}`, tableau `(n, 3)` (axes X, Y, Z), \
{SAMPLING_HZ} Hz. L'étiquette `good`/`bad` porte sur le processus entier.

## Contenu

| Total | Anomalies | Durée | Taille |
|---|---|---|---|
| {totals["files"]} fichiers | {totals["bad"]} `bad` | {totals["hours"]:.1f} h | \
{totals["bytes"] / 1e6:.0f} Mo |

### Par machine

{_table(metrics["by_machine"])}

### Par opération

{_table(metrics["by_operation"])}

### Par période

{_table(metrics["by_timeframe"])}

## Utilisation

```sh
uv run forge datasets bosch download --dest data/external/bosch_cnc
uv run forge datasets bosch verify --dest data/external/bosch_cnc
```

## Limites

{limitations}
"""


def write_summary(dest, report_path, sheet_path, manifest: Path = MANIFEST):
    """Index the data, write the JSON report and generate the data sheet from it."""
    from forge.contracts import ReportEnvelope, Source, collect_versions, current_git_commit

    index = BoschIndex.load(dest, manifest)
    ordered = index.sort_values(["period_start", "file"])
    report = ReportEnvelope(
        source=Source.BOSCH,
        data_sha256=_sha256(Path(manifest)),
        seed=None,
        git_commit=current_git_commit(),
        versions=collect_versions(),
        config={"repository": REPOSITORY, "commit": COMMIT, "sampling_hz": SAMPLING_HZ},
        partitions={},
        metrics={
            "totals": {
                "files": len(index),
                "bad": int((index["label"] == "bad").sum()),
                "hours": float(index["duration_s"].sum()) / 3600,
                "bytes": int(index["bytes"].sum()),
            },
            "by_machine": _counts(index, "machine"),
            "by_operation": _counts(index.sort_values("operation"), "operation"),
            "by_timeframe": _counts(ordered, "timeframe"),
        },
        limitations=[
            "Peu d'anomalies, et leur nature n'est pas détaillée fichier par fichier.",
            "Les opérations diffèrent (outil, durée, niveau de vibration) : les comparer entre "
            "elles n'a pas de sens sans conditionner sur l'opération.",
            "Le dépôt ne dit pas si le mois du nom de fichier ouvre ou ferme la période de six "
            "mois : `period_start` (1er jour de ce mois) sert à ordonner, pas à dater.",
            "Ni conditions de coupe, ni mesures dimensionnelles, ni usure d'outil : ces données "
            "ne valident aucune prédiction de cote.",
        ],
    )
    report.write(report_path)
    Path(sheet_path).parent.mkdir(parents=True, exist_ok=True)
    Path(sheet_path).write_text(data_sheet(report), encoding="utf-8")
    return report


# ====================================================================== CLI


def _cli(args) -> int:
    try:
        if args.action == "download":
            done = download_bosch(args.dest, jobs=args.jobs)
            print(
                f"BOSCH : {done['files']} fichiers, {done['downloaded']} téléchargés "
                f"({done['downloaded_bytes'] / 1e6:.0f} Mo) en {done['seconds']:.0f} s"
            )
        elif args.action == "verify":
            print(f"BOSCH : {len(verify_bosch(args.dest))} fichiers conformes au manifeste")
        else:
            write_summary(args.dest, args.report, args.sheet)
            print(f"{args.report}\n{args.sheet}")
    except (BoschError, OSError) as error:
        print(f"forge datasets bosch {args.action} : {error}", file=sys.stderr)
        return 2
    return 0


def add_commands(datasets):
    parser = datasets.add_parser("bosch", help="vibrations réelles de fraisage (CC-BY-4.0)")
    actions = parser.add_subparsers(dest="action", metavar="<action>", required=True)
    for name, text in (
        ("download", "télécharger le commit épinglé (reprise possible)"),
        ("verify", "vérifier les sommes de contrôle"),
        ("summary", "rapport des comptes et fiche de données"),
    ):
        action = actions.add_parser(name, help=text)
        action.add_argument("--dest", default="data/external/bosch_cnc")
        action.set_defaults(func=_cli)
        if name == "download":
            action.add_argument("--jobs", type=int, default=8)
        if name == "summary":
            action.add_argument("--report", default="artifacts/reports/bosch_index.json")
            action.add_argument("--sheet", default="docs/data/BOSCH.md")
