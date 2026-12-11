# Variables par cycle (SIM)

Source : **SIM**. Carte C08, code `src/forge/features/`. Le tableau en fin de page est généré par `uv run forge features doc` depuis `features/metadata.py`. `forge features doc --check` échoue s'il n'est pas à jour.

## Principe : une seule implémentation, as-of

Les variables d'un cycle `c` n'utilisent que ce qui est connu à `end_ts(c)`. `MachineState` (un par machine) se met à jour dans l'ordre du temps :

- `on_event` : changement de plaquette, démarrage, reprise, correction d'offset ;
- `on_measurement` : une mesure compte à partir de sa date de disponibilité `measured_ts`, jamais de la date de la pièce mesurée ; les lectures rejetées par la jauge sont ignorées ;
- `on_cycle` : calcule les variables du cycle, puis avance l'état.

À horodatage égal, l'ordre est mesure, puis cycle, puis événement. Une mesure disponible à `end_ts` est donc utilisable. Un changement de plaquette ou une correction daté de la fin d'un cycle est la réaction de l'opérateur à ce cycle : il s'applique au suivant.

`build_features` (entraînement) rejoue les tables `curated/` à travers `FeatureStream`, la classe qu'utilisera le service temps réel. Il n'existe pas de seconde implémentation à garder synchronisée. Les tests vérifient trois choses :

- la parité à 1e-9 avec un rejeu message par message ordonné par un tas ;
- l'accord avec deux calculs indépendants : la jointure `ASOF` DuckDB de C04 pour la dernière mesure, et un comptage pandas pour le rang sur la plaquette ;
- l'invariance as-of de C07 : perturber tout ce qui arrive après une coupure ne change aucune variable des cycles antérieurs.

`truth/` n'est jamais lu. Un test vérifie qu'aucune colonne de vérité ne sort.

## Traitement du signal

`signal_features(values, sample_rate_hz, bands)` est générique. La fréquence d'échantillonnage et les bandes sont des paramètres, et la même fonction servira pour BOSCH et NASA.

- **Temporel** : moyenne, écart-type, RMS, crête |x|, facteur de crête (crête / RMS), kurtosis en excès, asymétrie. Une arête ébréchée frappe à chaque tour : les chocs élèvent le facteur de crête et la kurtosis bien avant le RMS.
- **Fréquentiel** : densité spectrale de Welch (fenêtre de Hann, segments de 256 échantillons au plus, composante continue retirée), fréquence dominante hors composante continue, centroïde spectral, puissance par bande (intégrale de la densité). Bandes SIM de la vibration : rotation 10–100 Hz, intermédiaire 100–250 Hz, **broutage 250–350 Hz** (autour de la fréquence de broutage simulée de 300 Hz), haute fréquence 350–500 Hz.
- **Énergie** : ∫P dt de la fenêtre de puissance enregistrée, en kJ. L'énergie cumulée depuis le changement de plaquette est un proxy d'usure : une arête usée frotte et consomme davantage.

Les tests analytiques vérifient :

- le RMS d'une sinusoïde vaut A/√2 et son facteur de crête vaut √2 ;
- sa kurtosis en excès vaut −1,5 ;
- le pic est détecté à la fréquence injectée ;
- la puissance de la bande vaut A²/2 (Parseval) ;
- des impulsions donnent un facteur de crête supérieur à 5.

## Signal absent ou dégradé

`signal_status = missing` ou `degraded` (voie figée ou saturée) : toutes les variables de signal du cycle sont nulles (NaN) et l'indicateur `signal_missing` ou `signal_degraded` vaut 1. Aucune valeur n'est imputée à ce stade. Un modèle qui ne tolère pas les NaN impute dans son propre pipeline, avec un ajustement sur train (C09). L'énergie cumulée ignore ces cycles et `missing_signal_cycles_since_tool_change` les compte : la sous-estimation est visible.

## Groupes d'ablation (C10)

`FEATURE_GROUPS` sépare trois groupes :

- `signal` : l'acquisition du cycle ;
- `context` : consignes, matière, et état machine depuis les événements ;
- `lagged_measurement` : résultats des pièces antérieures, tels que disponibles.

C10 compare signal seul, contexte seul, et contexte plus mesures retardées. La question à trancher est la suivante : les signaux machine apportent-ils une information au-delà de la dernière mesure ?

## Limites

- Les justifications physiques décrivent le simulateur, dont les valeurs sont illustratives. Elles ne valent pas pour une ligne réelle donnée.
- Une seule fenêtre d'acquisition par cycle : l'énergie de la passe est celle de la fenêtre enregistrée (1 s), pas de tout le cycle.
- Les minutes depuis le changement de plaquette sont nulles tant qu'aucun changement n'a été vu dans les données. Le rang sur la plaquette, lui, compte depuis le début des données.
- Construction sur `demo` : temps mesuré dans `docs/evidence/C08/build_timing.txt`.

## Variables

<!-- BEGIN GENERATED: forge features doc -->

### Groupe `signal`

| Variable | Unité | Justification physique | Disponibilité |
|---|---|---|---|
| `power_mean_w` | W | puissance de coupe : croît avec l'usure (frottement) et la dureté | acquisition du cycle, disponible à end_ts |
| `power_std_w` | W | fluctuation de puissance : instabilité de coupe | acquisition du cycle, disponible à end_ts |
| `power_rms_w` | W | puissance efficace de la passe | acquisition du cycle, disponible à end_ts |
| `power_peak_w` | W | pic de puissance : engagement brutal, matière dure | acquisition du cycle, disponible à end_ts |
| `power_energy_kj` | kJ | énergie de la passe enregistrée ∫P dt | acquisition du cycle, disponible à end_ts |
| `vib_mean_g` | g | décalage du capteur ; doit rester proche de 0 | acquisition du cycle, disponible à end_ts |
| `vib_std_g` | g | niveau vibratoire hors composante continue | acquisition du cycle, disponible à end_ts |
| `vib_rms_g` | g | niveau vibratoire : croît avec l'usure et le broutage | acquisition du cycle, disponible à end_ts |
| `vib_peak_g` | g | pic d'accélération : chocs (ébréchure) | acquisition du cycle, disponible à end_ts |
| `vib_crest_factor` | — | pic / RMS : élevé pour des impulsions (arête ébréchée) | acquisition du cycle, disponible à end_ts |
| `vib_kurtosis` | — | aplatissement en excès : impacts répétés | acquisition du cycle, disponible à end_ts |
| `vib_skewness` | — | asymétrie : impacts dans un seul sens | acquisition du cycle, disponible à end_ts |
| `vib_dominant_hz` | Hz | fréquence dominante : broutage si proche de 300 Hz | acquisition du cycle, disponible à end_ts |
| `vib_centroid_hz` | Hz | centre de gravité du spectre : glisse vers le haut avec l'usure | acquisition du cycle, disponible à end_ts |
| `vib_band_rotation` | g² | harmoniques de rotation broche ; balourd, arête ébréchée (choc à chaque tour) | acquisition du cycle, disponible à end_ts |
| `vib_band_mid` | g² | bande intermédiaire, sans phénomène attendu : témoin du bruit de fond | acquisition du cycle, disponible à end_ts |
| `vib_band_chatter` | g² | bande de broutage (≈ 300 Hz) : instabilité de coupe, circularité et Ra dégradées | acquisition du cycle, disponible à end_ts |
| `vib_band_high` | g² | haute fréquence : frottement de dépouille avec l'usure | acquisition du cycle, disponible à end_ts |
| `signal_missing` | 0/1 | acquisition absente : les variables de signal sont nulles | acquisition du cycle, disponible à end_ts |
| `signal_degraded` | 0/1 | voie figée ou saturée : variables de signal nulles | acquisition du cycle, disponible à end_ts |

### Groupe `context`

| Variable | Unité | Justification physique | Disponibilité |
|---|---|---|---|
| `setpoint_offset_um` | µm | compensation active : décale directement la cote | journal machine du cycle, connu à end_ts |
| `material_hrc_cert` | HRC | dureté certifiée du lot : usure plus rapide, déflexion | journal machine du cycle, connu à end_ts |
| `spindle_speed_rpm` | tr/min | consigne : vitesse de coupe | journal machine du cycle, connu à end_ts |
| `feed_mm_rev` | mm/tr | consigne : rugosité théorique f²/(32 r) | journal machine du cycle, connu à end_ts |
| `cycle_time_s` | s | durée mesurée du cycle | journal machine du cycle, connu à end_ts |
| `coolant_temp_c` | °C | liquide de coupe : suit l'état thermique, défaut de refroidissement | journal machine du cycle, connu à end_ts |
| `ambient_temp_c` | °C | atelier ; nulle sans capteur (M3) | journal machine du cycle, connu à end_ts |
| `parts_since_tool_change` | pièces | rang sur la plaquette : proxy direct de l'usure VB | événements de ts ≤ end_ts |
| `minutes_since_tool_change` | min | temps depuis le changement de plaquette ; nul avant le premier vu | événements de ts ≤ end_ts |
| `energy_since_tool_change_kj` | kJ | énergie cumulée des passes enregistrées depuis le changement : proxy d'usure | événements de ts ≤ end_ts |
| `missing_signal_cycles_since_tool_change` | cycles | cycles sans acquisition depuis le changement (énergie sous-estimée d'autant) | événements de ts ≤ end_ts |
| `minutes_since_start` | min | depuis le démarrage ou la dernière reprise : état thermique | événements de ts ≤ end_ts |
| `minutes_since_warmup` | min | depuis le démarrage du jour : montée thermique | événements de ts ≤ end_ts |
| `minutes_since_offset_correction` | min | depuis la dernière correction d'offset | événements de ts ≤ end_ts |
| `last_offset_correction_um` | µm | valeur de la dernière correction | événements de ts ≤ end_ts |

### Groupe `lagged_measurement`

| Variable | Unité | Justification physique | Disponibilité |
|---|---|---|---|
| `last_meas_bore_um_1` | µm | dernière cote mesurée disponible : niveau récent du procédé | mesures valides de measured_ts ≤ end_ts, même machine |
| `last_meas_bore_um_2` | µm | avant-dernière cote mesurée disponible | mesures valides de measured_ts ≤ end_ts, même machine |
| `last_meas_bore_um_3` | µm | antépénultième cote mesurée disponible | mesures valides de measured_ts ≤ end_ts, même machine |
| `last_meas_age_min` | min | âge de la dernière mesure (end_ts − measured_ts) | mesures valides de measured_ts ≤ end_ts, même machine |
| `last_meas_parts_ago` | pièces | pièces produites depuis la pièce mesurée : usure accumulée depuis | mesures valides de measured_ts ≤ end_ts, même machine |
| `last_meas_same_insert` | 0/1 | la pièce mesurée a-t-elle été faite avec la plaquette active | mesures valides de measured_ts ≤ end_ts, même machine |
| `offset_change_since_last_meas_um` | µm | correction appliquée depuis la pièce mesurée : à ajouter à sa cote | mesures valides de measured_ts ≤ end_ts, même machine |
| `meas_ewma_um` | µm | moyenne exponentielle (α = 0,3) des cotes mesurées disponibles | mesures valides de measured_ts ≤ end_ts, même machine |

<!-- END GENERATED -->
