# Azure guide 02: database, storage, OCR, and the container app (task D7)

This guide creates the five things the API runs on:

| Resource | What it does for PBRA | Roughly costs |
|---|---|---|
| **PostgreSQL Flexible Server** (B1ms) + PostGIS | Saved projects, inputs, runs; City of Calgary parcels and footprints | ~$12–15/month if never stopped (guide 04) |
| **Storage account** + `documents` container | The uploaded EnerGuide PDFs | cents |
| **Document Intelligence** (S0) | Reads the uploaded PDFs (OCR) | ~$0.01 per page |
| **Container Apps environment** (+ its Log Analytics workspace) | Where the API container runs, and its logs | free tier covers a demo |
| **Container App** `pbra-api` | The API itself, at a public `https://` URL | free tier covers a demo |

Prerequisite: guide 01 done. Start every PowerShell window with:

```powershell
. "$HOME\pbra-azure.ps1"
```

Order: **do Part A (database) today.** It takes the longest, and it's the most likely to
hit a student-subscription limit. Parts B–D can follow.

> Secrets you'll create here: the **database password**, the **storage connection
> string**, the **Document Intelligence key**. Each step says to put it in your password
> manager. None of them ever go in the repo.

---

## Part A. PostgreSQL with PostGIS

### A1. Create the server

**What and why:** PostgreSQL Flexible Server is a managed Postgres: Azure runs it,
patches it, and backs it up. **Burstable B1ms** (1 vCPU, 2 GiB) is the smallest size;
fine for a demo. **Version 16** matches the local Docker image the code is tested
against (`postgis/postgis:16-3.4`). `--public-access None` turns on public network
access with no firewall rules yet; you'll add exactly the two that are needed in A4.

First, generate a strong password: 24 letters and digits, so it never needs escaping in
a connection string.

```powershell
$PG_PASSWORD = -join ((48..57) + (65..90) + (97..122) | Get-Random -Count 24 | ForEach-Object { [char]$_ })
"Save this in your password manager now:  $PG_PASSWORD"
```

Then create the server (takes **5–10 minutes**):

```powershell
az postgres flexible-server create `
  --resource-group $RG --name $PG --location $LOC `
  --tier Burstable --sku-name Standard_B1ms `
  --version 16 --storage-size 32 `
  --admin-user $PG_USER --admin-password $PG_PASSWORD `
  --public-access None --yes
```

**You should see:** JSON ending with your server's `"host": "pbra-pg-xxxx.postgres.database.azure.com"`.

**Check:**

```powershell
az postgres flexible-server show --resource-group $RG --name $PG `
  --query "{state:state, version:version, sku:sku.name, host:fullyQualifiedDomainName}" --output table
```

**You should see:** `Ready   16   Standard_B1ms   pbra-pg-xxxx.postgres.database.azure.com`.

**Common errors:**
- `LocationIsOfferRestricted` or `not available in location`: your subscription can't
  create Postgres in this region. Try `westus3` or `eastus` (run `$LOC = "westus3"`). If it
  works, update `$LOC` in `$HOME\pbra-azure.ps1` and **create the other resources in that
  region too**. Post the region change in Teams so the team knows.
- `QuotaExceeded`: the subscription has no Postgres quota. Post in Teams; the fallback is
  running Postgres as a container (noted in the plan's risks).

### A2. Create the `pbra` database

**What and why:** The server can hold several databases. The app uses one called `pbra`.

```powershell
az postgres flexible-server db create --resource-group $RG --server-name $PG --database-name $PG_DB
```

**Check:** `az postgres flexible-server db list --resource-group $RG --server-name $PG --output table` lists `pbra`.

### A3. Allow the PostGIS and pg_trgm extensions

**What and why:** Azure only lets you `CREATE EXTENSION` for extensions that are on the
server's allow-list (the `azure.extensions` setting).
- **PostGIS** adds geometry types and spatial queries: "which building footprint
  contains this map click".
- **pg_trgm** makes the address search fast and forgiving of typos.

The app's database migrations run `CREATE EXTENSION`, and that fails until this is set.

```powershell
az postgres flexible-server parameter set --resource-group $RG --server-name $PG `
  --name azure.extensions --value POSTGIS,PG_TRGM
```

**Check:**

```powershell
az postgres flexible-server parameter show --resource-group $RG --server-name $PG `
  --name azure.extensions --query value --output tsv
```

**You should see:** `POSTGIS,PG_TRGM`.

### A4. Firewall: allow Azure services and your laptop

**What and why:** By default nothing can reach the server. Two rules are needed:
- **Azure services** (the special `0.0.0.0` rule), so the Container App can connect.
  This rule admits any Azure-hosted address, not only yours. The strong password plus
  TLS (`sslmode=require`) is what protects the database. That's acceptable for the
  capstone; note it in the handoff.
- **Your laptop's public IP**, so you can load the City of Calgary data and run
  migrations from home. If your IP changes (another network), add a new rule.

```powershell
az postgres flexible-server firewall-rule create --resource-group $RG --server-name $PG `
  --name AllowAzureServices --start-ip-address 0.0.0.0 --end-ip-address 0.0.0.0

$MYIP = (Invoke-RestMethod https://api.ipify.org)
az postgres flexible-server firewall-rule create --resource-group $RG --server-name $PG `
  --name david-laptop --start-ip-address $MYIP --end-ip-address $MYIP
```

**Check:** `az postgres flexible-server firewall-rule list --resource-group $RG --server-name $PG --output table` shows both rules.

### A5. Prove PostGIS works

**What and why:** One query confirms the network path, the password, and the extension
allow-list all at once. The first time, `az` offers to install its `rdbms-connect`
extension; answer `y`.

```powershell
az postgres flexible-server execute --name $PG --admin-user $PG_USER --admin-password $PG_PASSWORD `
  --database-name $PG_DB `
  --querytext "CREATE EXTENSION IF NOT EXISTS postgis; CREATE EXTENSION IF NOT EXISTS pg_trgm; SELECT postgis_version();"
```

**You should see:** a version such as `3.4 USE_GEOS=1 USE_PROJ=1 USE_STATS=1`.

**If it says** `extension "postgis" is not allow-listed`, redo A3.
**If it times out**, redo A4: your IP may have changed.

### A6. Build the connection string (keep it secret)

**What and why:** This one line is everything the API needs to reach the database. It
contains the password, so it goes **only** into your password manager and, in Part D,
into the Container App's secrets.

```powershell
$PG_HOST = az postgres flexible-server show --resource-group $RG --name $PG --query fullyQualifiedDomainName -o tsv
$DB_URL = "postgresql://$($PG_USER):$($PG_PASSWORD)@$($PG_HOST):5432/$($PG_DB)?sslmode=require"
"Save as 'PBRA database URL':  $DB_URL"
```

---

## Part B. Blob Storage for uploaded documents

### B1. Create the storage account

**What and why:** A storage account holds files ("blobs"). Uploaded EnerGuide PDFs are
stored here, and the database keeps only their path.
- **Standard_LRS** keeps three copies in one datacentre: the cheapest option.
- **Public blob access off**: files can only be read with the key, never through a
  public link.
- **TLS 1.2 minimum**: no old, weak encryption.

```powershell
az storage account create --name $ST --resource-group $RG --location $LOC `
  --sku Standard_LRS --kind StorageV2 `
  --min-tls-version TLS1_2 --allow-blob-public-access false
```

**Common error:** `The storage account named ... is already taken`: names are global.
Change `$SUFFIX`, rerun guide 01 step 2, and dot-source the file again.

### B2. Create the `documents` container and keep the connection string

**What and why:** A *container* is a folder inside the account. The app writes to
`documents/`. The connection string is the key the API uses (**secret**).

```powershell
$ST_CONN = az storage account show-connection-string --name $ST --resource-group $RG --query connectionString -o tsv
az storage container create --name documents --connection-string $ST_CONN
"Save as 'PBRA blob connection string':  $ST_CONN"
```

**Check:**

```powershell
az storage container list --connection-string $ST_CONN --query "[].name" -o tsv
```

**You should see:** `documents`.

---

## Part C. Document Intelligence (OCR)

### C1. Create it

**What and why:** Azure AI Document Intelligence reads a PDF and returns its text, its
key–value pairs ("Heated floor area: 286.3 m²") and its tables, each with a confidence
score. The API uses the **prebuilt-layout** model.

**Use S0, not the free F0.** F0 only analyses the **first 2 pages** of a document and
files up to 4 MB, and the EnerGuide sheet's house details are on **page 3**. S0 costs
about one cent per page, so testing costs pennies.

First, confirm the kind is available in your region:

```powershell
az cognitiveservices account list-kinds --output tsv | Select-String FormRecognizer
```

**You should see:** `FormRecognizer`. That's Document Intelligence's resource kind (its
old name).

```powershell
az cognitiveservices account create --name $DI --resource-group $RG --location $LOC `
  --kind FormRecognizer --sku S0 --custom-domain $DI --yes
```

**If the region doesn't offer it**, use `eastus` for this one resource:
`--location eastus`. That's fine; it's called over HTTPS.

### C2. Endpoint and key

**What and why:** The API needs the **endpoint** (a URL, not secret) and a **key**
(**secret**).

```powershell
$DI_ENDPOINT = az cognitiveservices account show --name $DI --resource-group $RG --query properties.endpoint -o tsv
$DI_KEY = az cognitiveservices account keys list --name $DI --resource-group $RG --query key1 -o tsv
"Endpoint (not secret): $DI_ENDPOINT"
"Save as 'PBRA Document Intelligence key':  $DI_KEY"
```

**Check:** the endpoint looks like `https://pbra-docint-xxxx.cognitiveservices.azure.com/`.

---

## Part D. Container Apps: where the API runs

### D1. Create the environment

**What and why:** A Container Apps *environment* is the shared space your app runs in
(network, logs). This command also creates a **Log Analytics workspace** automatically,
which is where the API's logs go. Takes 2–4 minutes.

```powershell
az containerapp env create --name $CAE --resource-group $RG --location $LOC
```

**Check:** `az containerapp env show --name $CAE --resource-group $RG --query properties.provisioningState -o tsv` prints `Succeeded`.

### D2. Create the app with a placeholder image

**What and why:** You'll create the app now with Microsoft's tiny "hello" image, so you
can see the whole path (public URL → container) work before the PBRA image exists.
- `--ingress external` gives it a public `https://` address.
- `--min-replicas 0` lets it scale to zero when idle, which costs nothing.
- 1 vCPU / 2 GiB is enough for the recommendations endpoint's eight engine runs.
- `--max-replicas 1`: one copy, so database migrations at start-up never run twice at once.

```powershell
az containerapp create --name $APP --resource-group $RG --environment $CAE `
  --image mcr.microsoft.com/k8se/quickstart:latest `
  --target-port 80 --ingress external `
  --min-replicas 0 --max-replicas 1 `
  --cpu 1.0 --memory 2.0Gi
```

**Check:**

```powershell
$FQDN = az containerapp show --name $APP --resource-group $RG --query properties.configuration.ingress.fqdn -o tsv
"https://$FQDN"
(Invoke-WebRequest -UseBasicParsing "https://$FQDN").StatusCode
```

**You should see:** the URL and `200`. Open it in a browser: a Microsoft welcome page.
The first request after idle takes a few seconds (scale from zero).

**Save the URL in Teams**; Sebastian and Sophia will need it.

### D3. Store the secrets in the app

**What and why:** Container Apps keeps *secrets* separately from normal settings: they're
encrypted, not shown in the portal by default, and the container only sees them as
environment variables you map. Names must be lowercase with hyphens.

```powershell
az containerapp secret set --name $APP --resource-group $RG --secrets `
  database-url="$DB_URL" `
  blob-connection-string="$ST_CONN" `
  docint-key="$DI_KEY"
```

(If this window no longer has `$DB_URL`, `$ST_CONN` or `$DI_KEY`, paste them from your
password manager into the same variables first.)

**Check (names only, values stay hidden):**

```powershell
az containerapp secret list --name $APP --resource-group $RG --query "[].name" -o tsv
```

### D4. Environment variables

**What and why:** These are the settings the API reads at start-up (`api/settings.py`;
every name starts `PBRA_`). `secretref:` means "take the value from that secret", so the
secret never appears in the app's configuration.

```powershell
az containerapp update --name $APP --resource-group $RG --set-env-vars `
  PBRA_ENV=prod `
  PBRA_REPOSITORY=postgres `
  PBRA_DATABASE_URL=secretref:database-url `
  PBRA_BLOB_CONNECTION_STRING=secretref:blob-connection-string `
  PBRA_DOC_INTELLIGENCE_ENDPOINT=$DI_ENDPOINT `
  PBRA_DOC_INTELLIGENCE_KEY=secretref:docint-key
```

`PBRA_REPOSITORY`, the storage and the OCR settings only take effect once the matching
code (D2, D6) is merged. Setting them now is harmless.

> **Before the `D2-protocol` PR is merged, use `PBRA_ENV=dev` instead of `prod`.** Until
> then, the API refuses every request outside dev (the old sign-in placeholder). Switch to
> `prod` once that PR is on `main`:
> `az containerapp update --name $APP --resource-group $RG --set-env-vars PBRA_ENV=prod`

### D5. CORS: let the frontend call the API

**What and why:** Browsers block a web page on one address (the frontend on
`localhost:5173`) from calling an API on another (your Azure URL) unless the API says
that origin is allowed. CORS is set here at the Container Apps level, so the Python app
doesn't add the headers a second time.

```powershell
az containerapp ingress cors enable --name $APP --resource-group $RG `
  --allowed-origins http://localhost:3000 http://localhost:5173 `
  --allowed-methods GET POST PUT PATCH DELETE OPTIONS `
  --allowed-headers "*"
```

When Sebastian and Sophia deploy the frontend, add its URL with
`az containerapp ingress cors update --name $APP --resource-group $RG --allowed-origins <all origins, space-separated>`.

**Check:** `az containerapp ingress cors show --name $APP --resource-group $RG`.

### D6. Switch to the PBRA image

Do this once the `Dockerfile` is merged (Claude writes it as part of the D7 code). After
guide 03, GitHub Actions does it automatically on every merge. This first time by hand
shows you what the pipeline will automate.

**What and why:** Build the container image on your laptop, push it to GitHub Container
Registry (GHCR), and point the app at it. The API listens on port **8000**.

1. Start **Docker Desktop**, and wait until it says "Engine running".
2. Create a GitHub **personal access token (classic)** with the `write:packages` scope:
   GitHub → Settings → Developer settings → Personal access tokens. It's a secret; use it
   only in the next command.

```powershell
cd "$HOME\Desktop\CODING PROJECTS\Capstone\BackendEngine"
docker build -t "$($IMAGE):manual" .
$GH_USER = "your-github-username"
Read-Host "Paste the GitHub token" | docker login ghcr.io -u $GH_USER --password-stdin
docker push "$($IMAGE):manual"
```

3. Make the package **public**, so Container Apps can pull it without a password:
   GitHub → the **Capstone-PBRA** organisation → **Packages** → `backendengine` →
   **Package settings** → Change visibility → **Public**. The image contains code but
   no secrets.
   (If the organisation doesn't allow public packages, tell Claude: the app then needs
   registry credentials instead.)

```powershell
az containerapp ingress update --name $APP --resource-group $RG --target-port 8000
az containerapp update --name $APP --resource-group $RG --image "$($IMAGE):manual"
```

**Check (the first start loads the weather data; allow up to a minute):**

```powershell
Invoke-RestMethod "https://$FQDN/health"
Invoke-RestMethod "https://$FQDN/health/ready"
```

**You should see:** `status: ok`, then `status: ready`. Open `https://<FQDN>/docs` in a
browser for the interactive API docs.

**If it never gets ready**, read the logs:

```powershell
az containerapp logs show --name $APP --resource-group $RG --tail 100
```

### D7. Demo days only: keep one copy warm

**What and why:** Scaling to zero means the first request after idle waits ~20 s while
pandas, pvlib and the weather data load. On Dec 3–4 keep one replica running, then set
it back afterwards.

```powershell
az containerapp update --name $APP --resource-group $RG --min-replicas 1   # demo days
az containerapp update --name $APP --resource-group $RG --min-replicas 0   # afterwards
```

---

## Done when (D7)

- [ ] `postgis_version()` answers from the Azure database (A5)
- [ ] `documents` container exists (B2)
- [ ] Document Intelligence endpoint and key saved (C2)
- [ ] The app URL answers, first with the placeholder (D2), then `/health` with the PBRA image (D6)
- [ ] Secrets and `PBRA_` settings set (D3, D4), CORS set (D5)
- [ ] App URL posted in Teams; secrets only in your password manager

**Next:** guide 03 makes every merge to `main` deploy automatically.
