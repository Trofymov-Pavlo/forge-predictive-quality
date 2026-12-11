"""Reading and writing ``ReportEnvelope`` files, and Markdown tables from them.

Documentation tables are generated from reports (``forge report table``), so
every published number can be traced back to a JSON file and a command.
Convention: ``metrics["table"]``, when present, is a list of rows (dicts with
the same keys) rendered as one table; other metrics are flattened as
``dotted.key | value``.
"""

from pathlib import Path

from forge.contracts import ReportEnvelope


def write_report(report: ReportEnvelope, path: str | Path) -> Path:
    return report.write(path)


def read_report(path: str | Path) -> ReportEnvelope:
    return ReportEnvelope.read(path)


def _format(value) -> str:
    if isinstance(value, float):
        return f"{value:.4g}"
    if value is None:
        return "—"
    return str(value).replace("|", "\\|")


def _flatten(prefix: str, value, out: list):
    if isinstance(value, dict):
        for key, item in value.items():
            _flatten(f"{prefix}.{key}" if prefix else str(key), item, out)
    elif isinstance(value, list) and value and all(isinstance(v, dict) for v in value):
        out.append((prefix, f"{len(value)} lignes"))
    else:
        out.append(
            (
                prefix,
                _format(value) if not isinstance(value, list) else ", ".join(map(_format, value)),
            )
        )


def report_table(report: ReportEnvelope, key: str = "table") -> str:
    """Markdown: a provenance line, then the rows of ``metrics[key]`` or flattened metrics."""
    lines = [
        f"Source : **{report.source.value}** · données `{report.data_sha256[:12]}` · graine "
        f"{report.seed if report.seed is not None else '—'} · commit `{(report.git_commit or 'inconnu')[:12]}`",
        "",
    ]
    rows = report.metrics.get(key)
    if isinstance(rows, list) and rows and all(isinstance(r, dict) for r in rows):
        columns = list(dict.fromkeys(k for row in rows for k in row))
        lines.append("| " + " | ".join(columns) + " |")
        lines.append("|" + "---|" * len(columns))
        for row in rows:
            lines.append("| " + " | ".join(_format(row.get(c)) for c in columns) + " |")
    else:
        flat: list = []
        _flatten("", report.metrics, flat)
        lines += ["| Métrique | Valeur |", "|---|---|"]
        lines += [f"| {name} | {value} |" for name, value in flat]
    return "\n".join(lines) + "\n"
