"""Figures of the simulator, generated from a scenario output directory.

Usage: ``uv run python scripts/plot_simulator.py data/sim/demo docs/evidence/C03``

Reads ``reference/`` and ``truth/`` (analysis only: truth explains the
simulator, it never feeds a model) and writes four PNG files, each labelled
with its source (SIM) and the scenario. Values are illustrative, not NTN data.
"""

import json
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

from forge.contracts import read_table  # noqa: E402

MACHINE = "M1"


def _source(fig, manifest):
    fig.text(
        0.01,
        0.01,
        f"Source : SIM (simulateur Forge) · scénario {manifest['scenario']} · graine "
        f"{manifest['seed']} · valeurs illustratives, pas des données NTN",
        fontsize=7,
        color="#555555",
    )


def _load(data: Path):
    manifest = json.loads((data / "manifest.json").read_text(encoding="utf-8"))
    cycles = read_table("cycles", data / "reference/cycles.parquet")
    truth = read_table("truth", data / "truth/truth.parquet")
    events = read_table("events", data / "reference/events.parquet")
    measurements = read_table("measurements", data / "reference/measurements.parquet")
    frame = cycles.merge(truth, on="cycle_id").sort_values("start_ts")
    zone = manifest["calendar"]["timezone"]
    frame["local"] = frame["start_ts"].dt.tz_convert(zone)
    return manifest, frame, events, measurements, zone


def plot_wear(manifest, frame, events, out: Path):
    machine = frame[frame["machine_id"] == MACHINE].reset_index(drop=True)
    days = sorted(machine["local"].dt.date.unique())[:2]
    machine = machine[machine["local"].dt.date.isin(days)].reset_index(drop=True)
    fig, ax = plt.subplots(figsize=(9, 4))
    ax.plot(machine.index, machine["vb_mm"], lw=1, color="#1f5f99", label="VB vrai (vérité SIM)")
    changes = machine.index[machine["tool_id"] != machine["tool_id"].shift()][1:]
    for i, x in enumerate(changes):
        ax.axvline(
            x, color="#999999", lw=0.8, ls="--", label="changement de plaquette" if i == 0 else None
        )
    limit = manifest["config"]["physics"]["wear"]["vb_limit_mm"]
    ax.axhline(limit, color="#b03a2e", lw=1, label=f"critère VB = {limit} mm (ISO 3685)")
    ax.set_xlabel(f"pièce n° sur {MACHINE}, deux premiers jours")
    ax.set_ylabel("usure en dépouille VB (mm)")
    ax.set_title("Usure de plaquette par pièce")
    ax.legend(fontsize=8, loc="upper left")
    _source(fig, manifest)
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    fig.savefig(out / "sim_vb_per_part.png", dpi=110)
    plt.close(fig)


def plot_bore(manifest, frame, events, measurements, zone, out: Path):
    machine = frame[frame["machine_id"] == MACHINE]
    day = machine["local"].dt.date.min()
    machine = machine[machine["local"].dt.date == day]
    own = measurements.merge(machine[["cycle_id", "local"]], on="cycle_id")
    fig, ax = plt.subplots(figsize=(10, 4.5))
    ax.plot(
        machine["local"],
        machine["true_bore_dev_um"],
        lw=0.7,
        color="#1f5f99",
        label="écart de cote vrai",
    )
    valid = own[own["gauge_status"] == "ok"]
    rejected = own[own["gauge_status"] != "ok"]
    ax.scatter(
        valid["local"],
        valid["bore_dev_um"],
        s=14,
        color="#e67e22",
        zorder=3,
        label="pièces mesurées (1 sur N)",
    )
    if not rejected.empty:
        ax.scatter(
            rejected["local"],
            rejected["bore_dev_um"],
            s=24,
            marker="x",
            color="#7f8c8d",
            zorder=3,
            label="mesure rejetée par la jauge",
        )
    tolerance = manifest["config"]["quality"]["bore_tolerance_um"]
    ax.axhspan(
        -tolerance, tolerance, color="#2e7d32", alpha=0.07, label=f"tolérance ±{tolerance} µm"
    )
    own_events = events[events["machine_id"] == MACHINE].copy()
    own_events["local"] = own_events["ts"].dt.tz_convert(zone)
    own_events = own_events[own_events["local"].dt.date == day]
    for kind, color, label in (
        ("tool_change", "#555555", "changement de plaquette"),
        ("offset_correction", "#8e44ad", "correction d'offset"),
    ):
        for i, ts in enumerate(own_events.loc[own_events["event_type"] == kind, "local"]):
            ax.axvline(ts, color=color, lw=0.8, ls="--", label=label if i == 0 else None)
    ax.set_ylabel("cote − nominale (µm)")
    ax.set_xlabel(f"heure locale ({zone}), {MACHINE}, {day}")
    ax.set_title(
        "Écart de cote dans le temps : usure, thermique, corrections de la pratique actuelle"
    )
    ax.legend(fontsize=7, loc="lower left", ncol=2)
    ax.xaxis.set_major_formatter(matplotlib.dates.DateFormatter("%H:%M", tz=machine["local"].dt.tz))
    _source(fig, manifest)
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    fig.savefig(out / "sim_bore_over_time.png", dpi=110)
    plt.close(fig)


def _spectrum(values: np.ndarray, rate: float):
    windowed = (values - values.mean()) * np.hanning(values.size)
    return np.fft.rfftfreq(values.size, 1 / rate), np.abs(np.fft.rfft(windowed)) / values.size


def plot_spectrum(manifest, frame, data: Path, out: Path):
    ok = frame[frame["signal_status"] == "ok"]
    chatter = ok[ok["fault"] == "chatter"]
    normal = ok[ok["fault"] == "none"]
    if chatter.empty:
        raise SystemExit("aucun cycle avec broutage dans ce scénario : figure impossible")
    picked = {
        "broutage (vérité SIM)": chatter.sort_values("vb_mm").iloc[-1],
        "cycle normal, même machine": normal[
            normal["machine_id"] == chatter.iloc[-1]["machine_id"]
        ].iloc[0],
    }
    fig, ax = plt.subplots(figsize=(9, 4))
    for (label, row), color in zip(picked.items(), ("#b03a2e", "#1f5f99"), strict=True):
        day = row["local"].strftime("%Y-%m-%d")
        part = (
            data
            / "reference/signals"
            / f"machine_id={row['machine_id']}"
            / f"date={day}"
            / "part-0.parquet"
        )
        signals = read_table("signals", part)
        signal = signals[
            (signals["cycle_id"] == row["cycle_id"]) & (signals["channel"] == "vib_accel_g")
        ].iloc[0]
        freq, amp = _spectrum(np.asarray(signal["values"], dtype=float), signal["sample_rate_hz"])
        ax.plot(freq, amp, lw=0.9, color=color, label=f"{label} — {row['cycle_id']}")
    frequency = manifest["config"]["physics"]["chatter"]["frequency_hz"]
    ax.axvline(
        frequency,
        color="#777777",
        ls=":",
        lw=1,
        label=f"fréquence de broutage configurée {frequency:g} Hz",
    )
    ax.set_xlabel("fréquence (Hz)")
    ax.set_ylabel("amplitude (g)")
    ax.set_title("Spectre d'accélération sur la passe de finition")
    ax.legend(fontsize=8)
    _source(fig, manifest)
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    fig.savefig(out / "sim_chatter_spectrum.png", dpi=110)
    plt.close(fig)


def plot_thermal(manifest, frame, out: Path):
    machine = frame[frame["machine_id"] == MACHINE]
    day = machine["local"].dt.date.min()
    machine = machine[machine["local"].dt.date == day]
    fig, ax = plt.subplots(figsize=(9, 4))
    ax.plot(
        machine["local"],
        machine["thermal_um"],
        lw=1.2,
        color="#c0392b",
        label="contribution thermique vraie",
    )
    ax2 = ax.twinx()
    ax2.plot(
        machine["local"],
        machine["coolant_temp_c"],
        lw=0.6,
        color="#2874a6",
        alpha=0.6,
        label="liquide de coupe (mesuré)",
    )
    ax.set_ylabel("dilatation thermique (µm)")
    ax2.set_ylabel("température liquide (°C)")
    ax.set_xlabel(f"heure locale, {MACHINE}, {day} : démarrage 06:00, pauses, redémarrages")
    ax.set_title("Effet thermique de début d'équipe et refroidissement pendant les pauses")
    ax.xaxis.set_major_formatter(matplotlib.dates.DateFormatter("%H:%M", tz=machine["local"].dt.tz))
    lines = ax.get_legend_handles_labels()
    lines2 = ax2.get_legend_handles_labels()
    ax.legend(lines[0] + lines2[0], lines[1] + lines2[1], fontsize=8, loc="lower right")
    _source(fig, manifest)
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    fig.savefig(out / "sim_thermal_shift_start.png", dpi=110)
    plt.close(fig)


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    data, out = Path(argv[0]), Path(argv[1])
    out.mkdir(parents=True, exist_ok=True)
    manifest, frame, events, measurements, zone = _load(data)
    plot_wear(manifest, frame, events, out)
    plot_bore(manifest, frame, events, measurements, zone, out)
    plot_spectrum(manifest, frame, data, out)
    plot_thermal(manifest, frame, out)
    for path in sorted(out.glob("sim_*.png")):
        print(f"{path} ({path.stat().st_size // 1024} Kio)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
