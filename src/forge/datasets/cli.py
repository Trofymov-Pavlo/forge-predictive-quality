"""``forge datasets <dataset> <action>``: each dataset module adds its own sub-parser."""

from forge.datasets import bosch, nasa_milling

DATASETS = (bosch, nasa_milling)


def register(subparsers):
    parser = subparsers.add_parser("datasets", help="données réelles (BOSCH, NASA)")
    datasets = parser.add_subparsers(dest="dataset", metavar="<jeu>", required=True)
    for module in DATASETS:
        module.add_commands(datasets)
