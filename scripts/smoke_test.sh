#!/usr/bin/env bash
# Test de fumée : santé de l'API, tableau de bord joignable, un cycle scoré (SIM).
set -euo pipefail
API=${API:-http://127.0.0.1:8000}
DASH=${DASH:-http://127.0.0.1:8501}
for i in $(seq 1 120); do curl -fsS "$API/health" >/dev/null 2>&1 && break; sleep 2; done
curl -fsS "$API/health"; echo
curl -fsS "$DASH/_stcore/health"; echo
# Un rejeu actif a scoré des cycles : le journal d'audit de l'API en témoigne.
for i in $(seq 1 120); do
  n=$(docker compose exec -T api python -c "import sqlite3;print(sqlite3.connect('artifacts/audit.sqlite').execute(\"select count(*) from audit where path='/v1/cycles' and status=200\").fetchone()[0])" 2>/dev/null || echo 0)
  [ "${n:-0}" -gt 0 ] && echo "cycles scorés : $n" && exit 0
  sleep 2
done
echo "aucun cycle scoré" >&2; exit 1
