"""Local SIM registry. Load only trusted registries: checksums do not authenticate joblib."""

import hashlib
import io
import json
import re
from dataclasses import replace
from pathlib import Path
from tempfile import NamedTemporaryFile

import joblib

from forge.config import Scenario
from forge.decision.policy import DecisionParams, DecisionRecord, decide
from forge.decision.runs import ForgePolicy
from forge.sim.line import CycleOutput

ROOT = Path("artifacts/models")
VERSION = 1
IDENTIFIER = re.compile("[0-9a-f]{64}")


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def identifier(metadata: dict) -> str:
    return digest(json.dumps(metadata, sort_keys=True, allow_nan=False).encode())


def resolve(name: str, root: Path = ROOT) -> Path:
    if name == "current":
        name = (root / "current").read_text().strip()
    if not IDENTIFIER.fullmatch(name):
        raise ValueError("identifiant de paquet invalide")
    return root / name


def verified(path: Path):
    """Check all bytes before deserializing. Bind the manifest to its directory name."""
    if path.is_symlink() or not IDENTIFIER.fullmatch(path.name):
        raise ValueError("chemin de paquet invalide")
    manifest = json.loads((path / "manifest.json").read_text())
    if not isinstance(manifest, dict) or manifest.get("schema_version") != VERSION:
        raise ValueError("schema_version incompatible")
    metadata = manifest.copy()
    if metadata.pop("bundle_id", None) != path.name or identifier(metadata) != path.name:
        raise ValueError("empreinte du manifeste invalide")
    expected = {"models.joblib", "MODEL.md"}
    if set(metadata["files"]) != expected or {p.name for p in path.iterdir()} != expected | {
        "manifest.json"
    }:
        raise ValueError("contenu du paquet invalide")
    contents = {}
    for name in expected:
        component = path / name
        if component.is_symlink() or not component.is_file():
            raise ValueError(f"composant invalide : {name}")
        contents[name] = component.read_bytes()
        if digest(contents[name]) != metadata["files"][name]:
            raise ValueError(f"empreinte invalide : {name}")
    return manifest, contents["models.joblib"]


class Bundle:
    """One independent stream per load. Feed finished cycles in chronological order."""

    def __init__(self, manifest, models):
        self.manifest = manifest
        self.bundle_id = manifest["bundle_id"]
        self.models = models
        self.scenario = Scenario.model_validate(manifest["config"]["scenario"])
        self.params = DecisionParams.model_validate(manifest["config"]["decision"])
        self.run = ForgePolicy(models, self.params).new_run(self.scenario)

    @classmethod
    def load(cls, path: str | Path):
        manifest, payload = verified(Path(path))
        return cls(manifest, joblib.load(io.BytesIO(payload)))

    def score_cycle(self, output: CycleOutput) -> DecisionRecord:
        """Observe actual events only. Recommendations are not assumed to be executed."""
        visible = replace(output, truth={})
        row = self.run.observe(visible)
        inference = self.models.infer([row])[0]
        context = self.run.context(visible, row, inference)
        return DecisionRecord.build(context, decide(context, self.params), self.bundle_id)


def current_bundle(root: Path = ROOT) -> Bundle:
    return Bundle.load(resolve("current", root))


def promote(name: str, root: Path = ROOT):
    path = resolve(name, root)
    Bundle.load(path)
    with NamedTemporaryFile(dir=root, mode="w", delete=False) as pointer:
        pointer.write(path.name + "\n")
    try:
        Path(pointer.name).replace(root / "current")
    finally:
        Path(pointer.name).unlink(missing_ok=True)
