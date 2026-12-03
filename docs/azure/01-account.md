# Azure guide 01: account, resource group, budget, team access (task T03)

You'll set up the Azure side yourself, one step at a time. Every step says **what it
creates**, **why**, the **command**, **what you should see**, and **how to check it**.
Run the commands in **PowerShell** (not Git Bash). Copy one block at a time.

By the end of this guide:
- the Azure CLI is installed and signed in to your **Azure for Students** subscription
- the services PBRA needs are registered on the subscription
- one resource group, `rg-pbra`, holds everything for the project
- a budget alert is set (or you know why it can't be on this subscription)
- Ebube can see and change the resources

Time: about 30 minutes.

> **Never paste a password, key or connection string into the repo, a commit, Teams
> or a chat.** Keep them in a password manager. The guides tell you where each one goes.

---

## Step 0. Install the Azure CLI

**What and why:** `az` is Microsoft's command-line tool for Azure. Everything in these
guides is an `az` command, so you can repeat it, read it back later, and see exactly what
changed.

```powershell
winget install --exact --id Microsoft.AzureCLI
```

Close PowerShell and open a new window (so it picks up the new `PATH`), then check:

```powershell
az version
```

**You should see:** a small JSON block with `"azure-cli": "2.x.x"`.

**If `winget` isn't found:** download the MSI from
https://aka.ms/installazurecliwindowsx64 and run it.

---

## Step 1. Sign in and pick the subscription

**What and why:** `az login` opens a browser so you sign in with the account that owns
your Azure for Students credit. A student account often sees more than one subscription
or directory, so set the right one as the default for every later command.

```powershell
az login
```

**You should see:** a browser sign-in, then a table of subscriptions in the terminal.
Pick your student subscription when asked. Its **name varies** (it may be "Azure for
Students", or a generic "Azure subscription 1" under your school's tenant), so go by
what it is, not its name.

List your subscriptions. If there's only one, it's already the default and there's
nothing to set. If there are several, set yours by its **ID** (names can repeat):

```powershell
az account list --output table
az account set --subscription "<the SubscriptionId of yours>"   # only if you have several
az account show --query "{name:name, id:id, tenant:tenantId, user:user.name}" --output table
```

Confirm it really is a student offer (this decides the $100 credit and the region limits):

```powershell
$SUB_ID = az account show --query id -o tsv
az rest --method get --url "https://management.azure.com/subscriptions/$($SUB_ID)?api-version=2022-12-01" `
  --query subscriptionPolicies.quotaId -o tsv
```

**Check:** the quota id starts with `AzureForStudents` (student credit) or `FreeTrial`
(the Azure free account: credit for the first 30 days, plus 12 months of free services
that include a B1ms PostgreSQL server). Both work for PBRA. For `FreeTrial`, check how
many days of trial are left in the portal (Subscriptions → your subscription → Overview):
it must last past the demo. If it says something else (e.g. `EnterpriseAgreement` or
`Sponsored`), the subscription belongs to the school, not to you: stop and tell Claude,
because the budget and cost steps differ.

---

## Step 2. Save your names in one file (outside the repo)

**What and why:** The same names (resource group, region, server names) come up in every
guide. Keeping them in one PowerShell file means you **dot-source** it at the start of
each session instead of retyping. The file holds **names only, no secrets**. It lives in
your home folder, not the repo.

Storage account and Document Intelligence names must be **globally unique**, lowercase,
and contain no hyphens (storage). The `$SUFFIX` below makes them unique. Pick 4–6 random
letters or digits, for example `dv7k2`.

```powershell
$SUFFIX = "dv7k2"   # <-- change to your own 4-6 lowercase letters/digits

@"
# PBRA Azure names. Dot-source at the start of a session:  . `$HOME\pbra-azure.ps1
`$SUB     = "$(az account show --query id -o tsv)"
`$TENANT  = "$(az account show --query tenantId -o tsv)"
`$LOC     = "canadacentral"
`$RG      = "rg-pbra"
`$PG      = "pbra-pg-$SUFFIX"          # PostgreSQL server (guide 02)
`$PG_DB   = "pbra"
`$PG_USER = "pbraadmin"
`$ST      = "pbrast$SUFFIX"            # storage account: 3-24 lowercase letters/digits
`$DI      = "pbra-docint-$SUFFIX"      # Document Intelligence
`$CAE     = "pbra-env"                 # Container Apps environment
`$APP     = "pbra-api"                 # Container App
`$ID      = "id-pbra-github"           # identity GitHub uses to deploy (guide 03)
`$REPO    = "Capstone-PBRA/BackendEngine"
`$IMAGE   = "ghcr.io/capstone-pbra/backendengine"
"@ | Set-Content -Encoding utf8 "$HOME\pbra-azure.ps1"

# Windows blocks running .ps1 files by default. Allow your own local scripts (once per
# user; downloaded scripts still need a signature). Guide 02 needs it too, for the
# Python virtual environment's Activate.ps1.
Set-ExecutionPolicy -Scope CurrentUser -ExecutionPolicy RemoteSigned

. "$HOME\pbra-azure.ps1"
"$RG in $LOC, subscription $SUB"
```

**You should see:** `rg-pbra in canadacentral, subscription <a GUID>`.

From now on, every new PowerShell window starts with:

```powershell
. "$HOME\pbra-azure.ps1"
```

---

## Step 3. Register the resource providers

**What and why:** Each Azure service is a *resource provider*. A new subscription
doesn't always have them switched on, and creating a resource then fails with
"subscription is not registered to use namespace...". Registering is free and only
needs doing once.

| Provider | Used for |
|---|---|
| `Microsoft.App` | Container Apps (runs the API) |
| `Microsoft.OperationalInsights` | Log Analytics (Container Apps logs) |
| `Microsoft.DBforPostgreSQL` | PostgreSQL Flexible Server |
| `Microsoft.Storage` | Blob Storage for uploaded documents |
| `Microsoft.CognitiveServices` | Document Intelligence (OCR) |
| `Microsoft.ManagedIdentity` | The identity GitHub deploys with |

```powershell
$providers = "Microsoft.App","Microsoft.OperationalInsights","Microsoft.DBforPostgreSQL",
             "Microsoft.Storage","Microsoft.CognitiveServices","Microsoft.ManagedIdentity"
foreach ($p in $providers) { az provider register --namespace $p }
```

Registration takes 1–5 minutes. Check until every line says `Registered`:

```powershell
foreach ($p in $providers) { "{0,-34} {1}" -f $p, (az provider show --namespace $p --query registrationState -o tsv) }
```

Also install or update the Container Apps extension for the CLI:

```powershell
az extension add --name containerapp --upgrade
```

---

## Step 4. Create the resource group

**What and why:** A *resource group* is a folder for Azure resources. Everything PBRA
uses goes in `rg-pbra`, so you can see all the costs in one place, give Ebube access
once, and delete the whole project in one command after the demo.

**Region:** `canadacentral` (Toronto) is closest to Calgary that Azure for Students
usually allows. Student subscriptions only allow some regions. If a later command fails
with `RequestDisallowedByAzure` or "location is not allowed", the error message lists the
allowed regions: change `$LOC` in `$HOME\pbra-azure.ps1`, dot-source it again, and
recreate the group there. **Keep every resource in the same region.**

```powershell
az group create --name $RG --location $LOC
```

**Check:**

```powershell
az group show --name $RG --query "{name:name, location:location, state:properties.provisioningState}" --output table
```

**You should see:** `rg-pbra   canadacentral   Succeeded`.

---

## Step 5. Budget alert ($10 a month)

**What and why:** A budget emails you when spending reaches a share of an amount you
set. It does **not** stop anything by itself. On Azure for Students the real safety net
is the credit: when the $100 runs out, Azure stops the resources instead of billing you.
The budget is your early warning before that.

**Expect the alert to fire.** PostgreSQL Flexible Server (B1ms), running around the
clock, costs about $12–15 a month on its own. Guide 04 shows how to stop the server when
you're not working, which is what keeps the month under $10.

Budgets are easiest to set up in the portal, because the email alerts need a form the
CLI makes awkward:

1. Open https://portal.azure.com → search **Cost Management** → **Budgets** → make sure
   the scope at the top is **rg-pbra** (click the scope to change it) → **+ Add**.
2. Name `pbra-monthly`, Reset period **Monthly**, Amount **10**, then **Next**.
3. Add three alert conditions, type **Actual**: **50 %**, **80 %**, **100 %**.
4. Alert recipients: your email and Ebube's. Then **Create**.

**Check from the CLI:**

```powershell
az consumption budget list --resource-group $RG --output table
```

**If Cost Management says budgets aren't available for this subscription:** some
sponsorship offers, Azure for Students among them, don't support budgets. In that case,
watch the credit at https://www.microsoftazuresponsorships.com/Balance once a day, and
note in Teams that the budget alert couldn't be created. That's an acceptable outcome
for T03.

---

## Step 6. Give Ebube access

**What and why:** Ebube needs to see the resources, read logs, and help deploy.
**Contributor** on the resource group lets him change anything **inside `rg-pbra`** but
nothing else in your subscription, and he can't give access to anyone else.

First, Ebube must exist in your directory (tenant). Ask him for the email he signs in
to Azure with.

**6a. Invite him as a guest** (skip this if he's already in the same school directory as
you):

1. Portal → **Microsoft Entra ID** → **Users** → **+ New user** → **Invite external user**.
2. Enter his email and send. He accepts the invitation from his inbox.

**If inviting is blocked:** a school directory often doesn't let students invite guests.
Then skip to the fallback at the end of this step.

**6b. Assign the role** (once he's accepted):

```powershell
$EBUBE = "ebube@example.com"   # <-- the email he signed in with
az role assignment create --assignee $EBUBE --role Contributor `
  --scope "/subscriptions/$SUB/resourceGroups/$RG"
```

**Check:**

```powershell
az role assignment list --resource-group $RG --output table
```

**You should see:** a row with his name, role `Contributor`, scope ending in `rg-pbra`.
He can now run `az login` and `az account set --subscription $SUB`.

**Fallback if he can't be added:** he doesn't strictly need portal access. Deployments
go through GitHub Actions (guide 03), which uses its own identity. He can read logs
through you, and through the `/health` endpoint once it's deployed.

---

## Done when (T03)

- [ ] `az account show` shows your student subscription, and its quota id starts with `AzureForStudents` or `FreeTrial`
- [ ] All six providers show `Registered`
- [ ] `rg-pbra` exists in an allowed region
- [ ] Budget created, or noted in Teams as unavailable
- [ ] Ebube has Contributor on `rg-pbra` (or the fallback is agreed)

**Next:** guide 02 creates the database first. Do it soon: it's the step most likely to
hit a student-subscription limit, and finding out early leaves time for the fallback.
