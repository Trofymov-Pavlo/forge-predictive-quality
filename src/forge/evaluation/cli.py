"""``forge report table <report.json>``: Markdown table generated from a report."""

import sys

from pydantic import ValidationError

from forge.evaluation import report_build


def _table(args) -> int:
    from forge.evaluation.reports import read_report, report_table

    try:
        report = read_report(args.report)
    except (OSError, ValidationError) as error:
        print(f"{args.report}: rapport illisible : {error}", file=sys.stderr)
        return 2
    print(report_table(report, key=args.key), end="")
    return 0


def register(subparsers):
    parser = subparsers.add_parser("report", help="rapports JSON (ReportEnvelope)")
    commands = parser.add_subparsers(dest="report_command", metavar="<action>", required=True)
    table = commands.add_parser("table", help="tableau Markdown depuis un rapport")
    table.add_argument("report", help="fichier JSON ReportEnvelope")
    table.add_argument("--key", default="table", help="clé de metrics contenant les lignes")
    table.set_defaults(func=_table)
    report_build.register(commands)
