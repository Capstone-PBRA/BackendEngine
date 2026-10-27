"""Compare (Output 6.2): before/after deltas between two runs."""
import sys
from pathlib import Path

import pandas as pd
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import fmt_signed, key_metrics  # noqa: E402

st.set_page_config(page_title="Compare - PBRA", layout="wide")
st.title("Compare")

current = st.session_state.get("current")
baseline = st.session_state.get("baseline")
before = baseline or st.session_state.get("previous")

if current is None:
    st.info("Run a house on the **Inputs** page first.")
    st.stop()

c1, c2, _ = st.columns([2, 1, 1])
if c1.button("Set current run as baseline", use_container_width=True):
    st.session_state["baseline"] = current
    st.rerun()
if baseline is not None and c2.button("Clear baseline", use_container_width=True):
    del st.session_state["baseline"]
    st.rerun()

if before is None:
    st.info("Change an input and run again, or pin this run as the baseline, to see what moves.")
    st.stop()
if before is current:
    st.info("The baseline is the current run. Change an input on **Inputs** and run again.")
    st.stop()

st.caption("Comparing against the **pinned baseline**." if baseline else "Comparing against the **previous run**.")

# --- What changed in the inputs ------------------------------------------
st.subheader("Inputs that changed")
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

# --- What moved in the results -------------------------------------------
st.subheader("Results")
a, b = key_metrics(before.results), key_metrics(current.results)
cols = st.columns(3)
for i, (label, (value, unit, higher_better)) in enumerate(b.items()):
    delta = value - a[label][0]
    digits = 1 if unit in ("GJ/yr", "kWp", "kWh/m²/yr") else 0
    unchanged = round(delta, digits) == 0
    shown = fmt_signed(value, digits=digits) if label.startswith("Net balance") else f"{value:,.{digits}f}"
    cols[i % 3].metric(f"{label}, {unit}", shown,
                       None if unchanged else f"{delta:+,.{digits}f}",
                       delta_color="normal" if higher_better else "inverse")
