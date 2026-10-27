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
    st.session_state["previous"] = st.session_state.get("current")
    st.session_state["current"] = r


def default_entry(section: str, name: str) -> dict:
    """The defaults.yaml entry behind an input field ({} if none)."""
    d = defaults()
    table = d["archetypes"][BUILDING_TYPE] if section == "building" else d.get(section, {})
    return table.get(name, {})


def review_status(key: str) -> str:
    section, name = key.split(".", 1)
    return default_entry(section, name).get("review", "")


def fmt(value: float, unit: str = "", digits: int = 0) -> str:
    return f"{value:,.{digits}f} {unit}".strip()


def fmt_signed(value: float, unit: str = "", digits: int = 0) -> str:
    """Balance with an explicit sign: + for a surplus, − for a shortfall."""
    text = f"{abs(value):,.{digits}f}"
    sign = "" if text.strip("0.,") == "" else ("+" if value > 0 else "−")
    return f"{sign}{text} {unit}".strip()


# Headline results, shared by Results and Compare: label -> (value, unit, higher_is_better)
def key_metrics(res: Results) -> dict[str, tuple[float, str, bool]]:
    b, p, h = res.balance, res.production, res.heating
    return {
        "Net balance, all energy": (b.all_energy.net, "kWh/yr", True),
        "Net balance, electricity only": (b.electricity_only.net, "kWh/yr", True),
        "Electricity consumption": (b.totals.electricity, "kWh/yr", False),
        "Gas consumption": (b.totals.gas, "kWh/yr", False),
        "Total consumption": (b.totals.combined_gj, "GJ/yr", False),
        "Total heat loss": (res.envelope.total_loss, "kWh/yr", False),
        "Space heating demand": (h.demand, "kWh/yr", False),
        "Heating intensity": (h.demand_intensity, "kWh/m²/yr", False),
        "PV production": (p.pv.yield_kwh, "kWh/yr", True),
        "PV size": (p.pv.kwp, "kWp", True),
        "Solar thermal": (p.solar_thermal.yield_kwh, "kWh/yr", True),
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
