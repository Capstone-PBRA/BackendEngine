# Azure guide 04: keeping costs under $10, and tearing it all down

Start PowerShell with `. "$HOME\pbra-azure.ps1"`.

## Where the money goes

| Resource | How it's billed | What to do |
|---|---|---|
| PostgreSQL B1ms | **By the hour while running** (~$0.02/h), plus storage (~$4/month for 32 GB) | **Stop it when you're not working** (below). This is the one that matters. |
| Container App | Per second of CPU/memory **while a replica runs**; a monthly free grant covers a demo | Keep `--min-replicas 0` except on demo days |
| Document Intelligence S0 | Per page analysed (~1 cent) | Nothing; testing uses a few pages |
| Storage account | Per GB stored | Nothing; a few PDFs cost fractions of a cent |
| Log Analytics | Per GB of logs ingested; small free allowance | Nothing at this volume |

A stopped Postgres server still pays for its **storage**, but not for compute. Compute
is most of the cost.

## Daily routine: stop the database when you stop working

```powershell
# end of the day
az postgres flexible-server stop --resource-group $RG --name $PG

# start of the day (takes 1-3 minutes)
az postgres flexible-server start --resource-group $RG --name $PG
az postgres flexible-server show --resource-group $RG --name $PG --query state -o tsv   # -> Ready
```

**Things to know:**
- **Azure starts a stopped server again automatically after 7 days.** If you're away
  longer, stop it again.
- **While the database is stopped, the deployed API stays up**: `/health` still answers.
  But anything that saves or loads a project fails. `/health/ready` stays green because
  it only checks the app itself. So **start the database before Ebube, Sebastian or
  Sophia test**, and say in Teams when it's off.
- **Leave it running Dec 3–4 and on demo day (Dec 11).**

## Check what's been spent

- **Credit left:** https://www.microsoftazuresponsorships.com/Balance
- **Cost by resource:** portal → **Cost Management** → **Cost analysis**, scope `rg-pbra`,
  group by *Resource*. Costs appear about a day late.

## Tear down after the demo

Do this **after the Dec 11 demo**, once the team agrees nothing more is needed.

### 1. Keep anything worth keeping (optional)

The plan's test results and the code are all in GitHub. The only data that exists
nowhere else is what's in the database (saved demo projects). If the final report needs
it, keep a dump. This needs PostgreSQL's `pg_dump`: Docker is the easiest way to run it
without installing Postgres.

```powershell
$PG_HOST = az postgres flexible-server show --resource-group $RG --name $PG --query fullyQualifiedDomainName -o tsv
docker run --rm -e PGPASSWORD=(Read-Host "Postgres admin password") -v "${PWD}:/out" postgis/postgis:16-3.4 `
  pg_dump --host $PG_HOST --username $PG_USER --dbname $PG_DB --format custom --file /out/pbra-final.dump
```

Keep `pbra-final.dump` out of the repo; it may contain test data the team uploaded.

### 2. Delete the resource group

**What and why:** Deleting `rg-pbra` deletes **everything inside it** in one go: the
database, storage, OCR, Container Apps, logs, and the deploy identity. It also removes
Ebube's access, since that was granted on the group. **It can't be undone.**

```powershell
az group delete --name $RG --yes --no-wait
```

Check after 10–15 minutes:

```powershell
az group exists --name $RG    # -> false
```

### 3. Tidy GitHub

- Delete the five `AZURE_*` repository variables (Settings → Secrets and variables → Actions).
- Disable the **Deploy** workflow (Actions → Deploy → `...` → Disable workflow), or it
  fails on every merge once Azure is gone.
- Optionally delete the `backendengine` container package (org → Packages).
- Revoke the personal access token you made in guide 02 D6, if you haven't already.

### 4. Delete the local settings file

```powershell
Remove-Item "$HOME\pbra-azure.ps1"
```
