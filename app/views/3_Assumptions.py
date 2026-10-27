"""Assumptions (Outputs 7.1, 7.3): every resolved value with its flag, plus stated limits."""
import sys
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import eyebrow, review_status  # noqa: E402

st.set_page_config(page_title="Assumptions - PBRA", layout="wide")
eyebrow("Details")
st.title("Assumptions")
st.html('<p class="lead">Every number behind the result, where it came from, and what the tool '
        "can and can't tell you.</p>")

run = st.session_state.get("current")
if run is None:
    st.info("Run a house on the **Inputs** page first; this page lists every value it used.",
            icon=":material/arrow_back:")
else:
    st.subheader(":material/fact_check: Every value used in this run")
    st.caption("**user** = you entered it · **standard** = from a published standard or dataset · "
               "**default** = a project choice. Highlighted rows are placeholders or not yet reviewed.")
    table = run.resolved.table()
    table["value"] = table["value"].map(lambda v: f"{v:g}" if isinstance(v, float) else str(v))
    table["review"] = table["key"].map(review_status)
    table["status"] = [
        "placeholder" if src.startswith("PLACEHOLDER") else ("to review" if rev == "TODO" and flag != "user" else "")
        for src, rev, flag in zip(table["source"], table["review"], table["flag"])
    ]
    flags = st.multiselect("Show", ["user", "standard", "default"], default=["user", "standard", "default"])
    shown = table[table["flag"].isin(flags)][["key", "value", "unit", "flag", "status", "source"]]

    def highlight(row):
        colour = {"placeholder": "rgba(227, 73, 72, 0.12)", "to review": "rgba(237, 161, 0, 0.10)"}.get(row["status"], "")
        return [f"background-color: {colour}" if colour else ""] * len(row)

    st.dataframe(shown.style.apply(highlight, axis=1), hide_index=True, use_container_width=True, height=480)
    counts = table["flag"].value_counts()
    st.caption(f"{len(table)} values: {counts.get('user', 0)} user, {counts.get('standard', 0)} standard, "
               f"{counts.get('default', 0)} default · {(table.status == 'placeholder').sum()} placeholder, "
               f"{(table.status == 'to review').sum()} not yet reviewed")

st.subheader(":material/report: Stated limits")
st.container(border=True).markdown(
    """
- **Annual method only.** Heat loss uses heating degree-days at 18 °C from the CWEC typical year;
  there are no monthly results and no space cooling.
- **Calgary only.** Locations must be within 50 km of the Calgary International Airport weather station.
- **Single-detached houses with a full basement.** Other building and foundation types are not modelled.
- **Basement slab insulation is a placeholder** (RSI 4.0) until a sourced, soil-inclusive value is available.
- **Air leakage + ventilation is under-estimated** against the EnerGuide test house (about −36 % of its share);
  how HOT2000 accounts for heat-recovery ventilation is not yet matched.
- **The ACH50 divisor (12.7)** comes from 2021 EnerGuide data for Calgary single-detached houses (n = 3,477).
- **PV is probably about 8 % high**: only a 14 % derate is applied, with no temperature or inverter loss.
- **Solar thermal is sized to 100 % of annual hot-water demand**, which a Calgary winter cannot actually deliver.
- **Building-code values (NBC 9.36, Zone 7A) are not yet checked** against the code tables.
- **Solar utilization η = 0.6** is a starting value, to be calibrated.
"""
)
