"""Release gate: refuse a test report with skips, failures, errors or no tests."""

import sys
import xml.etree.ElementTree as ET


def check(path):
    root = ET.parse(path).getroot()
    cases = list(root.iter("testcase"))
    failures = [
        case
        for case in cases
        if any(case.find(tag) is not None for tag in ("skipped", "failure", "error"))
    ]
    if not cases or failures:
        raise ValueError(f"Validation incomplète : {len(cases)} cas, {len(failures)} non réussis")
    print(f"Validation complète : {len(cases)} tests, aucun saut/échec/erreur")


if __name__ == "__main__":
    check(sys.argv[1])
