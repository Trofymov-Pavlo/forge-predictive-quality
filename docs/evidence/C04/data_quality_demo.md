# Rapport qualité des données ingérées

Source : **SIM** · données `0e42afcef554` · commit `7d5c57f9b3f1` · généré par `forge ingest`, depuis `data_quality.json`.

Jours locaux : 2026-10-19, 2026-10-20, 2026-10-21, 2026-10-22, 2026-10-23, 2026-10-24, 2026-10-26, 2026-10-27, 2026-10-28.

## Lignes par source

| Source | Lues | Gardées | Doublons exacts supprimés | Rejets |
|---|---:|---:|---:|---|
| machine:M1 | 8232 | 8207 | 16 | truncated_row : 9 |
| machine:M2 | 8239 | 8207 | 18 | truncated_row : 14 |
| machine:M3 | 7620 | 7591 | 22 | truncated_row : 7 |
| station | 2410 | 2400 | 4 | unlinked_serial : 6 |
| mes | 384 | 383 | 1 | — |
| signals | 48042 | 47910 | 0 | orphan_signal : 66 |

## Rejets par raison

| Raison | Nombre |
|---|---:|
| `orphan_signal` | 66 |
| `truncated_row` | 30 |
| `unlinked_serial` | 6 |

## Tables curated

- cycles : 24005 ; statut des signaux : degraded : 86, missing : 50, ok : 23869
- mesures : 2400 (dont 8 rejetées par la jauge, conservées et marquées)
- événements : 383

## Machines : trous et horloge

| Machine | Cycles | Compteurs manquants | Trous de séquence | Arrêts > 25 min dans la journée | Anomalies d'horloge |
|---|---:|---:|---:|---:|---|
| M1 | 8207 | 27 | 10 | 0 | end_before_start : 0, start_not_increasing_with_counter : 0, overlap_with_previous_cycle : 0, duration_mismatch_over_1ms : 0 |
| M2 | 8207 | 25 | 15 | 0 | end_before_start : 0, start_not_increasing_with_counter : 0, overlap_with_previous_cycle : 0, duration_mismatch_over_1ms : 0 |
| M3 | 7591 | 14 | 8 | 0 | end_before_start : 0, start_not_increasing_with_counter : 0, overlap_with_previous_cycle : 0, duration_mismatch_over_1ms : 0 |

## Délai de mesure (disponibilité − fin de cycle)

2400 mesures : min 5.0 min, p5 11.53, médiane 19.77, p95 28.01, max 38.71 ; délais négatifs : 0.

## Couverture de mesure par machine et par jour

| Jour | M1 | M2 | M3 |
|---|---:|---:|---:|
| 2026-10-19 | 91/916 | 91/916 | 83/838 |
| 2026-10-20 | 92/913 | 92/912 | 84/845 |
| 2026-10-21 | 89/897 | 91/913 | 84/843 |
| 2026-10-22 | 92/913 | 92/913 | 85/844 |
| 2026-10-23 | 91/913 | 91/912 | 84/844 |
| 2026-10-24 | 92/914 | 90/902 | 83/844 |
| 2026-10-26 | 91/913 | 92/913 | 85/846 |
| 2026-10-27 | 91/914 | 91/913 | 84/843 |
| 2026-10-28 | 92/914 | 92/913 | 85/844 |

## Limites

- Données simulées (source SIM) : les défauts bruts sont injectés par le simulateur.
- Un cycle absent du journal machine (trou ou ligne tronquée) n'est pas reconstruit ; ses signaux et ses mesures sont rejetés avec un code raison.
- Seule une saturation ou un signal figé est détecté ; un capteur dérivant ne l'est pas ici.
