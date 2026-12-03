# Database schema (D1)

PostgreSQL 16 with PostGIS 3.4. The migrations in `migrations/versions/` create it;
`api/db/models.py` describes the same tables for the code (a test keeps them in step).

```mermaid
erDiagram
    projects ||--|{ options : "has design options"
    projects ||--o| properties : "located by (open data)"
    options ||--o| input_sets : "current inputs"
    options ||--o{ assessment_runs : "runs"
    options ||--o{ documents : "uploads"
    assessment_runs ||--o| validation_results : "E9 checks"
    assessment_runs ||--o{ recommendations : "E6"
    assessment_runs |o--o{ assessment_runs : "parent (re-run)"
    documents ||--o{ extracted_fields : "OCR fields"
    opendata_datasets ||--o{ opendata_parcel_addresses : "loaded rows"
    opendata_datasets ||--o{ opendata_building_footprints : "loaded rows"

    projects {
        text id PK
        text name
        timestamptz created_at
    }
    options {
        text id PK "default option id = project id"
        text project_id FK
        text name "unique per project"
        bool is_default
        timestamptz created_at
    }
    input_sets {
        text option_id PK,FK
        jsonb inputs "key -> value, unit, source, source_ref"
        int revision
        timestamptz updated_at
    }
    properties {
        text id PK
        text project_id FK "one per project"
        text parcel_id
        text address
        geometry location "POINT 4326"
        geometry footprint "MULTIPOLYGON 4326"
        jsonb lookup "values tagged retrieved"
        timestamptz saved_at
    }
    assessment_runs {
        text id PK "write-once (trigger)"
        text option_id FK
        text parent_run_id
        jsonb input_snapshot
        json resolved
        json results
        text engine_version
        text defaults_hash
        timestamptz created_at
    }
    validation_results {
        text run_id PK,FK
        jsonb report
        timestamptz created_at
    }
    recommendations {
        bigint id PK
        text run_id FK
        text rule_id
        int rank
        jsonb payload
        text applied_run_id
        timestamptz created_at
    }
    documents {
        text id PK
        text option_id FK
        text filename
        text content_type
        bigint size_bytes
        text sha256
        text blob_path "file lives in Blob Storage"
        text status "uploaded, processing, extracted, failed"
        jsonb ocr_raw
        text error
        timestamptz uploaded_at
    }
    extracted_fields {
        bigint id PK
        text document_id
        int ordinal
        jsonb field "label, value, confidence, page"
    }
    opendata_datasets {
        int id PK
        text name
        text source_id
        text source_url
        text version
        timestamptz downloaded_at
        geometry bbox "null = whole city"
        int row_count
        bool is_current
    }
    opendata_parcel_addresses {
        bigint id PK
        int dataset_id FK
        text address
        text address_norm "trigram index"
        text parcel_id
        geometry geom "POINT 4326"
    }
    opendata_building_footprints {
        bigint id PK
        int dataset_id FK
        geometry geom "MULTIPOLYGON 4326"
        geometry geom_3tm "MULTIPOLYGON 3776 metres"
        float area_m2
        float height_m
    }
```

## Design choices

- **Text ids (uuid4 hex).** The same ids the in-memory stub makes, so the database is a
  drop-in replacement. A malformed id in a URL just finds nothing.
- **Options.** A project is one property with several design options ("As built",
  "Retrofit A"). Inputs, runs and documents belong to an option. The option created with
  the project has the **same id** as the project.
- **Runs are write-once.** A trigger rejects any `UPDATE` on `assessment_runs`: a run is a
  record of what the engine produced from given inputs, and editing it would break
  re-run comparisons and validation.
- **`json` for run results, `jsonb` elsewhere.** Run payloads are written once and never
  queried, and `json` keeps key order, which the report and the assumptions table rely
  on. Inputs and OCR output use `jsonb`, so they can be indexed and queried.
- **Two copies of each footprint.** `geom` in latitude/longitude (what maps and the City
  data use), and `geom_3tm` in Alberta 3TM metres (EPSG:3776), so area, perimeter and
  distance are plain arithmetic.
- **Open-data versions.** Every load records the dataset's name, portal id, version and
  download date. A reload goes in as a new dataset row and is switched to `is_current`
  only once complete.
- **`extraction_sets`** (not drawn) records that a document's fields were saved, even as
  an empty list, so "never extracted" and "extracted nothing" stay different.

## Running it locally

```powershell
docker compose up -d db                       # PostGIS on localhost:5433
$env:PBRA_DATABASE_URL = "postgresql://pbra:pbra@localhost:5433/pbra"
alembic upgrade head                          # create / update the tables
alembic downgrade base                        # remove them again

# tests that need the database
$env:PBRA_TEST_DATABASE_URL = "postgresql://pbra:pbra@localhost:5433/pbra_test"
python -m pytest tests/test_migrations.py
```

## City of Calgary open data (D3)

`scripts/load_opendata.py` fills the three `opendata_*` tables from the City's portal
(data.calgary.ca). The datasets and areas are listed in `config/opendata.yaml`:

| Dataset | Portal id | What it gives |
|---|---|---|
| Parcel Address | `9zvu-p8uz` | Address points (what search and map clicks find). No parcel id. |
| Buildings | `uc4c-6kbd` | Current roof outlines and building type (house, garage, commercial, ...). |
| 3D Buildings – Citywide | `cchr-krqg` | Heights only (Jan 2023 LiDAR); not stored as rows. |

```powershell
$env:PBRA_DATABASE_URL = "postgresql://pbra:pbra@localhost:5433/pbra"
alembic upgrade head                            # the tables must exist
python scripts/load_opendata.py                 # Thorncliffe / Huntington Hills box, ~35 s
python scripts/load_opendata.py --area city     # the whole city, roughly 5-10 minutes
```

For Azure, follow guide 02 Part E (`docs/azure/02-resources.md`): set `PBRA_DATABASE_URL` to the Azure server (A4 allows your laptop
through the firewall) and run the same command from your laptop.

- **All or nothing.** A load runs in one transaction: it inserts new dataset rows,
  streams the data in, then marks them current and deletes the previous load. If it
  fails partway, the data from the last good load is still there, unchanged.
- **Versions.** Each `opendata_datasets` row records the portal's "rows last updated"
  time as `version`, when it was downloaded, the box (empty = whole city) and the licence.
- **Heights.** An outline gets `height_m` from the 3D building covering most of it, if
  that covers at least half its area. Height = highest main roof minus lowest ground
  (the ridge of a pitched roof, from the bottom of a walk-out). The raw elevations, the
  3D id and the overlap are kept in `attrs.height`. Outlines built after 2023 have none.
- **Every building type is kept** (`attrs.bldg_code_desc`), so the lookup can skip garages.
- **Address points sit beside the house, not inside it.** In the Thorncliffe load only
  77 of 4,661 points fall inside a house outline; the median distance to the nearest one
  is 4 m. Property lookup (D4) must take the nearest house outline, not the one containing
  the point.
- **Property lookup (D4)** reads only the current load. Its thresholds (30 m reach, the
  house type, search typo tolerance) are under `lookup:` in `config/opendata.yaml`. A saved
  property keeps the whole lookup in `properties.lookup`, and its point and outline in
  `properties.location` / `properties.footprint`.
- **Filling inputs (D5)** uses `estimates:` in `config/opendata.yaml`: the eave
  allowance (0.5 m per side, provisional), when a storey estimate counts as unclear, and
  the 0.8-1.25 floor-area check. The storey height, basement height and roof pitch are
  the option's own if set, else the defaults, so the estimate matches the run.
- **Size.** The Thorncliffe box is about 15 MB; the whole city would be roughly 1 GB.
