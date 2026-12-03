# How PBRA works, end to end (for Ebube)

A walk through the whole thing: how code gets to Azure, then one house from address to
report on the live API. Every call below was run against Azure on Dec 3 and the
responses shown are real.

**Live API:** `https://pbra-api.redground-56ab2195.canadacentral.azurecontainerapps.io`
(interactive docs at `/docs` on the same address). The full endpoint list is in
[api/endpoints.md](api/endpoints.md).

---

## Part 1. From a commit to Azure

```
your branch ──PR──> main ──> CI (tests) ──passes──> Deploy ──> Azure Container Apps
```

1. **Work on a branch**, one per task ID (e.g. `E10-something`). Push and open a PR to `main`.
2. **CI** (`.github/workflows/ci.yml`) runs the whole test suite on every push, with a
   throwaway PostGIS database, and checks `contract/openapi.json` still matches the code.
   If you changed an endpoint, regenerate it: `python scripts/export_openapi.py`.
3. **Merge.** CI runs again on `main`; when it passes, **Deploy**
   (`.github/workflows/deploy.yml`) starts by itself:
   - builds the Docker image and pushes it to `ghcr.io/capstone-pbra/backendengine`,
     tagged with the commit SHA;
   - signs in to Azure (no passwords: GitHub's identity is trusted by an Azure managed
     identity);
   - points the Container App at the new image;
   - waits for `/health/ready` and prints `Live: https://...`.
4. **On start**, the container runs the database migrations (`alembic upgrade head`), then
   the API. So a new migration in your PR is applied on deploy.

To redeploy without a code change: GitHub → **Actions** → **Deploy** → **Run workflow**.

**What runs where:**

| Piece | Where |
|---|---|
| API (FastAPI + the engine) | Azure Container Apps `pbra-api`, resource group `rg-pbra` |
| Database (projects, inputs, runs, open data) | Azure PostgreSQL Flexible Server with PostGIS |
| Calgary open data (addresses, roof outlines, heights) | loaded into that database by `scripts/load_opendata.py` |
| Weather, defaults, recommendation rules | inside the image (`data/`, `config/`) |

---

## Part 2. One house, start to finish

The PowerShell below walks the same path the frontend will. Paste it block by block.

```powershell
$API = "https://pbra-api.redground-56ab2195.canadacentral.azurecontainerapps.io"
Invoke-RestMethod "$API/health/ready"
```
→ `status: ready` (the API is up and can reach the database).

### Step 1. Create a project

```powershell
$p = Invoke-RestMethod -Method Post "$API/v1/projects" -ContentType "application/json" -Body '{"name":"103 Huntford"}'
$P_ID = $p.project_id
$O_ID = $p.options[0].option_id
```

A project comes with one **option** (a design variant), `Default`. Its id is the same as
the project id. Inputs and runs belong to an option, so you can compare designs later.

### Step 2. Find the house (Calgary open data, D3/D4)

```powershell
$found = Invoke-RestMethod "$API/v1/properties/search?q=103%20huntford"
$ADDR = $found.results[0].address_id          # 425427 = 103 HUNTFORD CL NE
$look = Invoke-RestMethod "$API/v1/properties/lookup?address_id=$ADDR"
$look.measurements
$look.flags | Format-Table code, severity
```

The lookup finds the nearest house outline (5.4 m from the address point here) and fits a
rectangle to it:

```
footprint_area_m2 : 218.0      length_m / width_m : 14.84 / 14.7
aspect_ratio      : 1.01       orientation_deg    : 142.1  (S)
height_m          : 4.74       (roof above lowest ground, 2023 survey)
```

Flags for this house: `orientation_ambiguous` (warning: nearly square),
`includes_eaves`, `street_faces_short_side` (info). The search tolerates typos:
`103 hunford` finds the same house. A map click works too:
`lookup?latitude=...&longitude=...`.

**Only the loaded area can be found** (for now Thorncliffe / Huntington Hills). Elsewhere
it's 404 `no address or building near this point`.

### Step 3. Save it and fill the inputs (D5)

```powershell
Invoke-RestMethod -Method Put "$API/v1/projects/$P_ID/property" -ContentType "application/json" -Body "{`"address_id`": $ADDR}"
$fill = Invoke-RestMethod -Method Post "$API/v1/options/$O_ID/inputs/from-property"
$fill.applied
$fill.inputs.readiness
```

The fill writes six rows with `source: "retrieved"`: latitude, longitude, orientation,
aspect ratio, **storeys** (from the height) and **floor area** (outline less 0.5 m of
eaves per side, times storeys plus basement). A value the user typed is never replaced.

For 103 Huntford it estimated **1 storey and 379 m²**, with a `storeys_unclear` warning:
after the basement (0.6 m above ground) and the roof are taken off the 4.74 m height,
only 0.17 of a storey is left, so 1 is a floor, not a fit (a bungalow with a low roof,
or a split-level?). **Please review this rule and the 0.5 m eave
allowance** (`config/opendata.yaml`, `estimates:`; code in `api/property_inputs.py`).

Readiness still says `missing: building.building_type`: the one thing open data can't tell.

### Step 4. Run before it's ready (to see the gate, E2)

```powershell
try { Invoke-RestMethod -Method Post "$API/v1/options/$O_ID/runs" } catch { $_.ErrorDetails.Message }
```
→ 422 `incomplete_inputs`, `detail.missing: ["building.building_type"]`.

### Step 5. Add what's missing, then run (E1)

PATCH replaces the whole set, so send back the filled rows plus the new one:

```powershell
$rows = @{}
$fill.inputs.inputs.PSObject.Properties | ForEach-Object { $rows[$_.Name] = @{ value = $_.Value.value; unit = $_.Value.unit; source = $_.Value.source } }
$rows["building.building_type"] = @{ value = "single_detached"; source = "user" }
Invoke-RestMethod -Method Patch "$API/v1/options/$O_ID/inputs" -ContentType "application/json" -Body (@{ inputs = $rows } | ConvertTo-Json -Depth 5)

$run = Invoke-RestMethod -Method Post "$API/v1/options/$O_ID/runs"
$R_ID = $run.run_id
$run.status_label
$run.outputs.'5.1'.all_energy
```

Result (about 0.2 s): **Net zero**: generation 43,859 kWh vs consumption 40,215 kWh,
net +3,644 kWh. Space heating demand 25,785 kWh (68 kWh/m²), gas furnace. Weather from
CALGARY INTL A, 2.9 km away.

### Step 6. Explain it (E3)

```powershell
$a = Invoke-RestMethod "$API/v1/runs/$R_ID/assumptions"
$a.counts
$a.values | Select-Object -First 8 key, value, flag
```

64 values, each with where it came from (`user`, `retrieved`, `default`, `standard`),
47 marked provisional, plus 11 stated limits and the disclaimer.

### Step 7. Recommendations, apply one, compare (E6, E5)

```powershell
$recs = Invoke-RestMethod "$API/v1/runs/$R_ID/recommendations"
$recs.recommendations | Format-Table rank, id, delta_all_kwh
$new = Invoke-RestMethod -Method Post "$API/v1/recommendations/$R_ID/apply" -ContentType "application/json" -Body "{`"rule_id`": `"$($recs.recommendations[0].id)`"}"
$cmp = Invoke-RestMethod "$API/v1/runs/$($new.run_id)/compare?baseline_run_id=$R_ID"
$cmp.net_zero.baseline.headline; $cmp.net_zero.current.headline; $cmp.changed_inputs
```

Two of eight rules fired: `ground_source_heat_pump` (+36,812 kWh) and `heat_pump`
(+15,931 kWh). Applying the first makes a **new run** whose `parent_run_id` is the old
one (runs are never changed; the option's inputs aren't touched either, so keeping the
upgrade is a normal PATCH), and compare shows "9 % past net zero" → "191 % past net
zero", with the one changed input: `systems.heating_system` gas_furnace → gshp.

### Step 8. Report (E8) and run history

```powershell
Invoke-WebRequest -UseBasicParsing -Method Post "$API/v1/runs/$R_ID/report" -OutFile report.html; start report.html
Invoke-RestMethod "$API/v1/options/$O_ID/runs"
```

The report is a printable HTML page. The run list shows both runs, oldest first.

### Step 9. A second design (options)

```powershell
$opt = Invoke-RestMethod -Method Post "$API/v1/projects/$P_ID/options" -ContentType "application/json" -Body "{`"name`":`"Retrofit A`",`"copy_from`":`"$O_ID`"}"
```

The copy starts with the same inputs; change them, run it, and compare its run against
the default option's run.

### Step 10. The validation case (E9)

```powershell
$v = Invoke-RestMethod -Method Post "$API/v1/validation-cases"
$v.validation.checks | Format-Table name, engine, sheet, verdict
```

On Azure: electricity **14,755 kWh** vs the sheet's 14,604 (+1.0 %), space heating
**6,239 kWh** vs 6,389 (−2.4 %): both pass, same as `scripts/validate.py` locally.

---

## Part 3. When something goes wrong

| You see | Likely cause | Do |
|---|---|---|
| `/health/ready` 503, or every call slow then 500 | The database is stopped (David stops it to save credit) | Ask David, or `az postgres flexible-server start -g rg-pbra -n <server>` |
| 503 `open_data_unavailable` | Open data not loaded, or no database | Ask David |
| First call after a quiet spell takes ~20 s | The app scaled to zero and is starting | Normal; on demo days it's kept warm |
| Deploy fails at `azure/login` | The federated credential's subject doesn't match | `docs/azure/03-deploy-pipeline.md`, A2 |
| Deploy fails pushing the image | The repo lost Write access to the GHCR package | Package settings → Manage Actions access |
| A 500 with `internal_error` | A bug; nothing internal is sent back | Container App → **Log stream** in the portal, or `az containerapp logs show -g rg-pbra -n pbra-api` |

Errors always look like `{"code": "...", "message": "...", "detail": ...}`: see
[api/endpoints.md](api/endpoints.md#errors).
