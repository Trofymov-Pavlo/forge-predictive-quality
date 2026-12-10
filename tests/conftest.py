"""Suite-wide rules: an ``external`` test never ends as a skip.

A selected ``external`` test whose data is missing must fail, so that a run
without data cannot pass as a validation. Any skip raised inside such a test
(``pytest.skip``, ``importorskip``) is turned into a failure.
"""

import pytest

pytest_plugins = ["pytester"]


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item, call):
    report = yield
    if report.skipped and item.get_closest_marker("external") is not None:
        report.outcome = "failed"
        report.longrepr = (
            f"Test external sauté ({report.longrepr}) : les données externes sont "
            "requises ; télécharger les jeux BOSCH/NASA ou désélectionner -m external."
        )
    return report
