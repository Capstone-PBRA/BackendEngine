# PBRA API contract (T02): for the frontend

**Status: draft for sign-off by Sebastian and Sophia.** Once you've both approved it, the
contract is **frozen**. After that, any change to a request or response goes through a
pull request that one of you approves, and changes after Dec 2 need the whole team.

The exact contract is **[`contract/openapi.json`](../../contract/openapi.json)**
(OpenAPI 3.1). It's generated from the code, and CI fails if they ever disagree, so it
is always what the API really does. Feed it to a client generator, or read it as
interactive docs at `/docs` on any running API.

## Where to call it

| | Base URL | Notes |
|---|---|---|
| **Mock** (use this now) | `http://localhost:4010` | Every endpoint, made-up data of the right shape. See [the mock](#the-mock) below. |
| **Local API** | `http://localhost:8000` | `uvicorn api.main:app`; real calculations |
| **Azure** | `https://pbra-api.redground-56ab2195.canadacentral.azurecontainerapps.io` | Live. Every endpoint with real responses: [endpoints.md](endpoints.md) |

- **No login.** A project is opened by its id; keep the id (e.g. in the URL) to come back to it.
- **CORS** allows `http://localhost:3000` and `http://localhost:5173`. Tell David your
  deployed frontend URL to add it.
- **JSON everywhere**, except the report endpoint, which returns an HTML page.

## The flow, in calls

```
0. GET   /v1/input-fields                     every input: type, unit, options, default (build the form)

1. POST  /v1/projects                         {"name": "12 Example St NW"}
         -> project_id, and options[0]: the default option (its id = the project id)

1b. Find the house (see "Property lookup" below):
   GET   /v1/properties/search?q=103 huntford  addresses as the user types
   GET   /v1/properties/lookup?address_id=...  (or ?latitude=&longitude= for a map click)
         -> outline to draw, measurements, flags, and input rows ready for step 2
   PUT   /v1/projects/{project_id}/property   {"address_id": ...}  saves it to the project
   POST  /v1/options/{option_id}/inputs/from-property   fills the option's inputs from it
         -> location, orientation, aspect ratio, and estimated storeys and floor area;
            the user then only needs the building type (and anything they know better)

2. PATCH /v1/options/{option_id}/inputs       {"inputs": {...rows...}}   (see "Inputs" below)
         -> the stored rows + readiness {ready, missing[], unconfirmed[]}
         GET the same path any time to reload the form

3. POST  /v1/options/{option_id}/runs         (no body)
         -> 201 the run: run_id, status_label, outputs {"2.1", "2.3", "3.6", "4.4", "5.1", "5.3"}
         -> 422 code "incomplete_inputs" if readiness wasn't ready (same lists)

4. GET   /v1/runs/{run_id}/assumptions        every value used, with its source (Outputs 7.1-7.3)
   GET   /v1/runs/{run_id}/recommendations    ranked upgrades with their modelled effect
   POST  /v1/recommendations/{run_id}/apply   {"rule_id": "..."} -> a new run with that change
   GET   /v1/runs/{run_id}/compare?baseline_run_id=...   what changed and whether it's better
   POST  /v1/runs/{run_id}/report             the summary as an HTML page (print or save)

5. Compare designs side by side:
   POST  /v1/projects/{project_id}/options    {"name": "Retrofit A", "copy_from": "<option id>"}
   PATCH its inputs, POST its runs, then compare a run against the other option's run.
   GET   /v1/options/{option_id}/runs          an option's run history, oldest first
```

## Inputs

An option's inputs are a set of **rows keyed by dotted name** (`"section.field"`):

```json
{
  "inputs": {
    "location.latitude":     {"value": 51.0447, "source": "user"},
    "location.longitude":    {"value": -114.0719, "source": "user"},
    "building.building_type":{"value": "single_detached", "source": "user"},
    "building.floor_area_m2":{"value": 200, "unit": "m2", "source": "user"},
    "building.floors":       {"value": 2, "source": "user"},
    "building.orientation_deg": {"value": 180, "source": "user"},
    "envelope.ach50":        {"value": 2.5, "unit": "1/h"}
  }
}
```

- **Six fields are required:** `location.latitude`, `location.longitude`,
  `building.building_type`, `building.floor_area_m2`, `building.floors`,
  `building.orientation_deg`. Everything else is optional: leave it out and the documented
  default is used (and shown on the assumptions page).
- **Every field** comes from **`GET /v1/input-fields`**: 59 fields, each with its `key`,
  `kind` (`number`, `integer`, `boolean`, `choice`, `insulation`, `object`), `unit`,
  `options`, `minimum`/`maximum`, whether it's `required`, and its `default` with
  `default_source`. Build the form from it, and show `default` as the hint in an empty
  box (fields marked `provisional: true` have a draft or placeholder default). An unknown
  key is refused with a 422 listing it.
- **Insulation** fields (`envelope.rsi_*`) take `{"rsi": 3.5}` or `{"r": 20}` as the value.
- **`source`**: `user` (typed), `retrieved` (open data), or `document` (read off a sheet).
  Defaults to `user`.
- **PATCH replaces the whole set.** Send every row you want kept; a row you leave out is
  cleared. To clear one value, either leave it out or send `"value": null`.
- The response's **`readiness`** says what still stops a run, so you can show it before
  the user presses Run.

## Property lookup

Built on City of Calgary open data (addresses, roof outlines, 2023 3D heights), loaded
into the database by David. Only the area loaded so far can be found (for now a 3 km box
over Thorncliffe / Huntington Hills).

- **Search** (`q` at least 3 characters) puts addresses starting with what was typed
  first, then close spellings, so a typo still finds the street. Each result has an
  `address_id` and its point.
- **Lookup** takes `address_id` *or* `latitude` + `longitude` (a map click). It finds the
  house: for an address, the nearest house outline within 30 m (address points sit beside
  the house, not on it); for a click, the house clicked on, else the nearest one. Pass
  `building_id` to use another outline instead (the user picked the garage, say).
- **`building.footprint`** is GeoJSON (WGS 84) to draw on the map.
- **`measurements`**: footprint area and perimeter, the fitted rectangle (length, width,
  `aspect_ratio`), `orientation_deg` (the long side nearer the street; 180 = south) and
  `height_m` (roof above lowest ground, null if the 3D survey doesn't cover it).
- **`inputs`** are rows with `source: "retrieved"` (latitude, longitude, orientation,
  aspect ratio) in the same shape as step 2, to merge into the option's inputs. Don't
  overwrite values the user typed.
- **`flags`**, each `{code, severity, message}`. Show warnings next to the value:

| `code` | Severity | Meaning |
|---|---|---|
| `outside_weather_range` | blocking | More than 50 km from the weather station; PUT refuses it |
| `no_building` | warning | No house outline within 30 m: ask for size and orientation |
| `not_a_house` | warning | The chosen outline is a garage, school, ... |
| `no_height` | warning | Built after the 2023 survey: ask for the number of storeys |
| `orientation_ambiguous` | warning | Nearly square: the long side (orientation) is uncertain |
| `irregular_shape` | warning | L-shape or wings: length and width are approximate |
| `no_address` | info | No address point within 30 m of the clicked building |
| `includes_eaves` | info | The outline is the roof edge, a little bigger than the walls |
| `street_faces_short_side` | info | Front is still the long side; results are unaffected |
| `front_unknown` | info | No address to show the street; results are unaffected |

- **PUT** repeats the lookup on the server and saves it (replacing an earlier one);
  **GET `/v1/projects/{project_id}/property`** reads it back.

**Filling an option** (`POST /v1/options/{option_id}/inputs/from-property`, no body)
writes these rows, all with `source: "retrieved"`:

| Key | From |
|---|---|
| `location.latitude`, `location.longitude` | the house outline's centre |
| `building.orientation_deg`, `building.aspect_ratio` | the fitted rectangle |
| `building.floors` | the height, less the basement above ground and the roof, / storey height |
| `building.floor_area_m2` | outline less 0.5 m of eaves per side, x (storeys + basement) |

- A value the user typed or a document gave is **never replaced**; it's listed in
  `kept`. Older retrieved values are replaced, so call it again after re-picking.
- The response has the full inputs (as `GET .../inputs`), `applied`, `kept`, and
  `flags`: the property's flags plus `storeys_estimated`, `floor_area_estimated` (info)
  and `storeys_unclear` (warning: a split-level or walk-out; ask the user).
- 409 `no_property` if the project has no saved property.
- **`warnings`** on every inputs response: `floor_area_mismatch` when a floor area the
  user typed is outside 0.8-1.25 x what the outline suggests. It doesn't stop a run.

## Run results

A run's `outputs` are keyed by **Output Spec id**:

| Key | What | Main fields |
|---|---|---|
| `2.1` | Heat loss by component | `total_kwh`, `by_component_kwh`, `h_total_w_per_k`, `solar_gain_offset_kwh` |
| `2.3` | Space-heating demand | `demand_kwh`, `demand_intensity_kwh_per_m2`, `loss_kwh`, `solar_gain_kwh`, `solar_utilization` |
| `3.6` | Consumption by fuel | `electricity_kwh`, `gas_kwh`, `combined_kwh`, `combined_gj`, `gas_gj` |
| `4.4` | Generation | `total_kwh`, `pv_kwh`, `pv_kwp`, `pv_area_m2`, `solar_thermal_kwh`, ... |
| `5.1` | Net-zero balance | `all_energy`, `electricity_only`, `uncertainty_band` |
| `5.3` | Heating systems compared | list of `system`, `fuel`, `efficiency`, `energy_kwh`, `energy_gj`, `selected` |

Also on every run: `status_label` ("Net zero", "Within model uncertainty", "Not net zero"),
and `basis` (weather station, its distance, HDD18).

## Errors

Every error has the same body:

```json
{"code": "not_found", "message": "no run 1a2b3c", "detail": "no run 1a2b3c"}
```

- Switch on **`code`**; show **`message`** to people; **`detail`** has the specifics.

| HTTP | `code` | When | `detail` |
|---|---|---|---|
| 404 | `not_found` | Unknown project, option or run id | the message |
| 409 | `conflict` | Option name already used in this project | the message |
| 422 | `request_invalid` | Malformed body or parameters | list of `{loc, msg, type}` per field |
| 422 | `incomplete_inputs` | A run can't be attempted yet | `{missing[], unconfirmed[], invalid[{key, message}]}` |
| 422 | `unprocessable` | Other rejected input, e.g. unknown input keys | the message |
| 422 | `property_not_supported` | PUT property with a blocking flag | the blocking flags |
| 409 | `no_property` | Fill inputs from a property before saving one | the message |
| 503 | `open_data_unavailable` | Address/map lookup when no open data is loaded | the message |
| 500 | `internal_error` | A bug on the server | `null` (no internals are ever sent) |

## The mock

The mock serves `contract/openapi.json` on **port 4010** with made-up values of the
right types (`"created_at"` will be random text, not a real date). Use it to build
screens; switch the base URL to the real API for real numbers.

**With Docker:**

```bash
docker compose up -d mock
```

**Without Docker** (needs Node.js):

```bash
npx @stoplight/prism-cli mock --dynamic --multiprocess false contract/openapi.json
```

Try it: `curl -X POST http://localhost:4010/v1/projects -H "Content-Type: application/json" -d "{\"name\":\"x\"}"`.

## Not in this version

- **Document upload / OCR** (D6) is postponed. The document review endpoints exist, but
  nothing creates documents yet, so don't build an upload screen for Dec 4.

## To agree before freezing

1. **Output ids 4.4 and 5.1** were inferred from the Streamlit page order; please check
   them against the Output Spec.
2. On a run, **`project_id` currently holds the option id** (the default option shares the
   project's id, so it's the same for single-option projects). Proposal: add `option_id`
   and keep `project_id` for the real project.
3. **The report endpoint** returns HTML; its error responses are still JSON in the format
   above, even though `/docs` shows them as HTML.
