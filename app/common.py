"""Shared helpers for the Streamlit pages: cached data, running the engine, session state."""
import sys
from dataclasses import dataclass
from pathlib import Path

import pandas as pd
import streamlit as st
import yaml

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.climate import load_weather  # noqa: E402
from engine.inputs import HouseInput  # noqa: E402
from engine.model import Results, run  # noqa: E402
from engine.resolver import ResolvedInputs, load_defaults, resolve  # noqa: E402

FIXTURE = ROOT / "tests" / "fixtures" / "test_house.yaml"
BUILDING_TYPE = "single_detached"


@st.cache_data
def weather() -> pd.DataFrame:
    return load_weather()


@st.cache_data
def defaults() -> dict:
    return load_defaults()


def test_house() -> dict:
    return yaml.safe_load(FIXTURE.read_text(encoding="utf-8"))


@dataclass(frozen=True)
class Run:
    data: dict              # the raw input, as entered
    resolved: ResolvedInputs
    results: Results


def run_house(data: dict) -> Run:
    """Validate, resolve and run. Raises pydantic ValidationError, LocationError,
    ResolveError or ValueError (impossible geometry)."""
    house = HouseInput.model_validate(data)
    resolved = resolve(house, defaults())
    return Run(data, resolved, run(resolved, weather()))


def save_run(r: Run) -> None:
    """Keep the new run as "current" and the one before it as "previous" (for Compare).

    session_state lives as long as the browser tab, so results survive moving
    between pages.
    """
    st.session_state["previous"] = st.session_state.get("current")
    st.session_state["current"] = r


def default_entry(section: str, name: str) -> dict:
    """The defaults.yaml entry behind an input field ({} if none)."""
    d = defaults()
    table = d["archetypes"][BUILDING_TYPE] if section == "building" else d.get(section, {})
    return table.get(name, {})


def review_status(key: str) -> str:
    """The defaults.yaml review tag ("TODO" / "ok") for a resolved key like "envelope.u_window"."""
    section, name = key.split(".", 1)
    return default_entry(section, name).get("review", "")


STYLE = """
<style>
/* page width and rhythm */
.block-container { max-width: 1120px; padding-top: 2.5rem; padding-bottom: 4rem; }
h1 { letter-spacing: -0.02em; }
h2, h3 { letter-spacing: -0.01em; margin-top: 0.4rem; }

/* cards: bordered containers get a white surface and a soft shadow */
[data-testid="stVerticalBlockBorderWrapper"]:has(> div > [data-testid="stVerticalBlock"]) {
  background: #ffffff;
  box-shadow: 0 1px 2px rgba(16, 24, 40, 0.04), 0 1px 3px rgba(16, 24, 40, 0.06);
}

/* metrics: quieter labels, firmer numbers */
[data-testid="stMetricLabel"] p { color: #5b6270; font-weight: 500; }
[data-testid="stMetricValue"] { font-weight: 600; letter-spacing: -0.01em; }

/* figure rows on Results: four across, so slightly smaller numbers */
[class*="st-key-figures"] [data-testid="stMetricValue"] { font-size: 1.85rem; }

/* hero number: one per view (Results net balance) */
.st-key-hero [data-testid="stMetricValue"] { font-size: 3.25rem; line-height: 1.1; }

/* small uppercase label above a title */
.eyebrow { color: #2a78d6; font-weight: 600; font-size: 0.8rem;
           letter-spacing: 0.08em; text-transform: uppercase; margin-bottom: -0.6rem; }
.lead { color: #4a5160; font-size: 1.1rem; max-width: 46rem; }

/* net-zero summary bar */
.nz-head { font-size: 2rem; font-weight: 650; letter-spacing: -0.02em; line-height: 1.2; }
.nz-head.small { font-size: 1.35rem; }
.nz-track { position: relative; height: 14px; border-radius: 7px; background: #e8ebef; margin: 0.6rem 0 0.3rem; }
.nz-fill { height: 100%; border-radius: 7px; }
.nz-scale { display: flex; justify-content: space-between; color: #6b7280; font-size: 0.8rem; }
.nz-note { color: #4a5160; font-size: 0.95rem; margin-top: 0.4rem; }
</style>
"""


def apply_style() -> None:
    st.html(STYLE)


def eyebrow(text: str) -> None:
    st.html(f'<div class="eyebrow">{text}</div>')


def fmt(value: float, unit: str = "", digits: int = 0) -> str:
    return f"{value:,.{digits}f} {unit}".strip()


def fmt_signed(value: float, unit: str = "", digits: int = 0) -> str:
    """Balance with an explicit sign: + for a surplus, − for a shortfall."""
    text = f"{abs(value):,.{digits}f}"
    # Decide the sign from the rounded text, so -0.4 shows as "0", not "−0".
    sign = "" if text.strip("0.,") == "" else ("+" if value > 0 else "−")
    return f"{sign}{text} {unit}".strip()


# Bar fill per net-zero status (the status label beside it carries the meaning in words)
STATUS_FILL = {"Net zero": "#1f9d55", "Within model uncertainty": "#e08a00", "Not net zero": "#d64545"}


def net_zero_gap(generation: float, consumption: float) -> tuple[float, str]:
    """How far a house is from net zero, as (share of use covered, headline).

    e.g. generates 7,000 of 14,000 kWh -> (0.5, "50 % away from net zero");
    generates 15,400 -> (1.1, "10 % past net zero").
    """
    if consumption <= 0:
        return 1.0, "Net zero"
    covered = generation / consumption
    gap = round(abs(1 - covered) * 100)
    if gap == 0:
        return covered, "At net zero"
    return covered, f"{gap} % {'past' if covered > 1 else 'away from'} net zero"


def net_zero_bar(generation: float, consumption: float, status: str, small: bool = False) -> None:
    """The one-glance signal: a bar filled to the share of energy use the house
    generates, with net zero at the right-hand end. Past net zero it stays full."""
    covered, headline = net_zero_gap(generation, consumption)
    width = min(covered, 1.0) * 100
    st.html(
        f'<div class="nz-head{" small" if small else ""}">{headline}</div>'
        f'<div class="nz-track"><div class="nz-fill" style="width:{width:.1f}%; '
        f'background:{STATUS_FILL[status]}"></div></div>'
        '<div class="nz-scale"><span>0 %</span><span>Net zero</span></div>'
        f'<div class="nz-note">Generates {generation:,.0f} of the {consumption:,.0f} kWh it uses '
        f"in a year ({covered:.0%}).</div>"
    )


# Headline results, shared by Results and Compare: label -> (value, unit, higher_is_better)
def key_metrics(res: Results) -> dict[str, tuple[float, str, bool]]:
    b, g, h = res.balance, res.generation, res.heating
    return {
        "Net balance, all energy": (b.all_energy.net, "kWh/yr", True),
        "Net balance, electricity only": (b.electricity_only.net, "kWh/yr", True),
        "Electricity consumption": (b.totals.electricity, "kWh/yr", False),
        "Gas consumption": (b.totals.gas, "kWh/yr", False),
        "Total consumption": (b.totals.combined_gj, "GJ/yr", False),
        "Total heat loss": (res.envelope.total_loss, "kWh/yr", False),
        "Space heating demand": (h.demand, "kWh/yr", False),
        "Heating intensity": (h.demand_intensity, "kWh/m²/yr", False),
        "PV generation": (g.pv.yield_kwh, "kWh/yr", True),
        "PV size": (g.pv.kwp, "kWp", True),
        "Solar thermal": (g.solar_thermal.yield_kwh, "kWh/yr", True),
    }


LOSS_LABELS = {
    "walls": "Main walls",
    "ceiling": "Ceiling / roof",
    "foundation_walls": "Foundation walls",
    "slab": "Basement slab",
    "windows": "Windows",
    "doors": "Doors",
    "infiltration": "Air leakage",
    "ventilation": "Ventilation",
}
