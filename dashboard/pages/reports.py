"""Published evidence only. Never substitute a different source."""

import json
import os
from pathlib import Path

import streamlit as st


def report(source, title, relative):
    st.subheader(f"{source} · {title}")
    path = Path(os.getenv("FORGE_EVIDENCE", "docs/evidence")) / relative
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        if doc["source"] != source:
            st.error("Source incohérente · rapport écarté")
            return
        metrics = doc["metrics"]
        if relative.startswith("C04/"):
            st.dataframe(
                [
                    {
                        "Flux": name,
                        "Lignes": row["read"],
                        "Retenues": row["kept"],
                        "Doublons": row["duplicates_removed"],
                        "Rejets": sum(row["rejected"].values()),
                    }
                    for name, row in metrics["sources"].items()
                ],
                hide_index=True,
            )
            with st.expander("Couverture, délais et rejets"):
                st.json(metrics, expanded=1)
        elif relative.startswith("C19/"):
            st.dataframe(
                [{"Charge": name, **row} for name, row in metrics.items()], hide_index=True
            )
        elif relative.startswith("C29/"):
            st.dataframe(
                [
                    {
                        "Méthode": r["method"],
                        "Fichiers utilisés": r["k"],
                        "PR-AUC": r["ap"]["estimate"],
                        "Écart au réseau source": r["delta"]["estimate"],
                        "Borne basse de l’écart": r["delta"]["low"],
                        "Borne haute de l’écart": r["delta"]["high"],
                    }
                    for r in metrics["results"]
                ],
                hide_index=True,
            )
            st.caption(
                f"Test sur M03 · {doc['partitions']['test_bad']} anomalies sur {doc['partitions']['test']} fichiers"
            )
        elif metrics.get("table"):
            st.dataframe(metrics["table"], hide_index=True)
        else:
            st.json(metrics, expanded=2)
        for limit in doc["limitations"]:
            st.caption(limit)
        st.caption(f"{relative} · {doc['created_at']}")
    except FileNotFoundError:
        st.info("Rapport indisponible")
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        st.error("Rapport illisible ou incomplet")


def studies():
    st.caption("Rapports publiés · résultats indépendants du rejeu en cours")
    report("SIM", "Décisions sous dérive · comparaison expérimentale", "C28/retrain.json")
    report("SIM", "Latence HTTP", "C19/latency.json")
    report("SIM", "CNN en observation · PyTorch et ONNX", "C20/onnx_parity.json")
    report("SIM", "Métrologie virtuelle", "C10/tabular_demo.json")
    report("BOSCH", "Anomalies vibratoires", "C13/anomaly_bosch.json")
    report("BOSCH", "Transfert vers M03", "C29/transfer.json")
    report("NASA", "Usure de l’outil", "C15/wear_nasa.json")


def data():
    report("SIM", "Qualité des exports · scénario démo", "C04/data_quality_demo.json")
