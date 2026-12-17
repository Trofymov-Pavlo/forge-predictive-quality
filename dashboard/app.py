"""Run from the repository root with streamlit run dashboard/app.py."""

import sqlite3

import streamlit as st
from pages.live import atelier, decisions, history, quality
from pages.reports import data, studies

st.set_page_config(page_title="Forge · Atelier", layout="wide")
views = {
    "Atelier": atelier,
    "Qualité": quality,
    "Décisions": decisions,
    "Études": studies,
    "Données": data,
}
st.markdown("**:green[FORGE]**　 /　 Supervision d’usinage")
page = st.radio("Navigation", list(views), horizontal=True, label_visibility="collapsed")
source = "SIM · BOSCH · NASA" if page == "Études" else "SIM"
st.caption(f"{source}　 /　 données simulées ou publiques — aucune donnée NTN")
st.header(page)


@st.fragment(run_every="5s")
def refresh():
    try:
        rows = history()
    except (sqlite3.Error, ValueError, KeyError) as error:
        st.warning(f"Journal indisponible · {error}")
        return
    if not rows:
        st.info("En attente du premier cycle de production.")
        return
    views[page](rows)


if page in ("Études", "Données"):
    views[page]()
else:
    refresh()
