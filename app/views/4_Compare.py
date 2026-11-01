"""Compare (Output 6.2): is the current run better or worse than the baseline?"""
import sys
from pathlib import Path

import pandas as pd
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import eyebrow, fmt_signed, key_metrics, net_zero_bar, net_zero_gap  # noqa: E402

st.set_page_config(page_title="Compare - PBRA", layout="wide")
eyebrow("Details")
st.title("Compare")
st.html('<p class="lead">Pin a run as the baseline, change an input, run again, and see whether '
        "the house got better or worse.</p>")

current = st.session_state.get("current")
baseline = st.session_state.get("baseline")
before = baseline or st.session_state.get("previous")

if current is None:
    st.info("Run a house on the **Inputs** page first.", icon=":material/arrow_back:")
    st.stop()

row = st.container(horizontal=True, gap="small")
if row.button("Set current run as baseline", icon=":material/push_pin:", width="content"):
    st.session_state["baseline"] = current
    st.rerun()
if baseline is not None and row.button("Clear baseline", icon=":material/close:", width="content"):
    del st.session_state["baseline"]
    st.rerun()

if before is None:
    st.info("Change an input and run again, or pin this run as the baseline, to see what moves.")
    st.stop()
if before is current:
    st.info("The baseline is the current run. Change an input on **Inputs** and run again.")
    st.stop()

before_label = "Baseline" if baseline else "Previous run"
st.caption("Comparing against the **pinned baseline**." if baseline else "Comparing against the **previous run**.")


def change_chip(delta: float, higher_is_better: bool, unit: str, digits: int = 0) -> None:
    """Say in words whether a change is an improvement: green 'Better by …', red 'Worse by …'.

    Whether up is good depends on the figure: more generation is better, more heat
    loss is worse, so the colour follows the meaning, never the sign.
    """
    amount = f"{abs(delta):,.{digits}f} {unit}"
    if round(delta, digits) == 0:
        st.badge("No change", icon=":material/remove:", color="gray")
    elif (delta > 0) == higher_is_better:
        st.badge(f"Better by {amount}", icon=":material/check:", color="green")
    else:
        st.badge(f"Worse by {amount}", icon=":material/close:", color="red")


# --- Closer to net zero? -------------------------------------------------
st.subheader(":material/flag: Closer to net zero?")
was, now = before.results.balance.all_energy, current.results.balance.all_energy
left, right = st.columns(2)
with left.container(border=True, height="stretch"):
    st.markdown(f"**{before_label}**")
    net_zero_bar(was.generation, was.consumption, was.status, small=True)
with right.container(border=True, height="stretch"):
    st.markdown("**Current run**")
    net_zero_bar(now.generation, now.consumption, now.status, small=True)
# change in the share of energy use the house generates, in percentage points
points = (net_zero_gap(now.generation, now.consumption)[0] - net_zero_gap(was.generation, was.consumption)[0]) * 100
change_chip(points, True, "percentage points of net zero")

# --- What changed in the inputs ------------------------------------------
st.subheader(":material/edit_note: Inputs that changed")
old = before.resolved.table().set_index("key")
new = current.resolved.table().set_index("key")
changed = [k for k in new.index.union(old.index)
           if str(old["value"].get(k)) != str(new["value"].get(k)) or old["flag"].get(k) != new["flag"].get(k)]
if changed:
    st.dataframe(pd.DataFrame({
        "Input": changed,
        "Before": [str(old["value"].get(k, "—")) for k in changed],
        "After": [str(new["value"].get(k, "—")) for k in changed],
        "Unit": [new["unit"].get(k, old["unit"].get(k, "")) for k in changed],
    }), hide_index=True, use_container_width=True)
else:
    st.write("No inputs changed.")

# --- Every headline figure -----------------------------------------------
st.subheader(":material/insights: Every figure")
st.caption(f"Current value, and whether it improved on the {before_label.lower()}.")
a, b = key_metrics(before.results), key_metrics(current.results)
cols = st.container(border=True).columns(3)
for i, (label, (value, unit, higher_better)) in enumerate(b.items()):
    delta = value - a[label][0]
    digits = 1 if unit in ("GJ/yr", "kWp", "kWh/m²/yr") else 0
    shown = fmt_signed(value, digits=digits) if label.startswith("Net balance") else f"{value:,.{digits}f}"
    with cols[i % 3]:
        st.metric(f"{label}, {unit}", shown)
        change_chip(delta, higher_better, unit, digits)
