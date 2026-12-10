"""Single source of truth for the curated tables.

Every table is a list of ``Column`` plus its key. Units live in column names
(``_um``, ``_s``, ``_hz``...). Timestamps are ``timestamp[us, UTC]``. The SIM
``truth`` table is hidden ground truth: its value columns must never appear in
another table, so that no model can read it through a curated table.
"""

from dataclasses import dataclass

import pyarrow as pa

SCHEMA_VERSION = 1

DTYPES = {
    "string": pa.string(),
    "float64": pa.float64(),
    "bool": pa.bool_(),
    "timestamp": pa.timestamp("us", tz="UTC"),
    "list_float32": pa.list_(pa.float32()),
}


@dataclass(frozen=True)
class Column:
    name: str
    dtype: str
    description: str
    unit: str = ""
    nullable: bool = False
    enum: tuple[str, ...] | None = None
    min: float | None = None
    max: float | None = None

    def __post_init__(self):
        if self.dtype not in DTYPES:
            raise ValueError(f"Type inconnu {self.dtype!r} pour {self.name}")


@dataclass(frozen=True)
class Table:
    name: str
    description: str
    columns: tuple[Column, ...]
    key: tuple[str, ...]
    unique: tuple[str, ...] = ()
    ordered_pairs: tuple[tuple[str, str], ...] = ()  # (before, after): before <= after
    sim_only: bool = False

    @property
    def column_names(self) -> list[str]:
        return [column.name for column in self.columns]

    def column(self, name: str) -> Column:
        return next(column for column in self.columns if column.name == name)


def _ts(name, description):
    return Column(name, "timestamp", description, unit="UTC")


TABLES: dict[str, Table] = {
    table.name: table
    for table in (
        Table(
            "cycles",
            "Un cycle d'usinage = une pièce. `end_ts` est l'instant de décision.",
            (
                Column("cycle_id", "string", 'Identifiant `"{machine_id}-{seq:07d}"`'),
                Column("part_id", "string", "Numéro de série de la pièce"),
                Column("machine_id", "string", "Machine de production"),
                Column("tool_id", "string", "Plaquette active"),
                Column("program_id", "string", "Référence pièce / programme"),
                Column("material_lot", "string", "Lot matière"),
                Column(
                    "material_hrc_cert",
                    "float64",
                    "Dureté du certificat matière, connue avant usinage",
                    unit="HRC",
                    min=20,
                    max=75,
                ),
                _ts("start_ts", "Début du cycle"),
                _ts("end_ts", "Fin du cycle, instant de décision"),
                Column(
                    "setpoint_offset_um",
                    "float64",
                    "Compensation active pendant le cycle",
                    unit="µm",
                    min=-500,
                    max=500,
                ),
                Column(
                    "spindle_speed_rpm", "float64", "Consigne de vitesse broche", "tr/min", min=0
                ),
                Column("feed_mm_rev", "float64", "Consigne d'avance", "mm/tr", min=0),
                Column("cycle_time_s", "float64", "Durée mesurée du cycle", "s", min=0),
                Column(
                    "coolant_temp_c",
                    "float64",
                    "Température du liquide de coupe ; absente si capteur absent",
                    "°C",
                    nullable=True,
                    min=-20,
                    max=100,
                ),
                Column(
                    "ambient_temp_c",
                    "float64",
                    "Température ambiante ; absente si capteur absent",
                    "°C",
                    nullable=True,
                    min=-20,
                    max=60,
                ),
                Column(
                    "signal_status",
                    "string",
                    "État des signaux du cycle",
                    enum=("ok", "missing", "degraded"),
                ),
            ),
            key=("cycle_id",),
            unique=("part_id",),
            ordered_pairs=(("start_ts", "end_ts"),),
        ),
        Table(
            "signals",
            "Signaux bruts d'un cycle, une ligne par voie (partitionné par machine et date).",
            (
                Column("cycle_id", "string", "Clé vers `cycles`"),
                Column(
                    "channel",
                    "string",
                    "Voie : puissance broche (250 Hz) ou accélération (1 kHz) en SIM",
                    enum=("spindle_power_w", "vib_accel_g"),
                ),
                Column("sample_rate_hz", "float64", "Fréquence d'échantillonnage", "Hz", min=0),
                Column(
                    "values",
                    "list_float32",
                    "Échantillons du cycle, finis, au moins un",
                    "unité de la voie",
                ),
            ),
            key=("cycle_id", "channel"),
        ),
        Table(
            "measurements",
            "Résultats de la machine de contrôle ; seule une pièce sur N est mesurée.",
            (
                Column("measurement_id", "string", "Identifiant de mesure"),
                Column("part_id", "string", "Pièce mesurée"),
                Column("cycle_id", "string", "Cycle qui a produit la pièce"),
                Column("station_id", "string", "Machine de contrôle"),
                _ts("measured_ts", "Instant où le résultat devient disponible"),
                Column(
                    "bore_dev_um",
                    "float64",
                    "Cote mesurée − nominale",
                    "µm",
                    min=-1000,
                    max=1000,
                ),
                Column(
                    "roundness_um", "float64", "Circularité", "µm", nullable=True, min=0, max=1000
                ),
                Column("ra_um", "float64", "Rugosité Ra", "µm", nullable=True, min=0, max=100),
                Column("gauge_status", "string", "Validité de la mesure", enum=("ok", "rejected")),
            ),
            key=("measurement_id",),
        ),
        Table(
            "events",
            "Événements machine et opérateur.",
            (
                Column("event_id", "string", "Identifiant d'événement"),
                Column("machine_id", "string", "Machine concernée"),
                _ts("ts", "Instant de l'événement"),
                Column(
                    "event_type",
                    "string",
                    "Type d'événement",
                    enum=(
                        "tool_change",
                        "offset_correction",
                        "warmup_start",
                        "stop",
                        "restart",
                        "alarm",
                    ),
                ),
                Column("tool_id", "string", "Plaquette concernée", nullable=True),
                Column(
                    "value", "float64", "Valeur associée, ex. Δ offset en µm", "", nullable=True
                ),
                Column(
                    "source",
                    "string",
                    "Origine de l'événement",
                    enum=("operator", "automatic", "policy"),
                ),
            ),
            key=("event_id",),
        ),
        Table(
            "truth",
            "Vérité cachée du simulateur : évaluation et analyse d'erreurs uniquement, "
            "jamais en entrée d'un modèle ou du service.",
            (
                Column("cycle_id", "string", "Clé vers `cycles`"),
                Column("vb_mm", "float64", "Usure en dépouille VB", "mm", min=0, max=5),
                Column("thermal_um", "float64", "Contribution thermique à la cote", "µm"),
                Column("insert_offset_um", "float64", "Décalage de position de plaquette", "µm"),
                Column(
                    "true_bore_dev_um",
                    "float64",
                    "Écart de cote réel, sans bruit de jauge",
                    "µm",
                    min=-1000,
                    max=1000,
                ),
                Column("true_roundness_um", "float64", "Circularité réelle", "µm", min=0),
                Column("true_ra_um", "float64", "Rugosité Ra réelle", "µm", min=0),
                Column("fault", "string", "Défaut actif pendant le cycle, `none` sinon"),
                Column("conforming", "bool", "Pièce conforme aux trois critères qualité"),
            ),
            key=("cycle_id",),
            sim_only=True,
        ),
    )
}


def get_table(name: str) -> Table:
    try:
        return TABLES[name]
    except KeyError:
        raise KeyError(f"Table inconnue {name!r} ; tables : {', '.join(TABLES)}") from None
