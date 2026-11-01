"""Inputs (Output 1.1): required fields in a form, optional fields in collapsible sections."""
import sys
from dataclasses import dataclass
from pathlib import Path

import streamlit as st
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import default_entry, eyebrow, fmt_signed, run_house, save_run, test_house  # noqa: E402

from engine.resolver import LocationError, ResolveError  # noqa: E402

st.set_page_config(page_title="Inputs - PBRA", layout="wide")


@dataclass(frozen=True)
class Field:
    name: str
    label: str
    # float | int | insulation | select | bool | split | measured | optional (no default)
    kind: str = "float"
    options: tuple = ()
    help: str = ""


FACADES = ("N", "E", "S", "W")

OPTION_LABELS = {
    "full_basement": "Full basement",
    "gas_furnace": "Gas furnace", "ashp": "Air-source heat pump", "gshp": "Ground-source heat pump",
    "gas_tank": "Gas tank", "electric_tank": "Electric tank",
    "condensing_tankless": "Condensing tankless", "heat_pump": "Heat pump",
    "pitched_attic": "Pitched roof with attic", "cathedral": "Cathedral ceiling", "flat": "Flat roof",
    "match_dhw_demand": "Sized to hot-water demand", "all": "All hours of the year",
    True: "Yes", False: "No",
}

SECTIONS = {
    "building": ("Building", [
        Field("aspect_ratio", "Aspect ratio (length ÷ width)"),
        Field("storey_height", "Storey height"),
        Field("foundation_type", "Foundation type", "select", ("full_basement",)),
        Field("basement_wall_height", "Basement wall height"),
        Field("basement_above_grade_height", "Basement height above grade"),
        Field("window_to_wall_ratio", "Window-to-wall ratio"),
        Field("window_split", "Window share by facade", "split"),
        Field("door_area", "Door area"),
        Field("wall_area", "Measured net wall area", "measured"),
        Field("ceiling_area", "Measured ceiling area", "measured"),
        Field("window_area", "Measured window area", "measured"),
        Field("basement_wall_area", "Measured basement wall area", "measured"),
        Field("slab_area", "Measured basement slab area", "measured"),
    ]),
    "envelope": ("Envelope", [
        Field("rsi_attic_ceiling", "Attic ceiling insulation", "insulation"),
        Field("rsi_cathedral_or_flat_roof", "Cathedral / flat roof insulation", "insulation"),
        Field("rsi_above_grade_wall", "Above-grade wall insulation", "insulation"),
        Field("rsi_floor_over_unheated", "Floor over unheated space", "insulation"),
        Field("rsi_foundation_wall", "Foundation wall insulation", "insulation"),
        Field("rsi_slab_below_grade_unheated", "Basement slab insulation (effective, incl. soil)", "insulation"),
        Field("u_window", "Window U-value"),
        Field("u_door", "Door U-value"),
        Field("shgc_window", "Window solar heat gain coefficient (SHGC)"),
        Field("ach50", "Airtightness (ACH50)"),
        Field("ventilation_rate", "Ventilation rate"),
        Field("hrv_recovery_efficiency", "HRV heat recovery efficiency"),
        Field("ach50_to_natural_divisor", "ACH50 divisor (model assumption)"),
    ]),
    "systems": ("Systems", [
        Field("heating_system", "Heating system", "select", ("gas_furnace", "ashp", "gshp")),
        Field("dhw_heater", "Water heater", "select", ("gas_tank", "electric_tank", "condensing_tankless", "heat_pump")),
        Field("furnace_afue", "Furnace AFUE"),
        Field("ashp_cop", "Air-source heat pump COP"),
        Field("gshp_cop", "Ground-source heat pump COP"),
        Field("dhw_uef", "Water heater UEF"),
        Field("hrv_fan_power", "HRV fan power"),
        Field("hrv_run_hours", "HRV running hours"),
    ]),
    "roof": ("Roof & generation", [
        Field("roof_type", "Roof type", "select", ("pitched_attic", "cathedral", "flat")),
        Field("roof_pitch", "Roof pitch"),
        Field("solar_thermal_enabled", "Include solar thermal", "bool"),
        Field("pv_size_kwp", "PV array size (kWp)", "optional",
              help="An existing or planned array. Leave blank to cover the whole usable roof."),
        Field("pv_usable_roof_fraction", "PV usable roof fraction"),
        Field("pv_module_efficiency", "PV module efficiency"),
        Field("pv_system_derate", "PV system derate"),
        Field("pv_shading_factor", "PV shading factor"),
        Field("solar_thermal_collector_efficiency", "Solar thermal collector efficiency"),
        Field("ground_albedo", "Ground albedo (model assumption)"),
        Field("solar_thermal_sizing_rule", "Solar thermal sizing (model assumption)", "select", ("match_dhw_demand",)),
    ]),
    "operating": ("Operating conditions", [
        Field("indoor_setpoint", "Indoor setpoint",
              help="Shown for reference: the annual HDD18 method does not use it."),
        Field("occupants", "Occupants", "int"),
        Field("dhw_draw", "Hot water use"),
        Field("baseload_electricity", "Lights, appliances and other electricity"),
        Field("water_inlet_temp", "Water inlet temperature"),
        Field("water_delivery_temp", "Hot water delivery temperature"),
        Field("solar_utilization_factor", "Solar utilization factor η (model assumption)"),
        Field("solar_gain_hours", "Solar gain hours (model assumption)", "select", ("all",)),
    ]),
}

SECTION_ICONS = {
    "building": ":material/house:",
    "envelope": ":material/layers:",
    "systems": ":material/mode_fan:",
    "roof": ":material/solar_power:",
    "operating": ":material/thermostat:",
}

REQUIRED = [
    ("location", "latitude", "Latitude", "%.4f", "e.g. 51.0447"),
    ("location", "longitude", "Longitude", "%.4f", "e.g. -114.0719"),
    ("building", "floor_area_m2", "Heated floor area incl. basement (m²)", "%.1f", "e.g. 200"),
    ("building", "floors", "Floors above grade", "%d", "e.g. 2"),
    ("building", "orientation_deg", "Front faces (°, 0 = N, 90 = E, 180 = S)", "%.0f", "e.g. 180"),
]


def key(section: str, name: str) -> str:
    """Widget key for a field, e.g. "envelope.u_window". Same naming as the engine."""
    return f"{section}.{name}"


def all_keys() -> list[str]:
    """Every widget key on the form. Some fields need more than one widget:
    a window split has four boxes (N, E, S, W) and insulation has a value + RSI/R switch.
    """
    keys = [key(s, n) for s, n, *_ in REQUIRED]
    for section, (_, fields) in SECTIONS.items():
        for f in fields:
            k = key(section, f.name)
            if f.kind == "split":
                keys += [f"{k}.{c}" for c in FACADES]
            elif f.kind == "insulation":
                keys += [k, f"{k}.unit"]
            else:
                keys.append(k)
    return keys


def hint(section: str, f: Field) -> str:
    """Help text describing a field's default, e.g. "Default: 1.6 W/m2K (standard)"."""
    if f.kind == "measured":
        return "Default: worked out from floor area and floors"
    if f.kind == "optional":
        return ""
    entry = default_entry(section, f.name)
    if not entry:
        return ""
    value, unit = entry["value"], entry.get("unit", "-")
    # a default can be a table (water-heater UEF by type): show every row
    if isinstance(value, dict):
        value = ", ".join(f"{OPTION_LABELS.get(k, k)} {v}" for k, v in value.items())
    else:
        value = OPTION_LABELS.get(value, value)
    unit = "" if unit == "-" else f" {unit}"
    source = entry.get("source", "")
    flag = "PLACEHOLDER" if source.startswith("PLACEHOLDER") else entry.get("flag", "")
    return f"Default: {value}{unit} ({flag})"


def placeholder(section: str, f: Field) -> str:
    """Short default shown inside an empty number box, e.g. 'default 3.08'."""
    value = default_entry(section, f.name).get("value")
    if f.kind == "measured":
        return "derived"
    if f.kind == "optional":
        return "fills usable roof"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return f"default {value:g}"
    return "default"


def clear_form() -> None:
    """Blank every field (button callback: runs before the widgets are drawn)."""
    for k in all_keys():
        st.session_state[k] = "RSI" if k.endswith(".unit") else None


def load_test_house() -> None:
    """Fill the form from tests/fixtures/test_house.yaml.

    Widgets show whatever is stored under their key in session state, so writing
    the fixture's values there (before the widgets are drawn) fills the form.
    """
    clear_form()
    for section, values in test_house().items():
        for name, value in values.items():
            k = key(section, name)
            # insulation is stored as {"rsi": 5.17} or {"r": 20}: value box + unit switch
            if isinstance(value, dict) and name.startswith("rsi_"):
                unit = "RSI" if "rsi" in value else "R"
                st.session_state[k] = value[unit.lower()]
                st.session_state[f"{k}.unit"] = unit
            elif isinstance(value, dict):   # window split: one box per facade
                for c in FACADES:
                    st.session_state[f"{k}.{c}"] = value.get(c)
            else:
                st.session_state[k] = value


def widget(section: str, f: Field) -> None:
    """Draw the right input for a field's kind. Every widget starts empty (None),
    and empty means "use the default", so nothing is sent to the engine for it."""
    k, help_text = key(section, f.name), " ".join(filter(None, [hint(section, f), f.help]))
    if f.kind == "select" or f.kind == "bool":
        # None is the first option and stands for "keep the default"
        options = (None, True, False) if f.kind == "bool" else (None, *f.options)
        default = hint(section, f).removeprefix("Default: ")
        # an empty selectbox shows its placeholder, not format_func(None)
        st.selectbox(f.label, options, key=k, help=help_text, placeholder=f"Default ({default})",
                     format_func=lambda v: f"Default ({default})" if v is None else OPTION_LABELS.get(v, v))
    elif f.kind == "split":
        st.caption(f"{f.label} (fractions that add up to 1). {help_text}")
        for col, c in zip(st.columns(4), FACADES):
            col.number_input(c, key=f"{k}.{c}", min_value=0.0, max_value=1.0, step=0.05, placeholder="default")
    elif f.kind == "insulation":
        left, right = st.columns([3, 1])
        left.number_input(f.label, key=k, min_value=0.0, step=0.1, help=help_text,
                          placeholder=placeholder(section, f))
        right.radio("Unit", ("RSI", "R"), key=f"{k}.unit", horizontal=True)
    elif f.kind == "int":
        st.number_input(f.label, key=k, min_value=0, step=1, help=help_text, placeholder=placeholder(section, f))
    else:
        st.number_input(f.label, key=k, step=0.01, help=help_text, placeholder=placeholder(section, f))


def collect() -> dict:
    """Form values -> HouseInput data, leaving out every field left blank.

    The result has the same nested shape as tests/fixtures/test_house.yaml, e.g.
    {"location": {...}, "building": {...}, "envelope": {"u_window": 1.2}}; the
    engine's resolver then fills every left-out field from the defaults.
    """
    get = st.session_state.get
    data = {"location": {}, "building": {"building_type": "single_detached"}}
    for section, name, *_ in REQUIRED:
        if get(key(section, name)) is not None:
            data.setdefault(section, {})[name] = get(key(section, name))
    for section, (_, fields) in SECTIONS.items():
        out = data.setdefault(section, {})
        for f in fields:
            k = key(section, f.name)
            if f.kind == "split":
                # if any facade is filled in, send all four (blank = 0); the input
                # model then checks they add up to 1
                split = {c: get(f"{k}.{c}") for c in FACADES}
                if any(v is not None for v in split.values()):
                    out[f.name] = {c: v or 0.0 for c, v in split.items()}
            elif get(k) is None:
                continue
            elif f.kind == "insulation":
                out[f.name] = {get(f"{k}.unit", "RSI").lower(): get(k)}
            else:
                out[f.name] = get(k)
    return data


def show_validation_errors(err: ValidationError) -> None:
    """Turn pydantic's error list into one readable message, naming each field."""
    lines = []
    for e in err.errors():
        where = ".".join(str(p) for p in e["loc"]) or "input"
        lines.append(f"- **{where}**: {e['msg']}")
    st.error("Please fix these inputs:\n\n" + "\n".join(lines))


# --- page -----------------------------------------------------------------
# Streamlit drops widget values when the user leaves the page, so the form is
# kept in a plain session key and restored from it on return.
SAVED = "_inputs_form"
saved = st.session_state.get(SAVED, {})
for k in all_keys():
    if k not in st.session_state:
        st.session_state[k] = saved.get(k, "RSI" if k.endswith(".unit") else None)
# "Try the test house" on the Overview page
if st.session_state.pop("_load_test_house", False):
    load_test_house()

eyebrow("Step 1")
st.title("Describe the house")
st.html('<p class="lead">Fill in the five required fields. Everything else is optional: '
        "leave it blank and the documented default is used.</p>")

with st.container(horizontal=True, gap="small"):
    st.button("Load test house", on_click=load_test_house, icon=":material/science:", width="content",
              help="The post-retrofit EnerGuide test house used for validation")
    st.button("Clear all", on_click=clear_form, icon=":material/restart_alt:", width="content")

with st.form("house"):
    st.subheader(":material/push_pin: Required", anchor=False)
    cols = st.columns(3)
    for i, (section, name, label, fmt_, example) in enumerate(REQUIRED):
        kwargs = {"step": 1, "min_value": 1} if name == "floors" else {}
        cols[i % 3].number_input(label, key=key(section, name), format=fmt_, placeholder=example, **kwargs)
    cols[len(REQUIRED) % 3].selectbox("Building type", ["Single-detached"], disabled=True)

    st.subheader(":material/tune: Optional", anchor=False)
    st.caption("Each blank box shows the default it will use; the ? next to a field gives its source.")
    for section, (title, fields) in SECTIONS.items():
        with st.expander(title, icon=SECTION_ICONS[section]):
            grid = st.columns(2)
            for i, f in enumerate(fields):
                with grid[i % 2] if f.kind != "split" else st.container():
                    widget(section, f)

    st.write("")
    submitted = st.form_submit_button("Run estimate", type="primary", icon=":material/play_arrow:")

st.session_state[SAVED] = {k: st.session_state.get(k) for k in all_keys()}

if submitted:
    try:
        save_run(run_house(collect()))
    except ValidationError as err:
        show_validation_errors(err)
    except (LocationError, ResolveError, ValueError) as err:
        st.error(str(err))
    else:
        r = st.session_state["current"].results
        st.success(
            f"Done. Net balance (all energy): {fmt_signed(r.balance.all_energy.net, 'kWh/yr')}. "
            "Open **Results** in the sidebar for the full breakdown.",
            icon=":material/check_circle:",
        )
