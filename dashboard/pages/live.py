"""Read successful audit entries incrementally, scoped to the latest replay or API session."""

import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path

import httpx
import plotly.graph_objects as go
import streamlit as st

ACTIONS = {
    "accepter": "Accepter",
    "controler": "Contrôler",
    "changer_plaquette": "Changer la plaquette",
    "corriger_offset": "Corriger l’offset",
    "arreter_regleur": "Arrêter et appeler le régleur",
}


REASONS = {
    "mode_degrade_signal": "Signal absent ou dégradé",
    "intervalle_incertain": "Intervalle à cheval sur la limite de tolérance",
    "non_conforme_probable": "Non-conformité probable",
    "risque_eleve": "Risque élevé sur la pièce",
    "rugosite_ou_circularite_mesuree_hors_spec": "Rugosité ou circularité mesurée hors tolérance",
    "risque_recent_eleve": "Risque élevé sur les dernières pièces",
    "anomalie_vibration_ou_puissance": "Anomalie de vibration ou de puissance",
    "tendance_hors_tolerance": "Tendance hors tolérance",
    "fin_de_vie_plaquette": "Fin de vie de la plaquette",
    "anomalie_forte_et_derive_en_alerte": "Anomalie forte et alerte de dérive",
    "derive_de_centrage": "Dérive du centrage",
}


def history():
    path = Path(os.getenv("FORGE_AUDIT", "artifacts/audit.sqlite")).resolve()
    if not path.exists():
        return []
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        latest = db.execute("""SELECT a.id,coalesce(r.run_id,a.session) FROM audit a
            LEFT JOIN replay r ON r.entry=a.id WHERE path='/v1/cycles' AND status=200
            ORDER BY a.id DESC LIMIT 1""").fetchone()
        if not latest:
            return []
        last, scope = latest
        key = (path.stat().st_ino, scope)
        cache = st.session_state.get("journal", {})
        if cache.get("key") != key or last < cache["last"]:
            cache = {"key": key, "last": 0, "cursor": 0, "rows": {}, "ids": {}}
        rows = cache["rows"]
        for entry, route, payload in db.execute(
            """SELECT a.id,path,
            CASE WHEN path='/v1/measurements' THEN body ELSE response END
            FROM audit a LEFT JOIN replay r ON r.entry=a.id
            WHERE a.id>? AND status=200 AND method='POST' AND
            ((path IN ('/v1/cycles','/v1/measurements') AND coalesce(r.run_id,a.session)=?)
            OR path LIKE '/v1/decisions/%/ack') ORDER BY a.id""",
            (cache["cursor"], scope),
        ):
            item = json.loads(payload)
            if route == "/v1/cycles":
                d = item["decision"]
                cache["ids"][item["decision_id"]] = d["cycle_id"]
                rows[d["cycle_id"]] = {
                    "trace": item,
                    **d,
                    **d["inputs"],
                    "ack": None,
                    "measured": None,
                }
            elif route == "/v1/measurements":
                if item["gauge_status"] == "ok" and item["cycle_id"] in rows:
                    rows[item["cycle_id"]]["measured"] = item["bore_dev_um"]
            else:
                cycle = cache["ids"].get(item["decision_id"])
                if cycle is not None:
                    rows[cycle]["ack"] = item
            cache["cursor"] = entry
        cache["last"] = last
        st.session_state.journal = cache
        return list(rows.values())


def chart(rows, compact=False):
    x = [r["cycle_id"] for r in rows]
    fig = go.Figure()
    for field, name, color in [
        ("hi_um", "Haut", "#78a6dd"),
        ("lo_um", "Intervalle", "#78a6dd"),
        ("pred_bore_um", "Prédit", "#37D4B0"),
        ("measured", "Mesuré", "#ffca72"),
    ]:
        fig.add_scatter(
            x=x,
            y=[r[field] for r in rows],
            name=name,
            mode="markers" if field == "measured" else "lines",
            marker_color=color,
            line_width=1 if field in ("hi_um", "lo_um") else 2,
            fill="tonexty" if field == "lo_um" else None,
            fillcolor="rgba(120,166,221,.15)",
            showlegend=field != "hi_um",
        )
    tol = rows[-1]["tolerance_um"]
    fig.add_hrect(y0=-tol, y1=tol, fillcolor="rgba(55,212,176,.05)", line_width=0)
    for y in (-tol, tol):
        fig.add_hline(y=y, line_dash="dot", line_color="#abbdcc")
    fig.update_layout(
        height=200 if compact else 350,
        margin=dict(l=0, t=5, b=0, r=0),
        legend=dict(orientation="h"),
        yaxis_title="µm",
        xaxis=dict(showticklabels=not compact, nticks=5, type="category"),
        hovermode="x unified",
    )
    st.plotly_chart(fig, config={"displayModeBar": False})


def acknowledge(identifier, accepted, operator):
    try:
        api = os.getenv("FORGE_API", "http://127.0.0.1:8000")
        httpx.post(
            f"{api}/v1/decisions/{identifier}/ack",
            json={"accepted": accepted, "operator": operator},
            timeout=3,
        ).raise_for_status()
        st.session_state.notice = "Réponse enregistrée."
    except httpx.HTTPError as error:
        st.session_state.notice = f"Réponse non confirmée · {error}"


def action(row):
    return " · ".join(ACTIONS.get(a, a) for a in row["actions"])


def atelier(rows):
    if notice := st.session_state.pop("notice", None):
        st.info(notice)
    operator = st.text_input(
        "Opérateur", placeholder="Nom pour acquitter ou refuser", max_chars=128, width=300
    ).strip()
    st.caption(
        "Dernier cycle par machine · Les réponses pilotent uniquement un rejeu lancé avec --wait-ack."
    )
    machines = sorted({r["machine_id"] for r in rows})
    for col, machine in zip(st.columns(len(machines)), machines, strict=True):
        group = [r for r in rows if r["machine_id"] == machine]
        r = group[-1]
        with col.container(border=True):
            required = r["actions"] != ["accepter"] and r["ack"] is None
            state = (
                ":orange[Action requise]"
                if required
                else ":blue[Surveillance]"
                if r["drift_state"] != "ok"
                or r["signal_status"] != "ok"
                or r["actions"] != ["accepter"]
                else ":green[OK]"
            )
            st.subheader(f"{machine}　 {state}")
            st.caption(f"{r['cycle_id']} · {r['parts_since_change']} pièces depuis le changement")
            st.metric("Écart prédit", f"{r['pred_bore_um']:+.2f} µm")
            st.caption(
                f"Intervalle [{r['lo_um']:.2f} ; {r['hi_um']:.2f}] · Tolérance ±{r['tolerance_um']:g} µm"
            )
            chart(group[-100:], True)
            st.caption(f"Dérive · {r['drift_state']}　 Signal · {r['signal_status']}")
            st.write("**" + action(r) + "**")
            if r["offset_delta_um"] is not None:
                st.write(f"Correction proposée · {r['offset_delta_um']:+.2f} µm")
            if r["stop_minutes"] is not None:
                st.write(f"Arrêt proposé · {r['stop_minutes']:g} min")
            if r["reasons"]:
                st.write(" · ".join(REASONS.get(code, code) for code in r["reasons"]))
            if r["ack"]:
                st.write("Acquitté" if r["ack"]["accepted"] else "Refusé")
            elif required:
                identifier = r["trace"]["decision_id"]
                for button, label, accepted in zip(
                    st.columns(2), ["Acquitter", "Refuser"], [True, False], strict=True
                ):
                    button.button(
                        label,
                        key=label + identifier,
                        on_click=acknowledge,
                        args=(identifier, accepted, operator),
                        disabled=not operator,
                        type="primary" if accepted else "secondary",
                    )


def quality(rows):
    machine = st.selectbox("Machine", sorted({r["machine_id"] for r in rows}))
    group = [r for r in rows if r["machine_id"] == machine]
    st.caption(f"Écart d’alésage · Tolérance ±{group[-1]['tolerance_um']:g} µm · Mesures validées")
    chart(group)
    st.subheader("Pièces sans mesure validée")
    st.dataframe(
        [
            {
                "Pièce": r["part_id"],
                "Cycle": r["cycle_id"],
                "État estimé": {
                    "conforme_sur": "Conforme estimée",
                    "non_conforme_probable": "Non-conformité probable",
                    "incertain": "Incertaine",
                }.get(r["state"], r["state"]),
                "Score de non-conformité": r["p_nonconforming"],
            }
            for r in reversed(group)
            if r["measured"] is None
        ],
        hide_index=True,
    )


def decisions(rows):
    filters = st.columns(2)
    machine = filters[0].selectbox("Machine", ["Toutes", *sorted({r["machine_id"] for r in rows})])
    selected = filters[1].selectbox("Action", ["Toutes", *ACTIONS.values()])
    matches = {
        r["cycle_id"]: r
        for r in reversed(rows)
        if machine in ("Toutes", r["machine_id"])
        and (selected == "Toutes" or selected in action(r))
    }
    if not matches:
        st.info("Aucune décision pour ces filtres.")
        return
    st.dataframe(
        [
            {
                "Cycle": k,
                "Pièce": r["part_id"],
                "Action": action(r),
                "Motifs": ", ".join(r["reasons"]),
                "Réponse": ("Acquitté" if r["ack"]["accepted"] else "Refusé") if r["ack"] else "—",
            }
            for k, r in matches.items()
        ],
        hide_index=True,
        height=250,
    )
    row = matches[st.selectbox("Trace du cycle", list(matches))]
    st.json({**row["trace"], "acquittement": row["ack"]}, expanded=2)
