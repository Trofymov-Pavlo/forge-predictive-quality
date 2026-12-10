"""Validate the local task board using only Python's standard library."""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATES = {"ready", "waiting", "in_progress", "blocked", "done"}


def validate_board(root=ROOT):
    document = json.loads((root / "docs/cards/board.json").read_text())
    assert document["schema_version"] == 1, "Unsupported board schema"
    cards = document["cards"]
    ids = {card["id"] for card in cards}
    assert len(ids) == len(cards) and cards, "Missing or duplicate card IDs"
    lookup = {card["id"]: card for card in cards}
    for card in cards:
        assert card["status"] in STATES, f"Invalid status: {card['id']}"
        assert card["priority"] in {"P0", "P1", "P2"}
        for relative in [card["path"], *card["evidence"]]:
            path = (root / relative).resolve()
            assert path.is_relative_to(root.resolve()) and path.is_file(), (
                f"Missing/outside path: {relative}"
            )
        assert set(card["depends_on"]) <= ids, f"Unknown dependencies: {card['id']}"
        if card["status"] in {"ready", "in_progress", "done"}:
            assert all(lookup[dep]["status"] == "done" for dep in card["depends_on"]), card["id"]
        if card["status"] == "done":
            assert card["evidence"], f"No evidence: {card['id']}"
        if card["status"] == "blocked":
            assert card.get("blocker"), f"No blocker described: {card['id']}"
        if card["priority"] == "P0":
            weaker = [dep for dep in card["depends_on"] if lookup[dep]["priority"] != "P0"]
            assert not weaker, f"P0 card depends on optional cards: {card['id']} -> {weaker}"
        if "milestone" in card:
            assert card["milestone"] in document.get("milestones", {}), (
                f"Bad milestone: {card['id']}"
            )
        if "wave" in card:
            expected = 1 + max((lookup[dep]["wave"] for dep in card["depends_on"]), default=0)
            assert card["wave"] == expected, f"Wave of {card['id']} should be {expected}"
    visiting, visited = set(), set()

    def visit(identifier):
        assert identifier not in visiting, f"Dependency cycle: {identifier}"
        if identifier in visited:
            return
        visiting.add(identifier)
        for dep in lookup[identifier]["depends_on"]:
            visit(dep)
        visiting.remove(identifier)
        visited.add(identifier)

    for identifier in ids:
        visit(identifier)
    print(f"{len(cards)} cartes valides ; dépendances et preuves cohérentes")


if __name__ == "__main__":
    validate_board()
