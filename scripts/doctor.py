"""Dependency preflight; a missing mandatory package makes the command fail.

``--external`` also checks that the downloaded BOSCH and NASA datasets exist.
"""

import importlib
import platform
import sys
from importlib.metadata import version
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# import name -> distribution name
REQUIRED = {
    "numpy": "numpy",
    "pandas": "pandas",
    "pyarrow": "pyarrow",
    "duckdb": "duckdb",
    "scipy": "scipy",
    "sklearn": "scikit-learn",
    "torch": "torch",
    "h5py": "h5py",
    "pydantic": "pydantic",
    "yaml": "pyyaml",
    "fastapi": "fastapi",
    "uvicorn": "uvicorn",
    "httpx": "httpx",
    "streamlit": "streamlit",
    "plotly": "plotly",
    "onnx": "onnx",
    "onnxruntime": "onnxruntime",
    "pytest": "pytest",
    "hypothesis": "hypothesis",
    "forge": "forge",
}

EXTERNAL = {
    "BOSCH": ROOT / "data/external/bosch_cnc",
    "NASA": ROOT / "data/external/nasa_milling",
}


def check_external():
    failures = []
    for source, path in EXTERNAL.items():
        if path.is_dir() and any(path.iterdir()):
            print(f"OK données {source} : {path.relative_to(ROOT)}")
        else:
            failures.append(f"données {source} absentes : {path.relative_to(ROOT)}")
    return failures


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    failures = []
    print(f"Python {sys.version.split()[0]} · {platform.system()} {platform.machine()}")
    if not (3, 12) <= sys.version_info[:2] < (3, 14):
        failures.append("Python 3.12 ou 3.13 requis")
    for module, distribution in REQUIRED.items():
        try:
            importlib.import_module(module)
            print(f"OK {distribution} {version(distribution)}")
        except (ImportError, OSError, RuntimeError, SystemError) as error:
            failures.append(f"{distribution}: {error}")
    if "torch" not in [f.split(":")[0] for f in failures]:
        import torch

        print(f"   torch CUDA compilé : {torch.version.cuda or 'non (CPU)'}")
    if "--external" in argv:
        failures += check_external()
    for failure in failures:
        print(f"ERREUR {failure}", file=sys.stderr)
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
