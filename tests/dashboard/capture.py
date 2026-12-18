"""Optional visual acceptance against a live local C21 replay, using Playwright."""

import os
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import sync_playwright

PAGES = {
    "Atelier": "atelier",
    "Qualité": "qualite",
    "Décisions": "decisions",
    "Études": "etudes",
    "Données": "donnees",
}


def latest(path):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        return db.execute("""SELECT r.run_id,a.id FROM replay r JOIN audit a ON r.entry=a.id
            WHERE a.path='/v1/cycles' AND a.status=200 ORDER BY a.id DESC LIMIT 1""").fetchone()


def capture():
    audit = Path(os.environ.get("FORGE_AUDIT", "artifacts/audit.sqlite"))
    first = latest(audit)
    if first is None:
        raise RuntimeError("aucun cycle de rejeu")
    dest = Path("docs/evidence/C22")
    with TemporaryDirectory(dir=dest) as work, sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": 1366, "height": 920}, locale="fr-FR")
        page.goto("http://127.0.0.1:8501")
        for title, filename in PAGES.items():
            page.get_by_text(title, exact=True).first.click()
            page.get_by_role("heading", name=title, exact=True).wait_for()
            selector = "stPlotlyChart" if title in ("Atelier", "Qualité") else "stDataFrame"
            page.get_by_test_id(selector).first.wait_for()
            page.get_by_text("aucune donnée NTN", exact=False).first.wait_for()
            if page.get_by_test_id("stException").count():
                raise RuntimeError(title)
            page.screenshot(
                path=Path(work) / f"{filename}.png", full_page=True, animations="disabled"
            )
        browser.close()
        deadline = time.monotonic() + 15
        while latest(audit) == first and time.monotonic() < deadline:
            time.sleep(0.25)
        end = latest(audit)
        if not end or end[0] != first[0] or end[1] <= first[1]:
            raise RuntimeError("le même rejeu doit avancer pendant les captures")
        for image in Path(work).glob("*.png"):
            image.replace(dest / image.name)


if __name__ == "__main__":
    capture()
