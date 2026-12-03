# PBRA API endpoints (T05 handoff)

Every endpoint of the deployed API, its full URL, what to send, and what comes back.
The example responses are **real**, captured from Azure on Dec 3 (long lists cut down,
marked `…`).

| | |
|---|---|
| **Base URL** | `https://pbra-api.redground-56ab2195.canadacentral.azurecontainerapps.io` |
| **Interactive docs** | [`/docs`](https://pbra-api.redground-56ab2195.canadacentral.azurecontainerapps.io/docs) (try every call in the browser) |
| **Exact contract** | [`contract/openapi.json`](../../contract/openapi.json) (OpenAPI 3.1, generated from the code) |
| **Login** | None. Keep the `project_id` (e.g. in the page URL) to come back to a project. |
| **Format** | JSON in and out (`Content-Type: application/json`), except the report (HTML). |
| **CORS** | `http://localhost:3000` and `http://localhost:5173`. Send David your deployed frontend URL to add it. |

In the URLs below, `{BASE}` is the base URL above. Ids are 32-character hex strings.

**Contents:** [Health](#health) · [Form](#form-fields) · [Projects and options](#projects-and-options) ·
[Property lookup](#property-lookup) · [Inputs](#inputs) · [Runs](#runs) ·
[Results](#explaining-and-improving-a-run) · [Validation](#validation-case) ·
[Documents](#documents) · [Errors](#errors)

---

## Health

### `GET {BASE}/health`
Is the API process up? No database check.
```json
200 {"status": "ok"}
```

### `GET {BASE}/health/ready`
Can it serve requests (database reachable)? Use it before a demo.
```json
200 {"status": "ready"}
```
503 if the database is stopped or unreachable.

---

## Form fields

### `GET {BASE}/v1/input-fields`
Every input the engine takes (59), to build the form from.
```json
200 {
  "fields": [
    {"key": "location.latitude", "section": "location", "name": "latitude",
     "required": true, "kind": "number", "unit": "deg", "options": null,
     "minimum": -90.0, "maximum": 90.0, "default": null, "default_flag": null,
     "default_source": null, "provisional": false},
    {"key": "building.building_type", "section": "building", "name": "building_type",
     "required": true, "kind": "choice", "unit": "-", "options": ["single_detached"], …},
    …
  ]
}
```
- `kind`: `number`, `integer`, `boolean`, `choice` (pick from `options`), `insulation`
  (value is `{"rsi": 3.5}` or `{"r": 20}`), `object`.
- Six are `required`: latitude, longitude, building type, floor area, floors, orientation.
  For the rest, show `default` as the hint; `provisional: true` means a draft default.

---

## Projects and options

A **project** is one house. It has one or more **options** (design variants), each with
its own inputs and runs. Every project starts with a `Default` option whose id equals the
project id.

### `POST {BASE}/v1/projects`
Body: `{"name": "103 Huntford"}`
```json
201 {
  "project_id": "6611a7f371c443b0987117f453bfaa4a",
  "name": "103 Huntford",
  "created_at": "2026-12-03T18:36:11.431145+00:00",
  "options": [
    {"option_id": "6611a7f371c443b0987117f453bfaa4a",
     "project_id": "6611a7f371c443b0987117f453bfaa4a",
     "name": "Default", "is_default": true,
     "created_at": "2026-12-03T18:36:11.431145+00:00"}
  ]
}
```
422 `request_invalid` if `name` is missing.

### `GET {BASE}/v1/projects/{project_id}`
Same shape as above, with every option. 404 if unknown.

### `POST {BASE}/v1/projects/{project_id}/options`
Add a design option. Body: `{"name": "Retrofit A", "copy_from": "<option_id>"}`
(`copy_from` optional: copies that option's inputs).
```json
201 {"option_id": "cf3c19d84dda4532b84a823890a6c6ff",
     "project_id": "6611a7f371c443b0987117f453bfaa4a",
     "name": "Retrofit A", "is_default": false,
     "created_at": "2026-12-03T18:36:27.616143+00:00"}
```
409 `conflict` if the name is already used in this project. 404 if the project is unknown.

### `GET {BASE}/v1/options/{option_id}`
One option (shape as above). 404 if unknown.

---

## Property lookup

City of Calgary open data: addresses, roof outlines, 2023 building heights. **Only the
loaded area can be found** (currently Thorncliffe / Huntington Hills).

### `GET {BASE}/v1/properties/search?q=103 huntford&limit=10`
Addresses as the user types. `q` at least 3 characters; `limit` 1-25 (default 10).
Starts-with matches first, then close spellings (`103 hunford` still finds it).
```json
200 {
  "query": "103 huntford",
  "results": [
    {"address_id": 425427, "address": "103 HUNTFORD CL NE",
     "latitude": 51.11281810248577, "longitude": -114.06151667568957},
    {"address_id": 424945, "address": "100 HUNTFORD CL NE", …},
    …
  ]
}
```
An empty `results` list means no match. 503 `open_data_unavailable` if no data is loaded.

### `GET {BASE}/v1/properties/lookup?address_id=425427`
### `GET {BASE}/v1/properties/lookup?latitude=51.1129&longitude=-114.0614`
One house: by `address_id` (from search) **or** a map click (`latitude` + `longitude`).
Add `&building_id=...` to use a different outline. Nothing is saved.
```json
200 {
  "address": {"address_id": 425427, "address": "103 HUNTFORD CL NE",
              "latitude": 51.11281810248577, "longitude": -114.06151667568957},
  "building": {
    "building_id": 517923, "type": "Residential Roof Outline", "distance_m": 5.4,
    "footprint": {"type": "MultiPolygon", "coordinates": [[[[-114.061447, 51.1128403], …]]]}
  },
  "location": {"latitude": 51.112933, "longitude": -114.061428,
               "station_name": "CALGARY INTL A", "station_distance_km": 2.9},
  "measurements": {
    "footprint_area_m2": 218.0, "perimeter_m": 59.1,
    "length_m": 14.84, "width_m": 14.7, "aspect_ratio": 1.01,
    "orientation_deg": 142.1, "orientation_compass": "S",
    "rectangularity": 1.0, "height_m": 4.74
  },
  "inputs": {
    "location.latitude": {"value": 51.112933, "unit": "deg", "source": "retrieved",
                          "source_ref": "uc4c-6kbd@2026-12-01T14:14:23+00:00#row-…"},
    …
  },
  "flags": [
    {"code": "includes_eaves", "severity": "info",
     "message": "The outline is the roof edge, so it includes the eaves overhang; walls enclose a little less area."},
    {"code": "orientation_ambiguous", "severity": "warning",
     "message": "Nearly square (aspect 1.01): which side is the long side, and so the orientation, is uncertain."},
    {"code": "street_faces_short_side", "severity": "info", "message": "…"}
  ],
  "datasets": [
    {"source_id": "9zvu-p8uz", "name": "Parcel Address", "version": "2026-12-03T14:07:42+00:00"},
    {"source_id": "uc4c-6kbd", "name": "Buildings", "version": "2026-12-01T14:14:23+00:00"},
    {"source_id": "cchr-krqg", "name": "3D Buildings - Citywide", "version": "2023-01-11T16:11:26+00:00"}
  ]
}
```
- `building.footprint` is GeoJSON (WGS 84): draw it on the map.
- `orientation_deg`: the direction the front faces, clockwise from north (180 = south).
- `height_m` is `null` when the 2023 survey doesn't cover the house.
- `building` is `null` when there's no house outline within 30 m (flag `no_building`).
- 404 `no address or building near this point` for a click outside the loaded area;
  `no address ...` / `no building ...` for an unknown `address_id` / `building_id`. 422 `request_invalid` if you give neither or both selectors.

**Flags** (show warnings next to the value):

| `code` | Severity | Meaning |
|---|---|---|
| `outside_weather_range` | blocking | More than 50 km from the weather station; saving is refused |
| `no_building` | warning | No house outline within 30 m: ask for size and orientation |
| `not_a_house` | warning | The chosen outline is a garage, school, ... |
| `no_height` | warning | Not in the 2023 height survey: ask for the number of storeys |
| `orientation_ambiguous` | warning | Nearly square: the orientation is uncertain |
| `irregular_shape` | warning | L-shape or wings: length and width are approximate |
| `no_address` | info | No address point within 30 m of the clicked building |
| `includes_eaves` | info | The outline is the roof edge, a little bigger than the walls |
| `street_faces_short_side` | info | Results are unaffected |
| `front_unknown` | info | No address to show the street; results are unaffected |

### `PUT {BASE}/v1/projects/{project_id}/property`
Save the house to the project (replaces an earlier one). Body: `{"address_id": 425427}`
or `{"latitude": 51.1129, "longitude": -114.0614}` (optionally `"building_id"`). The
server repeats the lookup itself.
```json
200 {
  "property_id": "ca5bd4d944f6494a9dfd18ad36210de5",
  "project_id": "6611a7f371c443b0987117f453bfaa4a",
  "saved_at": "2026-12-03T18:36:11.902175+00:00",
  "lookup": { …the whole lookup response above… }
}
```
422 `property_not_supported` if the house has a blocking flag. 404 if the project or
address is unknown.

### `GET {BASE}/v1/projects/{project_id}/property`
The saved property (same shape as the PUT response). 404 if none saved yet.

### `POST {BASE}/v1/options/{option_id}/inputs/from-property`
Fill the option's inputs from its project's saved property. No body.
```json
200 {
  "inputs": { …the same shape as GET /v1/options/{option_id}/inputs… },
  "applied": ["location.latitude", "location.longitude", "building.aspect_ratio",
              "building.orientation_deg", "building.floors", "building.floor_area_m2"],
  "kept": [],
  "flags": [
    …the property's flags…,
    {"code": "storeys_estimated", "severity": "info",
     "message": "1 storey(s) above ground, estimated from the building's height (4.74 m, 2023 survey): check it."},
    {"code": "storeys_unclear", "severity": "warning", "message": "…enter the number of storeys if 1 is wrong."},
    {"code": "floor_area_estimated", "severity": "info",
     "message": "Heated floor area 379.0 m2 = 189 m2 footprint (outline less 0.5 m of eaves per side) x 1 storey(s) plus a full basement."}
  ]
}
```
- Values the user typed (or a document gave) are **never replaced**: they're listed in `kept`.
- Call it again after re-picking the house: older retrieved values are replaced.
- 409 `no_property` if the project has no saved property.

---

## Inputs

### `GET {BASE}/v1/options/{option_id}/inputs`
The option's input rows and what still stops a run.
```json
200 {
  "option_id": "6611a7f371c443b0987117f453bfaa4a",
  "saved": true,
  "inputs": {
    "building.floors": {"value": 1, "unit": "storeys", "source": "retrieved",
                        "source_ref": "uc4c-6kbd@…; estimated from height 4.74 m"},
    "building.floor_area_m2": {"value": 379.0, "unit": "m2", "source": "retrieved", "source_ref": "…"},
    "building.building_type": {"value": "single_detached", "source": "user"},
    …
  },
  "readiness": {"ready": true, "missing": [], "unconfirmed": []},
  "warnings": []
}
```
- `saved: false` and empty `inputs` for a new option.
- `warnings` can hold `floor_area_mismatch` (a typed floor area outside 0.8-1.25 x what
  the outline suggests). It doesn't stop a run.

### `PATCH {BASE}/v1/options/{option_id}/inputs`
Save the inputs. **Replaces the whole set**: send every row you want kept.
```json
{
  "inputs": {
    "location.latitude":       {"value": 51.112933, "source": "retrieved"},
    "location.longitude":      {"value": -114.061428, "source": "retrieved"},
    "building.building_type":  {"value": "single_detached", "source": "user"},
    "building.floor_area_m2":  {"value": 200, "unit": "m2", "source": "user"},
    "building.floors":         {"value": 2, "source": "user"},
    "building.orientation_deg":{"value": 142.1, "source": "retrieved"},
    "envelope.rsi_wall":       {"value": {"r": 20}}
  }
}
```
Response: same as GET. `source` is `user` (default), `retrieved` or `document`.
422 `unprocessable` for an unknown key; 422 `request_invalid` for a malformed body.

---

## Runs

### `POST {BASE}/v1/options/{option_id}/runs`
Run the assessment on the option's saved inputs. No body. Takes about 0.2 s.
```json
201 {
  "run_id": "a99ffffde2624049b4516f06ea2327ba",
  "project_id": "6611a7f371c443b0987117f453bfaa4a",
  "parent_run_id": null,
  "created_at": "2026-12-03T18:36:12.493125+00:00",
  "engine_version": "4ad028447c76",
  "defaults_hash": "9e146d9524d3",
  "status_label": "Net zero",
  "basis": {"hdd18": 4890.39, "station_name": "CALGARY INTL A",
            "station_distance_km": 2.9, "weather_file": "data/clean/weather.parquet"},
  "outputs": {
    "2.1": {"total_kwh": …, "by_component_kwh": {…}, "h_total_w_per_k": …, "solar_gain_offset_kwh": …},
    "2.3": {"demand_kwh": 25785.2, "demand_intensity_kwh_per_m2": 68.03,
            "loss_kwh": 30371.1, "solar_gain_kwh": 7643.2, "solar_utilization": 0.6},
    "3.6": {"electricity_kwh": 7643.1, "gas_kwh": 32572.2, "combined_kwh": 40215.3,
            "combined_gj": 144.76, "gas_gj": 117.25},
    "4.4": {"total_kwh": …, "pv_kwh": …, "pv_kwp": …, "pv_area_m2": …, "solar_thermal_kwh": …, …},
    "5.1": {
      "all_energy": {"generation_kwh": 43859.3, "consumption_kwh": 40215.3,
                     "net_all_kwh": 3644.0, "status_label": "Net zero"},
      "electricity_only": {"pv_kwh": 40384.2, "electricity_kwh": 7643.1,
                           "net_elec_kwh": 32741.1, "status_label": "Net zero", …},
      "uncertainty_band": 0.2
    },
    "5.3": [
      {"system": "gas_furnace", "fuel": "gas", "efficiency": 0.95,
       "energy_kwh": 27142.3, "energy_gj": 97.7, "selected": true, …},
      …3 more heating systems…
    ]
  },
  "validation": null
}
```
| Output key | What |
|---|---|
| `2.1` | Heat loss by component |
| `2.3` | Space-heating demand |
| `3.6` | Consumption by fuel |
| `4.4` | On-site generation (PV, solar thermal, ground source) |
| `5.1` | Net-zero balance (all energy, and electricity only) |
| `5.3` | Heating systems compared (`selected: true` is the one modelled) |

`status_label`: "Net zero", "Within model uncertainty" or "Not net zero".

422 `incomplete_inputs` if the inputs aren't ready:
```json
{"code": "incomplete_inputs",
 "message": "The option can't be run yet: 1 input(s) need attention.",
 "detail": {"missing": ["building.building_type"], "unconfirmed": [], "invalid": []}}
```

### `GET {BASE}/v1/runs/{run_id}`
A stored run, exactly as returned when it was made. Runs never change. 404 if unknown.

### `GET {BASE}/v1/options/{option_id}/runs`
The option's run history, oldest first.
```json
200 {"option_id": "6611a7f371c443b0987117f453bfaa4a",
     "runs": [{"run_id": "a99ffffde2624049b4516f06ea2327ba", "parent_run_id": null,
               "created_at": "2026-12-03T18:36:12.493125+00:00",
               "engine_version": "4ad028447c76", "defaults_hash": "9e146d9524d3"}, …]}
```

---

## Explaining and improving a run

### `GET {BASE}/v1/runs/{run_id}/assumptions`
Every value the run used and where it came from, plus the method's limits.
```json
200 {
  "run_id": "a99ffffde2624049b4516f06ea2327ba", "project_id": "…", "created_at": "…",
  "engine_version": "4ad028447c76", "defaults_hash": "9e146d9524d3",
  "values": [
    {"key": "location.latitude", "value": 51.112933, "unit": "deg", "flag": "retrieved",
     "source": "retrieved from open data", "source_ref": null, "review": "",
     "provisional": false, "placeholder": false},
    …64 values…
  ],
  "counts": {"total": 64, "by_flag": {"retrieved": …, "user": …, "default": …, "standard": …},
             "provisional": 47, "placeholder": 1},
  "limits": [
    {"id": "annual_method", "title": "Annual method only", "kind": "scope",
     "detail": "Heat loss uses heating degree-days at 18 C from the CWEC typical meteorological year. There are no monthly results and no space cooling."},
    …11 limits…
  ],
  "disclaimer": "This is an early-stage estimate, not an energy certification, an audit or a design document. …"
}
```

### `GET {BASE}/v1/runs/{run_id}/recommendations`
Ranked upgrades, each already modelled.
```json
200 {
  "run_id": "a99ffffde2624049b4516f06ea2327ba",
  "baseline": {"net_all_kwh": 3644.0, "net_elec_kwh": 32741.1,
               "consumption_kwh": 40215.3, "status_label": "Net zero"},
  "recommendations": [
    {"rank": 1, "id": "ground_source_heat_pump", "title": "Fit a ground-source heat pump",
     "load": "heating", "reason": "Ground temperature barely moves over the year, …",
     "trade_off": "The ground loop dominates the cost …", "target_source": "…",
     "changes": [{"key": "systems.heating_system", "unit": "-", "before": "gas_furnace", "after": "gshp"}],
     "delta_all_kwh": 36811.8, "delta_elec_kwh": …, "delta_consumption_kwh": …,
     "net_all_kwh": …, "net_elec_kwh": …, "consumption_kwh": …,
     "status_label": "Net zero", "conflicts": […]},
    {"rank": 2, "id": "heat_pump", …, "delta_all_kwh": 15931.0, …}
  ],
  "rules_evaluated": 8, "rules_triggered": 2,
  "provisional": true, "provisional_reason": "Q6 - upgrade targets not yet confirmed by GBTAC"
}
```

### `POST {BASE}/v1/recommendations/{run_id}/apply`
Accept one and run again. Body: `{"rule_id": "ground_source_heat_pump"}` (a
recommendation's `id`).

201: a **new run** (same shape as POST runs) with `parent_run_id` set to `{run_id}`. The
option's saved inputs are **not** changed: the run is there to look at and compare. If
the user keeps the upgrade, PATCH the inputs with it (the recommendation's `changes`).
404 if the run or `rule_id` is unknown.

### `GET {BASE}/v1/runs/{run_id}/compare?baseline_run_id={other_run_id}`
What changed between two runs and whether it's better. Without `baseline_run_id`, compares
with the run's parent.
```json
200 {
  "run_id": "67f089d903cf49888646c140d3928326",
  "baseline_run_id": "a99ffffde2624049b4516f06ea2327ba",
  "baseline_is_parent": true,
  "net_zero": {
    "baseline": {"generation_kwh": 43859.3, "consumption_kwh": 40215.3, "covered": 1.09,
                 "headline": "9 % past net zero", "status_label": "Net zero"},
    "current":  {"generation_kwh": 61586.6, "consumption_kwh": 21130.8, "covered": 2.91,
                 "headline": "191 % past net zero", "status_label": "Net zero"},
    "delta_points": 182.4, "direction": "better"
  },
  "changed_inputs": [{"key": "systems.heating_system", "unit": "-", "before": "gas_furnace",
                      "after": "gshp", "before_flag": "default", "after_flag": "user"}],
  "metrics": [
    {"id": "net_balance_all", "label": "Net balance, all energy", "unit": "kWh/yr", "digits": 0,
     "baseline": 3644.0, "current": 40455.8, "delta": 36811.8,
     "higher_is_better": true, "direction": "better"},
    …11 metrics…
  ]
}
```
Use `digits` to round for display.

### `POST {BASE}/v1/runs/{run_id}/report`
The run's summary as a printable **HTML page** (`text/html`), titled "Net-zero assessment
summary". Open it in a new tab, or save it. Errors are still JSON.

---

## Validation case

### `POST {BASE}/v1/validation-cases`
Runs the published EnerGuide test house and compares with its sheet. Body optional
(`{"case": "test_house"}` is the default).

201: a run (same shape as POST runs, in its own project) with `validation` filled in:
```json
"validation": {
  "case": "test_house", "title": "EnerGuide test house", "tolerance": 0.2,
  "checks": [
    {"name": "electricity_kwh (excl. cooling)", "engine": 14755.2, "sheet": 14603.5,
     "difference": 0.0104, "checked": true, "passed": true, "verdict": "pass", "provisional": true},
    {"name": "space_heating_kwh", "engine": 6238.8, "sheet": 6389.0,
     "difference": -0.0235, "checked": true, "passed": true, "verdict": "pass", "provisional": true},
    …
  ],
  "summary": {…}
}
```

---

## Documents

**Not for Dec 4.** Document upload (OCR) was cut, so nothing creates documents yet and
these return 404. Don't build an upload screen.

- `GET {BASE}/v1/documents/{document_id}`: the fields read off a document
  (`document_id`, `confidence_threshold`, `fields[]`, `unmatched`, `flagged`, `ready`).
- `POST {BASE}/v1/documents/{document_id}/confirm`: body
  `{"option_id": "...", "decisions": [{"input_key": "...", "confirmed": true, "value": ..., "discard": false}]}`.

---

## Errors

Every error has the same body. Switch on `code`; show `message` to people.

```json
{"code": "not_found", "message": "no run doesnotexist", "detail": "no run doesnotexist"}
```

| HTTP | `code` | When | `detail` |
|---|---|---|---|
| 404 | `not_found` | Unknown project, option, run or document; nothing near a map click | the message |
| 409 | `conflict` | Option name already used in the project | the message |
| 409 | `no_property` | Filling inputs before a property is saved | the message |
| 422 | `request_invalid` | Malformed body or parameters | `[{"type", "loc", "msg", "input"}]` per field |
| 422 | `incomplete_inputs` | Run attempted before the inputs are ready | `{missing[], unconfirmed[], invalid[]}` |
| 422 | `unprocessable` | Other rejected input, e.g. an unknown input key | the message |
| 422 | `property_not_supported` | Saving a property with a blocking flag | the blocking flags |
| 503 | `open_data_unavailable` | Search/lookup with no open data loaded | the message |
| 500 | `internal_error` | A server bug | `null` |

Example 422:
```json
{"code": "request_invalid", "message": "The request's body or parameters are invalid.",
 "detail": [{"type": "missing", "loc": ["body", "name"], "msg": "Field required", "input": {}}]}
```

**Slow first call:** after a quiet spell the app may take ~20 s to wake up. On demo days
it's kept running.
