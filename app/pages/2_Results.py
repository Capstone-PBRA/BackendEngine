"""Results (Outputs 2.1, 2.3, 3.6, 4.4, 5.1, 5.3), in Output Spec order."""
import sys
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import LOSS_LABELS, fmt, fmt_signed  # noqa: E402

from engine.balance import MODEL_UNCERTAINTY  # noqa: E402

# status colour + icon, never colour alone
STATUS_STYLE = {
    "Net zero": ("green", ":material/check_circle:"),
    "Within model uncertainty": ("orange", ":material/info:"),
    "Not net zero": ("red", ":material/cancel:"),
}
STATUS_HELP = (f"Net zero: production ≥ consumption over the year. Within model uncertainty: the shortfall is "
               f"no more than {MODEL_UNCERTAINTY:.0%} of consumption, the engine's validation tolerance against "
               "EnerGuide, so it can't be told apart from net zero. Not net zero: a larger shortfall.")


def status_badge(status: str) -> None:
    color, icon = STATUS_STYLE[status]
    st.badge(status, icon=icon, color=color, help=STATUS_HELP)

st.set_page_config(page_title="Results - PBRA", layout="wide")
st.title("Results")

run = st.session_state.get("current")
if run is None:
    st.info("No results yet. Go to **Inputs**, fill in the required fields and press **Run**.")
    st.stop()

res = run.results
b, p, h, t = res.balance, res.production, res.heating, res.balance.totals
kwh_per_gj = run.resolved["constants.kwh_per_gj"]
gj = lambda kwh: kwh / kwh_per_gj  # noqa: E731

if run.resolved.get("envelope.rsi_slab_below_grade_unheated").source.startswith("PLACEHOLDER"):
    st.warning("The basement slab RSI is a placeholder until a sourced value is available; "
               "foundation heat loss and everything downstream depend on it.")

# --- Net-zero balance: both D2 views ------------------------------------
st.subheader("Net-zero balance")
st.caption("Production minus consumption, per year: **+** is a surplus (the house produces more than it uses), "
           "**−** is a shortfall.")
left, right = st.columns(2)
with left.container(border=True):
    st.markdown("**All energy combined**")
    st.metric("Net balance", fmt_signed(b.all_energy.net, "kWh"), help="PV + solar thermal + ground-source heat, minus electricity + gas")
    status_badge(b.all_energy.status)
    st.caption(f"Production {fmt(b.all_energy.production, 'kWh')} · consumption {fmt(b.all_energy.consumption, 'kWh')} "
               f"({fmt_signed(gj(b.all_energy.net), 'GJ', 1)} net)")
with right.container(border=True):
    st.markdown("**Electricity only (gas separate)**")
    st.metric("Net electricity", fmt_signed(b.electricity_only.net, "kWh"), help="PV minus electricity use")
    status_badge(b.electricity_only.status)
    st.caption(f"PV {fmt(b.electricity_only.pv, 'kWh')} · electricity {fmt(b.electricity_only.electricity, 'kWh')} · "
               f"gas still used {fmt(b.electricity_only.gas, 'kWh')} ({fmt(gj(b.electricity_only.gas), 'GJ', 1)})")
    if b.electricity_only.gas > 0:
        st.caption("This view covers electricity only; the gas above is not offset by anything.")
    if b.electricity_only.solar_thermal_offset:
        st.caption(f"Solar thermal avoids {fmt(b.electricity_only.solar_thermal_offset, 'kWh')} of water-heater fuel.")

# --- Consumption and production ------------------------------------------
st.subheader("Consumption and production")
st.caption("Consumption")
c = st.columns(4)
c[0].metric("Electricity, kWh/yr", fmt(t.electricity))
c[1].metric("Gas, kWh/yr", fmt(t.gas), help=f"{t.gas_gj:,.1f} GJ/yr")
c[2].metric("Total, GJ/yr", fmt(t.combined_gj, digits=1), help=f"{t.combined:,.0f} kWh/yr at {kwh_per_gj} kWh/GJ")
c[3].metric("Heating, kWh/m²/yr", fmt(h.demand_intensity, digits=1),
            help=f"Space heating demand {h.demand:,.0f} kWh/yr over {run.resolved['building.floor_area_m2']:,.1f} m²")
st.caption("Production, kWh/yr")
c = st.columns(4)
pv_basis = "your array size" if p.pv.requested_kwp is not None else "the whole usable roof"
c[0].metric("PV", fmt(p.pv.yield_kwh), help=f"{p.pv.kwp:.1f} kWp on {p.pv.area:.1f} m² of roof ({pv_basis})")
c[1].metric("Solar thermal", fmt(p.solar_thermal.yield_kwh),
            help=f"{p.solar_thermal.collector_area:.1f} m² of collector")
c[2].metric("Ground heat", fmt(p.ground_source), help="Heat drawn from the ground; only with a ground-source heat pump")
c[3].metric("Total", fmt(p.total))
if p.pv.requested_kwp is None:
    st.caption(f"PV assumes the whole usable roof is covered ({p.pv.kwp:.1f} kWp). "
               "Enter an array size under Inputs › Roof & production to model a specific system.")
elif p.pv.limited_by_roof:
    st.warning(f"The roof only fits {p.pv.kwp:.1f} kWp of the {p.pv.requested_kwp:g} kWp entered; "
               "PV is calculated for what fits.")

# --- Heat-loss breakdown (Output 2.1) ------------------------------------
st.subheader("Where the house loses heat")
loss = pd.DataFrame({
    "component": [LOSS_LABELS[k] for k in res.envelope.annual_loss],
    "kwh": list(res.envelope.annual_loss.values()),
})
loss["share"] = loss.kwh / loss.kwh.sum()
loss["label"] = loss.apply(lambda r: f"{r.kwh:,.0f} kWh · {r.share:.0%}", axis=1)
loss = loss.sort_values("kwh", ascending=False)

base = alt.Chart(loss).encode(
    y=alt.Y("component:N", sort=None, title=None),
    x=alt.X("kwh:Q", title="kWh per year", axis=alt.Axis(format="~s", grid=True)),
    tooltip=[alt.Tooltip("component:N", title="Component"),
             alt.Tooltip("kwh:Q", title="kWh/yr", format=",.0f"),
             alt.Tooltip("share:Q", title="Share", format=".0%")],
)
# Series and text colours per theme (dataviz reference palette, slot 1 + text-primary)
dark = getattr(st.context.theme, "type", None) == "dark"
bars = base.mark_bar(size=20, cornerRadiusEnd=4, color="#3987e5" if dark else "#2a78d6")
labels = base.mark_text(align="left", dx=6, color="#f0efec" if dark else "#0b0b0b").encode(text="label:N")
st.altair_chart((bars + labels).properties(height=40 * len(loss)), use_container_width=True)
st.caption(f"Total {res.envelope.total_loss:,.0f} kWh/yr (H = {res.envelope.h_total:,.0f} W/K × "
           f"{res.hdd:,.0f} HDD18). Solar gains offset {h.utilization * h.solar_gain:,.0f} kWh/yr of it.")
with st.expander("Show as table"):
    st.dataframe(loss[["component", "kwh", "share"]].rename(columns={"component": "Component", "kwh": "kWh/yr", "share": "Share"}),
                 hide_index=True, column_config={"kWh/yr": st.column_config.NumberColumn(format="%,.0f"),
                                                 "Share": st.column_config.NumberColumn(format="percent")})

# --- Heating-system comparison (Output 5.3) -----------------------------
st.subheader("Heating system comparison")
st.caption(f"The same heating demand ({h.demand:,.0f} kWh/yr) met by each system.")
names = {"gas_furnace": "Gas furnace", "ashp": "Air-source heat pump", "gshp": "Ground-source heat pump"}
systems = pd.DataFrame([{
    "System": names[s.system] + (" ✓" if s.system == h.selected else ""),
    "Fuel": s.fuel,
    "AFUE / COP": s.efficiency,
    "kWh/yr": s.energy,
    "GJ/yr": gj(s.energy),
} for s in h.options.values()])
st.dataframe(systems, hide_index=True, use_container_width=True, column_config={
    "System": st.column_config.TextColumn(help="✓ = the system selected for this run"),
    "AFUE / COP": st.column_config.NumberColumn(format="%.2f"),
    "kWh/yr": st.column_config.NumberColumn(format="%,.0f"),
    "GJ/yr": st.column_config.NumberColumn(format="%.1f"),
})
