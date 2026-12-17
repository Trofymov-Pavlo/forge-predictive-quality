# Vérification des limites publiées · SIM et BOSCH

Relecture du dépôt incluant le tableau de bord C22. La comparaison porte sur les affirmations et les données des vues. L’inspection visuelle de C22 reste ouverte.

- [x] **Provenance.** Le [README](../../../README.md), le [bandeau des vues](../../../dashboard/app.py) et le [rapport](../../REPORT.md) excluent les données NTN. La [fiche SIM](../../SIMULATOR.md) décrit une ligne simulée. La [fiche BOSCH](../../data/BOSCH.md) attribue les vibrations réelles et indique la licence. Le générateur vérifie l’empreinte commune à l’index et à l’étude.
- [x] **Qualité.** Les [études](../../../dashboard/pages/reports.py) chargent le [rapport tabulaire](../C10/tabular_demo.json) et en affichent les limites. La [vue Qualité](../../../dashboard/pages/live.py) présente un score. Le rapport et la [fiche modèle](../../MODEL_CARD.md) précisent qu’il ne s’agit pas d’une probabilité calibrée.
- [x] **Fausses alertes.** Le README signale le défaut de transfert temporel. Les études et le rapport utilisent le même [test BOSCH](../C13/anomaly_bosch.json), y compris ses intervalles. Le rapport conserve le choix de validation. Les alertes SIM hors dérive proviennent du [moniteur](../C14/drift_demo.json).
- [x] **Décision.** Les rapports [sans dérive](../C16/decision_demo.json) et [avec dérive](../C16/decision_drift.json), le README et les deux synthèses signalent le renversement du bilan économique. Le [guide opérateur](../../../dashboard/README.md) limite les interventions au simulateur. L’interface ne publie aucun gain économique. Le test de changement de conclusion bloque la régénération si le sens de la comparaison change.
- [x] **Latence.** Les études et le rapport reprennent le [benchmark local](../C19/latency.json). L’identifiant du paquet est comparé au [manifeste](../C18/manifest.json). Les délais ne constituent pas une garantie en usine.
- [x] **Études absentes.** Le README présente NASA comme un travail à venir. Les études signalent l’absence de rapport NASA. Aucune valeur NASA ou ONNX n’est attribuée aux résultats publiés.

Le README présente encore le tableau de bord comme à venir. La branche locale contient son implémentation en attente de validation visuelle. Ce décalage d’avancement ne change pas les résultats.
