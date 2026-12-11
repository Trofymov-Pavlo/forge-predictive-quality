"""Metadata of every SIM feature: unit, group, physical rationale, availability rule.

``docs/FEATURES.md`` is generated from this list (``forge features doc``).
Groups drive the ablation of C10: ``signal`` (this cycle's acquisition),
``context`` (settings, material, machine state since the last events) and
``lagged_measurement`` (results of earlier parts, as available at ``end_ts``).
"""

from dataclasses import dataclass

from forge.features.signal import SIM_VIBRATION_BANDS


@dataclass(frozen=True)
class FeatureSpec:
    name: str
    unit: str
    group: str
    rationale: str
    availability: str


SIGNAL, CONTEXT, LAGGED = "signal", "context", "lagged_measurement"
OWN_CYCLE = "acquisition du cycle, disponible à end_ts"
CYCLE_ROW = "journal machine du cycle, connu à end_ts"
EVENTS = "événements de ts ≤ end_ts"
MEASURED = "mesures valides de measured_ts ≤ end_ts, même machine"

_bands = [
    FeatureSpec(
        f"vib_band_{name}",
        "g²",
        SIGNAL,
        {
            "rotation": "harmoniques de rotation broche ; balourd, arête ébréchée (choc à chaque tour)",
            "mid": "bande intermédiaire, sans phénomène attendu : témoin du bruit de fond",
            "chatter": "bande de broutage (≈ 300 Hz) : instabilité de coupe, circularité et Ra dégradées",
            "high": "haute fréquence : frottement de dépouille avec l'usure",
        }[name],
        OWN_CYCLE,
    )
    for name in SIM_VIBRATION_BANDS
]

FEATURES: tuple[FeatureSpec, ...] = (
    # ---- signal: this cycle's acquisition
    FeatureSpec(
        "power_mean_w",
        "W",
        SIGNAL,
        "puissance de coupe : croît avec l'usure (frottement) et la dureté",
        OWN_CYCLE,
    ),
    FeatureSpec(
        "power_std_w", "W", SIGNAL, "fluctuation de puissance : instabilité de coupe", OWN_CYCLE
    ),
    FeatureSpec("power_rms_w", "W", SIGNAL, "puissance efficace de la passe", OWN_CYCLE),
    FeatureSpec(
        "power_peak_w", "W", SIGNAL, "pic de puissance : engagement brutal, matière dure", OWN_CYCLE
    ),
    FeatureSpec(
        "power_energy_kj", "kJ", SIGNAL, "énergie de la passe enregistrée ∫P dt", OWN_CYCLE
    ),
    FeatureSpec(
        "vib_mean_g", "g", SIGNAL, "décalage du capteur ; doit rester proche de 0", OWN_CYCLE
    ),
    FeatureSpec("vib_std_g", "g", SIGNAL, "niveau vibratoire hors composante continue", OWN_CYCLE),
    FeatureSpec(
        "vib_rms_g", "g", SIGNAL, "niveau vibratoire : croît avec l'usure et le broutage", OWN_CYCLE
    ),
    FeatureSpec("vib_peak_g", "g", SIGNAL, "pic d'accélération : chocs (ébréchure)", OWN_CYCLE),
    FeatureSpec(
        "vib_crest_factor",
        "—",
        SIGNAL,
        "pic / RMS : élevé pour des impulsions (arête ébréchée)",
        OWN_CYCLE,
    ),
    FeatureSpec("vib_kurtosis", "—", SIGNAL, "aplatissement en excès : impacts répétés", OWN_CYCLE),
    FeatureSpec("vib_skewness", "—", SIGNAL, "asymétrie : impacts dans un seul sens", OWN_CYCLE),
    FeatureSpec(
        "vib_dominant_hz",
        "Hz",
        SIGNAL,
        "fréquence dominante : broutage si proche de 300 Hz",
        OWN_CYCLE,
    ),
    FeatureSpec(
        "vib_centroid_hz",
        "Hz",
        SIGNAL,
        "centre de gravité du spectre : glisse vers le haut avec l'usure",
        OWN_CYCLE,
    ),
    *_bands,
    FeatureSpec(
        "signal_missing",
        "0/1",
        SIGNAL,
        "acquisition absente : les variables de signal sont nulles",
        OWN_CYCLE,
    ),
    FeatureSpec(
        "signal_degraded",
        "0/1",
        SIGNAL,
        "voie figée ou saturée : variables de signal nulles",
        OWN_CYCLE,
    ),
    # ---- context: settings, material, state since events
    FeatureSpec(
        "setpoint_offset_um",
        "µm",
        CONTEXT,
        "compensation active : décale directement la cote",
        CYCLE_ROW,
    ),
    FeatureSpec(
        "material_hrc_cert",
        "HRC",
        CONTEXT,
        "dureté certifiée du lot : usure plus rapide, déflexion",
        CYCLE_ROW,
    ),
    FeatureSpec("spindle_speed_rpm", "tr/min", CONTEXT, "consigne : vitesse de coupe", CYCLE_ROW),
    FeatureSpec(
        "feed_mm_rev", "mm/tr", CONTEXT, "consigne : rugosité théorique f²/(32 r)", CYCLE_ROW
    ),
    FeatureSpec("cycle_time_s", "s", CONTEXT, "durée mesurée du cycle", CYCLE_ROW),
    FeatureSpec(
        "coolant_temp_c",
        "°C",
        CONTEXT,
        "liquide de coupe : suit l'état thermique, défaut de refroidissement",
        CYCLE_ROW,
    ),
    FeatureSpec("ambient_temp_c", "°C", CONTEXT, "atelier ; nulle sans capteur (M3)", CYCLE_ROW),
    FeatureSpec(
        "parts_since_tool_change",
        "pièces",
        CONTEXT,
        "rang sur la plaquette : proxy direct de l'usure VB",
        EVENTS,
    ),
    FeatureSpec(
        "minutes_since_tool_change",
        "min",
        CONTEXT,
        "temps depuis le changement de plaquette ; nul avant le premier vu",
        EVENTS,
    ),
    FeatureSpec(
        "energy_since_tool_change_kj",
        "kJ",
        CONTEXT,
        "énergie cumulée des passes enregistrées depuis le changement : proxy d'usure",
        EVENTS,
    ),
    FeatureSpec(
        "missing_signal_cycles_since_tool_change",
        "cycles",
        CONTEXT,
        "cycles sans acquisition depuis le changement (énergie sous-estimée d'autant)",
        EVENTS,
    ),
    FeatureSpec(
        "minutes_since_start",
        "min",
        CONTEXT,
        "depuis le démarrage ou la dernière reprise : état thermique",
        EVENTS,
    ),
    FeatureSpec(
        "minutes_since_warmup",
        "min",
        CONTEXT,
        "depuis le démarrage du jour : montée thermique",
        EVENTS,
    ),
    FeatureSpec(
        "minutes_since_offset_correction",
        "min",
        CONTEXT,
        "depuis la dernière correction d'offset",
        EVENTS,
    ),
    FeatureSpec(
        "last_offset_correction_um", "µm", CONTEXT, "valeur de la dernière correction", EVENTS
    ),
    # ---- lagged measurements: available results of earlier parts
    FeatureSpec(
        "last_meas_bore_um_1",
        "µm",
        LAGGED,
        "dernière cote mesurée disponible : niveau récent du procédé",
        MEASURED,
    ),
    FeatureSpec(
        "last_meas_bore_um_2", "µm", LAGGED, "avant-dernière cote mesurée disponible", MEASURED
    ),
    FeatureSpec(
        "last_meas_bore_um_3", "µm", LAGGED, "antépénultième cote mesurée disponible", MEASURED
    ),
    FeatureSpec(
        "last_meas_age_min",
        "min",
        LAGGED,
        "âge de la dernière mesure (end_ts − measured_ts)",
        MEASURED,
    ),
    FeatureSpec(
        "last_meas_parts_ago",
        "pièces",
        LAGGED,
        "pièces produites depuis la pièce mesurée : usure accumulée depuis",
        MEASURED,
    ),
    FeatureSpec(
        "last_meas_same_insert",
        "0/1",
        LAGGED,
        "la pièce mesurée a-t-elle été faite avec la plaquette active",
        MEASURED,
    ),
    FeatureSpec(
        "offset_change_since_last_meas_um",
        "µm",
        LAGGED,
        "correction appliquée depuis la pièce mesurée : à ajouter à sa cote",
        MEASURED,
    ),
    FeatureSpec(
        "meas_ewma_um",
        "µm",
        LAGGED,
        "moyenne exponentielle (α = 0,3) des cotes mesurées disponibles",
        MEASURED,
    ),
)

FEATURE_NAMES = tuple(f.name for f in FEATURES)
FEATURE_GROUPS: dict[str, tuple[str, ...]] = {
    group: tuple(f.name for f in FEATURES if f.group == group)
    for group in (SIGNAL, CONTEXT, LAGGED)
}
ID_COLUMNS = ("cycle_id", "machine_id", "end_ts", "signal_status")


class FeatureMetadata:
    """Feature specs as a table, and the generated part of ``docs/FEATURES.md``."""

    def __init__(self, specs: tuple[FeatureSpec, ...] = FEATURES):
        self.specs = specs

    def __iter__(self):
        return iter(self.specs)

    def __len__(self):
        return len(self.specs)

    def names(self, group: str | None = None) -> list[str]:
        return [f.name for f in self.specs if group is None or f.group == group]

    def to_frame(self):
        import pandas as pd

        return pd.DataFrame([vars(f) for f in self.specs])

    def to_markdown(self) -> str:
        lines = []
        for group in (SIGNAL, CONTEXT, LAGGED):
            lines += [
                f"### Groupe `{group}`",
                "",
                "| Variable | Unité | Justification physique | Disponibilité |",
                "|---|---|---|---|",
            ]
            lines += [
                f"| `{f.name}` | {f.unit} | {f.rationale} | {f.availability} |"
                for f in self.specs
                if f.group == group
            ]
            lines.append("")
        return "\n".join(lines)
