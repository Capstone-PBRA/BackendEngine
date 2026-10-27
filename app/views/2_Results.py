"""Results (Outputs 2.1, 2.3, 3.6, 4.4, 5.1, 5.3), in Output Spec order."""
import sys
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import LOSS_LABELS, eyebrow, fmt, fmt_signed  # noqa: E402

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
SYSTEM_NAMES = {"gas_furnace": "Gas furnace", "ashp": "Air-source heat pump", "gshp": "Ground-source heat pump"}


def status_badge(status: str) -> None:
    color, icon = STATUS_STYLE[status]
    st.badge(status, icon=icon, color=color, help=STATUS_HELP)


st.set_page_config(page_title="Results - PBRA", layout="wide")
eyebrow("Step 2")
st.title("Results")

run = st.session_state.get("current")
if run is None:
    st.info("No results yet. Go to **Inputs**, fill in the required fields and press **Run estimate**.",
            icon=":material/arrow_back:")
    st.stop()

res, r = run.results, run.resolved
b, p, h, t = res.balance, res.production, res.heating, res.balance.totals
kwh_per_gj = r["constants.kwh_per_gj"]
gj = lambda kwh: kwh / kwh_per_gj  # noqa: E731

floors = r["building.floors"]
st.html(f'<p class="lead">{r["building.floor_area_m2"]:,.0f} m² · {floors} storey{"s" if floors > 1 else ""} '
        f'+ basement · {SYSTEM_NAMES[h.selected].lower()} · {r["location.station_distance_km"]:.0f} km from '
        "the Calgary weather station</p>")

if r.get("envelope.rsi_slab_below_grade_unheated").source.startswith("PLACEHOLDER"):
    st.warning("The basement slab RSI is a placeholder until a sourced value is available; "
               "foundation heat loss and everything downstream depend on it.", icon=":material/warning:")

# --- Net-zero balance: both D2 views ------------------------------------
st.subheader(":material/balance: Net-zero balance")
st.caption("Production minus consumption, per year: **+** is a surplus (the house produces more than it uses), "
           "**−** is a shortfall.")
left, right = st.columns([3, 2])
with left.container(border=True, key="hero", height="stretch"):
    st.markdown("**All energy combined**")
    st.metric("Net balance, kWh/yr", fmt_signed(b.all_energy.net),
              help="PV + solar thermal + ground-source heat, minus electricity + gas")
    status_badge(b.all_energy.status)
    st.caption(f"Production {fmt(b.all_energy.production, 'kWh')} · consumption {fmt(b.all_energy.consumption, 'kWh')} "
               f"· {fmt_signed(gj(b.all_energy.net), 'GJ', 1)} net")
with right.container(border=True, height="stretch"):
    st.markdown("**Electricity only** (gas separate)")
    st.metric("Net electricity, kWh/yr", fmt_signed(b.electricity_only.net), help="PV minus electricity use")
    status_badge(b.electricity_only.status)
    st.caption(f"PV {fmt(b.electricity_only.pv, 'kWh')} · electricity {fmt(b.electricity_only.electricity, 'kWh')} · "
               f"gas still used {fmt(b.electricity_only.gas, 'kWh')} ({fmt(gj(b.electricity_only.gas), 'GJ', 1)})")
    if b.electricity_only.gas > 0:
        st.caption("This view covers electricity only; the gas above is not offset by anything.")
    if b.electricity_only.solar_thermal_offset:
        st.caption(f"Solar thermal avoids {fmt(b.electricity_only.solar_thermal_offset, 'kWh')} of water-heater fuel.")

# --- Consumption and production ------------------------------------------
st.subheader(":material/bolt: Consumption and production")
with st.container(border=True, key="figures_use"):
    st.markdown("**Consumption** · kWh per year unless noted")
    c = st.columns(4)
    c[0].metric("Electricity", fmt(t.electricity))
    c[1].metric("Gas", fmt(t.gas), help=f"{t.gas_gj:,.1f} GJ/yr")
    c[2].metric("Total, GJ", fmt(t.combined_gj, digits=1), help=f"{t.combined:,.0f} kWh/yr at {kwh_per_gj} kWh/GJ")
    c[3].metric("Heating, /m²", fmt(h.demand_intensity, digits=1),
                help=f"Space heating {h.demand:,.0f} kWh/yr over {r['building.floor_area_m2']:,.1f} m² (kWh/m²/yr)")
with st.container(border=True, key="figures_make"):
    st.markdown("**Production** · kWh per year")
    pv_basis = "your array size" if p.pv.requested_kwp is not None else "the whole usable roof"
    c = st.columns(4)
    c[0].metric("PV", fmt(p.pv.yield_kwh), help=f"{p.pv.kwp:.1f} kWp on {p.pv.area:.1f} m² of roof ({pv_basis})")
    c[1].metric("Solar thermal", fmt(p.solar_thermal.yield_kwh),
                help=f"{p.solar_thermal.collector_area:.1f} m² of collector")
    c[2].metric("Ground heat", fmt(p.ground_source),
                help="Heat drawn from the ground; only with a ground-source heat pump")
    c[3].metric("Total", fmt(p.total))
    if p.pv.requested_kwp is None:
        st.caption(f"PV covers the whole usable roof ({p.pv.kwp:.1f} kWp). Enter an array size under "
                   "Inputs › Roof & production to model a specific system.")
    elif p.pv.limited_by_roof:
        st.warning(f"The roof only fits {p.pv.kwp:.1f} kWp of the {p.pv.requested_kwp:g} kWp entered; "
                   "PV is calculated for what fits.", icon=":material/warning:")

# --- Heat-loss breakdown (Output 2.1) ------------------------------------
st.subheader(":material/thermostat: Where the house loses heat")
loss = pd.DataFrame({
    "component": [LOSS_LABELS[k] for k in res.envelope.annual_loss],
    "kwh": list(res.envelope.annual_loss.values()),
})
loss["share"] = loss.kwh / loss.kwh.sum()
loss["label"] = loss.apply(lambda row: f"{row.kwh:,.0f} kWh · {row.share:.0%}", axis=1)
loss = loss.sort_values("kwh", ascending=False)

base = alt.Chart(loss).encode(
    y=alt.Y("component:N", sort=None, title=None, axis=alt.Axis(labelFontSize=13, labelPadding=8)),
    x=alt.X("kwh:Q", title="kWh per year", axis=alt.Axis(format="~s", grid=True, tickCount=6)),
    tooltip=[alt.Tooltip("component:N", title="Component"),
             alt.Tooltip("kwh:Q", title="kWh/yr", format=",.0f"),
             alt.Tooltip("share:Q", title="Share", format=".0%")],
)
# Series and text colours per theme (dataviz reference palette, slot 1 + text-primary)
dark = getattr(st.context.theme, "type", None) == "dark"
bars = base.mark_bar(size=20, cornerRadiusEnd=4, color="#3987e5" if dark else "#2a78d6")
labels = base.mark_text(align="left", dx=6, fontSize=12, color="#f0efec" if dark else "#1d2129").encode(text="label:N")
with st.container(border=True):
    st.altair_chart((bars + labels).properties(height=38 * len(loss)).configure_view(stroke=None),
                    use_container_width=True)
    st.caption(f"Total {res.envelope.total_loss:,.0f} kWh/yr (H = {res.envelope.h_total:,.0f} W/K × "
               f"{res.hdd:,.0f} HDD18). Solar gains offset {h.utilization * h.solar_gain:,.0f} kWh/yr of it.")
    with st.expander("Show as table", icon=":material/table:"):
        st.dataframe(loss[["component", "kwh", "share"]].rename(
                         columns={"component": "Component", "kwh": "kWh/yr", "share": "Share"}),
                     hide_index=True, column_config={"kWh/yr": st.column_config.NumberColumn(format="%,.0f"),
                                                     "Share": st.column_config.NumberColumn(format="percent")})

# --- Heating-system comparison (Output 5.3) -----------------------------
st.subheader(":material/mode_fan: Heating system comparison")
st.caption(f"The same heating demand ({h.demand:,.0f} kWh/yr) met by each system.")
systems = pd.DataFrame([{
    "System": SYSTEM_NAMES[s.system] + (" ✓" if s.system == h.selected else ""),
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
