# PBRA: net-zero energy estimate for Calgary homes

TODO: Needs to be rewritten
PBRA estimates how close a single-detached house in Calgary is to **net zero**:
how much energy it uses in a year, how much its roof could generate, and the
difference between the two.

You give it five facts about the house (location, floor area, floors and the
direction it faces). Everything else has a documented default that you can
override. The result tells you:

- **how far the house is from net zero**, as one bar and a headline such as
  "52 % away from net zero", with a label: _Net zero_, _Within model uncertainty_
  or _Not net zero_
- the **net-zero balance** behind it, as a signed number (**+** surplus, **−** shortfall)
- energy **consumption** by fuel (electricity and gas, in kWh and GJ)
- **generation** from solar PV, solar hot water and a ground-source heat pump
- **where the house loses heat** (walls, windows, basement, air leakage, …)
- what the heating would cost in energy with a **gas furnace, an air-source heat
  pump or a ground-source heat pump**
- **every assumption** behind the numbers, with its source

It has two parts: a calculation **engine** (plain Python, fully tested) and a
**Streamlit app** on top of it. The app only displays what the engine works out,
so the frontend could be replaced without touching the calculations.

---

## Quick start

You need **Python 3.11 or newer**. The commands below are for Windows PowerShell,
run from the project folder.

**1. Create a virtual environment and install the packages** (first time only)

```bash
py -3.12 -m venv .venv
```

```bash
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

**2. Activate it** (each new terminal)

```bash
.\.venv\Scripts\Activate.ps1
```

If PowerShell refuses with an "execution policy" error, run this once and try again:

```bash
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
```

**3. Start the app**

```bash
streamlit run app/Home.py
```

It opens at <http://localhost:8501>. Press `Ctrl+C` in the terminal to stop it.
If that port is busy, add `--server.port 8502`.

> **macOS / Linux:** use `python3 -m venv .venv`, then `source .venv/bin/activate`;
> the other commands are the same.

> **Start it from the project folder.** The app's colours and font live in
> `.streamlit/config.toml`, which Streamlit only reads from the folder it is started in.

---

## Using the app

| Page            | What you do there                                                                                                                                                                                                                                                                                                                                                                  |
| --------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Overview**    | A short introduction. **Try the test house** opens Inputs with a real, already-evaluated house filled in.                                                                                                                                                                                                                                                                          |
| **Inputs**      | Fill in the five required fields, then press **Run estimate**. Open any of the five sections (Building, Envelope, Systems, Roof & generation, Operating conditions) to change a default. Every empty box shows the default it will use; the **?** next to a field gives its source. Insulation can be entered as metric **RSI** or imperial **R**.                                 |
| **Results**     | Two tabs. **Summary** (for everyone): one bar showing how far the house is from net zero, its status label, energy used and generated, and its largest heat loss. **Details** (for technical users): the net-zero balance in two views (below), consumption and generation, the heat-loss chart and the heating-system comparison.                                                 |
| **Assumptions** | A table of every value the run used, tagged **user** (you entered it), **standard** (from a published standard or dataset) or **default** (a project choice). Placeholders are highlighted red and values still to be reviewed amber. Below it: the tool's stated limits.                                                                                                          |
| **Compare**     | Pin a run as the **baseline**, change an input and run again. You see both net-zero bars side by side and how many percentage points closer (or further) the house got, which inputs changed, and every figure with a chip saying **Better by …** (green) or **Worse by …** (red). "Better" follows the meaning, not the sign: more generation is better, more heat loss is worse. |

**The five required fields**

| Field               | Meaning                                                                                            |
| ------------------- | -------------------------------------------------------------------------------------------------- |
| Latitude, longitude | Where the house is. Must be within **50 km** of the Calgary International Airport weather station. |
| Heated floor area   | Total heated area in m², **including the basement**.                                               |
| Floors above grade  | Storeys above the ground (the basement is added automatically).                                    |
| Front faces         | Direction of the front wall in degrees: 0 = north, 90 = east, 180 = south, 270 = west.             |

**The two net-zero views**

- **All energy combined:** all generation (PV + solar hot water + heat taken from
  the ground) minus all consumption (electricity + gas). This is how the EnerGuide
  rating counts it: a house is net zero at an EnerGuide rating of 0 GJ/yr.
- **Electricity only:** PV minus electricity use. Gas is reported separately and is
  not offset by anything, so a gas-heated house is never net zero in this view.

**The status label**

| Label                    | Rule                                |
| ------------------------ | ----------------------------------- |
| Net zero                 | generation ≥ consumption            |
| Within model uncertainty | shortfall ≤ **20 %** of consumption |
| Not net zero             | larger shortfall                    |

The 20 % is the engine's validation tolerance against EnerGuide (see
[Validation](#validation)): a smaller gap can't be told apart from zero with this tool.

---

## How the calculation works

The engine works with **annual** totals and a typical Calgary weather year. In
order:

1. **Weather.** The typical year (CWEC, 8,760 hours) gives the temperatures and
   sunshine. The **heating degree-days** at 18 °C (HDD18) measure how cold the year
   is: for each day, 18 °C minus the day's average temperature, added up over the
   year. Calgary comes to **4,890 °C·days**.
2. **House shape.** The house is a rectangle with one full basement.
   Footprint = floor area ÷ (floors + 1). From the footprint and the aspect ratio
   come the wall, window, door, roof, basement wall and slab areas and the heated
   volume. Measured areas (from an EnerGuide report, for example) can replace the
   derived ones.
3. **Heat loss.** Each part of the envelope loses heat in proportion to its area
   divided by its insulation value (U = 1 ÷ RSI):
   - walls, ceiling, basement walls, slab, windows, doors: U × area
   - **air leakage:** 0.33 × (ACH50 ÷ 12.7) × volume
   - **ventilation:** 1.2 × airflow (L/s) × (1 − heat-recovery efficiency)

   Annual loss of each part = its total (W/K) × HDD18 × 24 ÷ 1,000 kWh.

4. **Solar gains.** Sunshine through the windows, worked out with
   [pvlib](https://pvlib-python.readthedocs.io/) for each wall direction, over the whole year.
5. **Heating demand** = heat loss − η × solar gains, where η = 0.6 is the share of
   solar gain that actually reduces heating. Shown in kWh/yr and kWh/m²/yr.
6. **Heating energy.** Demand ÷ efficiency: gas furnace ÷ AFUE, heat pumps ÷ COP.
   All three systems are calculated so you can compare them; the selected one goes
   into the totals.
7. **Hot water.** Litres per day × 4.186 × (delivery − inlet temperature) ÷ 3,600 ×
   365, divided by the water heater's efficiency (UEF).
8. **Lights, appliances and fans.** 19.5 kWh/day (the EnerGuide standard) plus the
   ventilation fan's power × running hours.
9. **Generation.**
   - **Solar hot water** is sized to cover the hot-water demand first.
   - **PV** uses the rest of the usable roof (75 % of it by default), or the
     array size you enter: area × roof sunshine × module efficiency × derate × shading.
   - **Ground-source heat** (only with a ground-source heat pump) is the heat taken
     from the ground: heat delivered − electricity used.
10. **Balance.** Net = generation − consumption, in both views.

---

## Inputs, defaults and where they come from

Every default lives in **[config/defaults.yaml](config/defaults.yaml)**. Each entry
records its value, unit, source and two tags:

- `flag`: **standard** (from a published standard or dataset, e.g. the National
  Building Code or EnerGuide) or **default** (a project choice)
- `review`: **TODO** (drafted, not yet confirmed by the team) or **ok** (confirmed)

When a run starts, the **resolver** ([engine/resolver.py](engine/resolver.py)) takes
what the user entered and fills every gap from this file, recording where each
value came from. That record is the Assumptions page. To change a default, edit
the yaml (keep the source line up to date) and restart the app.

Key defaults:

| What                                                | Default                                                  | Source                                                                       |
| --------------------------------------------------- | -------------------------------------------------------- | ---------------------------------------------------------------------------- |
| Envelope (walls, ceiling, basement, windows, doors) | NBC 9.36 prescriptive values, climate zone 7A            | National Building Code (**not yet checked** against the code tables)         |
| Airtightness                                        | ACH50 2.5                                                | NBC reference house (to check)                                               |
| ACH50 → natural air changes                         | ÷ 12.7                                                   | Derived from 3,477 Calgary EnerGuide evaluations (see [Data](#data-sources)) |
| Indoor setpoint, occupants, hot water, baseload     | 21 °C, 3, 178 L/day, 19.5 kWh/day                        | EnerGuide standard operating conditions                                      |
| Heating / water heater                              | Gas furnace (AFUE 0.95) / gas tank (UEF 0.64)            | Most common existing Calgary setup                                           |
| Heat pump COPs                                      | Air-source 2.3, ground-source 3.2                        | Typical seasonal values for Calgary                                          |
| Solar utilization η                                 | 0.6                                                      | Starting value, to be calibrated                                             |
| PV                                                  | 20 % efficient modules, 0.86 derate, 75 % of roof usable | Typical module; NREL PVWatts default losses                                  |
| **Basement slab RSI**                               | **4.0, placeholder**                                     | **No source yet; waiting on GBTAC**                                          |

---

## Data sources

| Data                                                                                                             | File                                                                                        | Notes                                                                                                                                                                                                                                               |
| ---------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Weather:** Canadian Weather year for Energy Calculation (CWEC), Calgary International Airport, station 3031092 | `data/raw/CAN_AB_CALGARY-INTL-A_3031092_CWEC.csv` → cleaned to `data/clean/weather.parquet` | Converted to °C, Wh/m², m/s and Pa; timestamps are hour-ending in fixed UTC−7. The file header says _CWEC2011_, but some months come from years up to 2017, which a 2011 dataset couldn't contain, so which edition this is still needs confirming. |
| **Test house:** Post-Retrofit EnerGuide Homeowner Information Sheet (1969 split-level, evaluated 2024)           | `tests/fixtures/test_house.yaml`                                                            | Every value cites its page on the sheet; values we had to assume are marked `ASSUMPTION`.                                                                                                                                                           |
| **EnerGuide open data, 2021:** 3,477 Calgary single-detached evaluations                                         | `data/raw/energuide/calgary_sd_2021.csv`                                                    | Used to derive the ACH50 divisor (12.7). See `data/raw/energuide/SOURCE.txt`. Contains information licensed under the [Open Government Licence – Canada](https://open.canada.ca/en/open-government-licence-canada).                                 |

---

## Validation

The engine is checked against the test house's EnerGuide sheet. A check passes
within **±20 %** (the top of the proposal's 15–20 % band).

Because the slab RSI is still a placeholder, these checks are **skipped** in the
test suite (so a made-up number can't make them pass). A preview at the placeholder
value (slab RSI 4.0):

| Check                              | Engine vs sheet | Result                                                                        |
| ---------------------------------- | --------------- | ----------------------------------------------------------------------------- |
| Electricity use (cooling excluded) | +1.0 %          | pass                                                                          |
| Space heating                      | −2.4 %          | pass                                                                          |
| Foundation share of heat loss      | +17.8 %         | pass                                                                          |
| Windows share of heat loss         | −8.2 %          | pass                                                                          |
| Air leakage + ventilation share    | −35.9 %         | **known gap**: how HOT2000 treats heat-recovery ventilation isn't matched yet |

Run the comparison yourself:

```bash
python scripts/validate.py
```

Try another slab value with `--slab-rsi`, e.g. `python scripts/validate.py --slab-rsi 5`.

---

## Known limits

- **Annual method only:** no monthly results and no space cooling.
- **No resilience estimate** (Output 2.4, e.g. how many hours a house stays warm in a
  winter power outage). Deferred; it needs a definition and a thermal-mass default first.
- **Calgary only** (within 50 km of the weather station).
- **Single-detached houses with a full basement** only.
- **Basement slab insulation is a placeholder** (RSI 4.0) until a sourced value arrives.
- **Air leakage + ventilation** is under-estimated against the test house (about −36 % of its share).
- **PV is probably about 8 % high:** only a 14 % derate is applied, with no panel-temperature or inverter loss.
  With no array size entered, PV assumes the **whole usable roof** is covered.
- **Solar hot water is sized to 100 % of annual demand**, which a Calgary winter can't actually deliver.
- **Building-code values are from memory** and must be checked against the NBC tables.
- **η = 0.6** is a starting value, still to be calibrated.

---

## Project structure

```
.
├── app/                      Streamlit app (display only)
│   ├── Home.py               entry point: navigation + shared style
│   ├── common.py             cached data, running the engine, formatting
│   └── views/                the five pages
│       ├── home.py           Overview
│       ├── 1_Inputs.py
│       ├── 2_Results.py
│       ├── 3_Assumptions.py
│       └── 4_Compare.py
├── engine/                   the calculation (no Streamlit)
│   ├── inputs.py             input models (pydantic): what a house can be described with
│   ├── resolver.py           user input + defaults → tagged values (Assumptions page)
│   ├── climate.py            weather, HDD, sun position, sunshine on walls and roof
│   ├── geometry.py           areas and volume
│   ├── envelope.py           heat loss by component
│   ├── heating.py            heating demand and the three systems
│   ├── dhw.py                hot water
│   ├── baseload.py           lights, appliances, fans
│   ├── generation.py         PV, solar hot water, ground-source heat
│   ├── balance.py            totals, both net-zero views, status label
│   └── model.py              run(): calls every module in order
├── config/defaults.yaml      every default, with source and review status
├── data/
│   ├── raw/                  original weather CSV and the EnerGuide subset
│   └── clean/weather.parquet cleaned weather used by the engine
├── scripts/
│   ├── clean_weather.py      raw CWEC CSV → weather.parquet
│   ├── validate.py           engine vs the test house's EnerGuide sheet
│   ├── load_opendata.py      City of Calgary addresses + buildings → PostGIS
│   └── energuide_calgary.py  EnerGuide open data → Calgary subset → ACH50 divisor
├── tests/                    pytest suite (one file per module, plus the app)
└── .streamlit/config.toml    app theme
```

---

## For developers

**Run the tests**

```bash
python -m pytest -q
```

Expect about 520 passed and 72 skipped. The skipped ones are the database tests, which
run once a test database is set (see [docs/database.md](docs/database.md): about 587
passed then), and the 5 EnerGuide sheet checks, which wait on the slab RSI.

**Run the API**

```bash
uvicorn api.main:app --reload
```

Interactive docs at http://localhost:8000/docs. The frontend contract, the error format
and the mock server are described in **[docs/api/README.md](docs/api/README.md)**.
After changing an endpoint, re-export the contract (CI checks it):

```bash
python scripts/export_openapi.py
```

**Use the engine without the app**

```python
from engine.climate import load_weather
from engine.inputs import HouseInput
from engine.model import run
from engine.resolver import resolve

house = HouseInput.model_validate({
    "location": {"latitude": 51.05, "longitude": -114.07},
    "building": {"building_type": "single_detached", "floor_area_m2": 200,
                 "floors": 2, "orientation_deg": 180},
    "roof": {"pv_size_kwp": 6},          # any optional field can be added like this
})
results = run(resolve(house), load_weather())
print(results.balance.all_energy.net, results.balance.all_energy.status)
```

**Other scripts**

| Command                               | What it does                                                                                                                                                |
| ------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `python scripts/clean_weather.py`     | Rebuilds `weather.parquet` from the raw CSV and checks it (8,760 rows, no missing values).                                                                  |
| `python scripts/energuide_calgary.py` | Re-derives the ACH50 divisor from the saved Calgary subset. Add `--refresh` to download and filter the 2021 file again (about 375 MB streamed, about 90 s). |

**Good to know**

- **Restart Streamlit after editing `engine/` or `app/common.py`.** It reloads the
  page files on its own, but keeps the old engine and helpers until restarted.
- New input fields go in `engine/inputs.py` **and** `config/defaults.yaml` under
  the same name; the resolver matches them by name. Add the field to the Inputs
  page in `app/views/1_Inputs.py`.
- The engine is checked against hand calculations module by module; keep it that
  way when changing a formula.

---

## Open items

- **Basement slab RSI** (effective, including the soil): ideally the test house's HOT2000 (`.h2k`) file from GBTAC.
- **Test house PV array size**, orientation, location and per-window areas, to check PV and tighten the fixture.
- **Air leakage + ventilation gap:** match how HOT2000 accounts for the heat-recovery ventilator.
- **Check the NBC 9.36 values** and every default still marked `review: TODO`.
- **Calibrate η** and consider a lower PV derate.
- **Confirm the weather file's edition** (CWEC2011 vs a newer release).
- **Resilience (Output 2.4):** decide what it means (e.g. hours above 15 °C in a winter outage, or hours of backup power) before it can be calculated and compared.
