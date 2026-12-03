# Azure guide 03: deploy on every merge to main (task D8)

Goal (from the plan): **a merged PR is live within 10 minutes with no manual step.**

You'll do two things:
1. **Part A, in Azure:** create an identity that GitHub Actions can sign in as, **without
   any stored password**.
2. **Part B, in the repo:** write `.github/workflows/deploy.yml` yourself, block by block.
   Each block is explained. A complete version is at the end, to check your work against.

Prerequisites: guides 01 and 02 done (including D6: the app runs the PBRA image), and
the `Dockerfile` merged. Start PowerShell with `. "$HOME\pbra-azure.ps1"`.

---

## How GitHub signs in to Azure (OIDC, no password)

The old way was to save an Azure password in GitHub secrets. Passwords leak and expire.
Instead you'll use **OpenID Connect (OIDC)**:

1. During a workflow run, GitHub issues a short-lived token that says, in effect, "I am
   a workflow in `Capstone-PBRA/BackendEngine`, running on branch `main`".
2. Azure has a **managed identity** that trusts exactly that statement (a *federated
   credential*), and nothing else.
3. Azure swaps the GitHub token for an Azure token valid for a few minutes. Nothing
   reusable is ever stored.

So a workflow on another branch, a fork, or another repo **cannot** deploy.

---

## Part A. The identity (in Azure)

### A1. Create a user-assigned managed identity

**What and why:** An identity that lives in `rg-pbra` and that GitHub will act as. It
doesn't need an app registration in Entra ID, which student directories often block.

```powershell
az identity create --name $ID --resource-group $RG --location $LOC
$CLIENT_ID = az identity show --name $ID --resource-group $RG --query clientId -o tsv
$PRINCIPAL_ID = az identity show --name $ID --resource-group $RG --query principalId -o tsv
"client id: $CLIENT_ID"
```

`$CLIENT_ID` isn't a secret: it names the identity but can't be used without GitHub's
token.

### A2. Trust GitHub's `main` branch (federated credential)

**What and why:** This is the "trust exactly that statement" part.
- **issuer**: GitHub's token service.
- **subject**: the exact repo and branch, **case-sensitive**: copy the owner/repo exactly
  as it appears in the GitHub URL.
- **audience**: the standard value for Azure.

```powershell
az identity federated-credential create --name github-main `
  --identity-name $ID --resource-group $RG `
  --issuer "https://token.actions.githubusercontent.com" `
  --subject "repo:$($REPO):ref:refs/heads/main" `
  --audiences "api://AzureADTokenExchange"
```

**Check:**

```powershell
az identity federated-credential list --identity-name $ID --resource-group $RG `
  --query "[].{name:name, subject:subject}" --output table
```

**You should see:** `github-main   repo:Capstone-PBRA/BackendEngine:ref:refs/heads/main`.

**Some organisations use ID-based subjects.** GitHub can put the owner's and repo's
numeric IDs in the subject, e.g.
`repo:Capstone-PBRA@346052337/BackendEngine@1428971213:ref:refs/heads/main`. Then
`azure/login` fails, and its log shows the real value on the line `subject claim - ...`.
Add a second credential with that exact text (it's not a secret; keep the first one):

```powershell
az identity federated-credential create --name github-main-ids `
  --identity-name $ID --resource-group $RG `
  --issuer "https://token.actions.githubusercontent.com" `
  --subject "<the subject claim from the azure/login log>" `
  --audiences "api://AzureADTokenExchange"
```

Wait a minute, then re-run the failed job.

### A3. Let it update the app (Contributor on the resource group)

**What and why:** The workflow runs `az containerapp update`, which needs write access.
**Contributor on `rg-pbra` only**: it can't touch anything outside the project.

```powershell
az role assignment create --assignee-object-id $PRINCIPAL_ID --assignee-principal-type ServicePrincipal `
  --role Contributor --scope "/subscriptions/$SUB/resourceGroups/$RG"
```

**Check:** `az role assignment list --resource-group $RG --output table` now includes the identity.
New role assignments can take up to 5 minutes to apply.

### A4. Give GitHub the three IDs

**What and why:** The workflow needs to know which identity, directory and subscription
to sign in to. These are **IDs, not secrets**, so they go in GitHub *variables*, not
*secrets*.

```powershell
"AZURE_CLIENT_ID       = $CLIENT_ID"
"AZURE_TENANT_ID       = $TENANT"
"AZURE_SUBSCRIPTION_ID = $SUB"
"AZURE_RESOURCE_GROUP  = $RG"
"AZURE_CONTAINER_APP   = $APP"
```

In GitHub: the repo → **Settings** → **Secrets and variables** → **Actions** →
**Variables** tab → **New repository variable**. Add all five, with the names exactly as
printed.

(Changing repo settings needs admin rights on the repo. If you don't have them, ask
whoever owns the **Capstone-PBRA** organisation.)

Also check the organisation lets Actions publish packages: org → **Settings** →
**Actions** → **General** → **Workflow permissions**. The workflow asks for
`packages: write` itself (below), but some organisations block that setting.

---

## Part B. Write `.github/workflows/deploy.yml`

Create a branch first (one branch per task ID):

```powershell
git switch main; git pull
git switch -c D8-deploy-pipeline
```

Create `.github/workflows/deploy.yml` and build it up from these blocks.

### B1. When it runs

**Deploy only code that passed the tests.** CI (`ci.yml`) already runs the tests on
every push. This workflow waits for CI to **finish successfully on `main`**, then deploys
that exact commit. `workflow_dispatch` adds a "Run workflow" button for redeploying by
hand.

```yaml
name: Deploy

on:
  workflow_run:
    workflows: [CI]          # the `name:` of .github/workflows/ci.yml
    types: [completed]
    branches: [main]
  workflow_dispatch:
```

### B2. Permissions and one-at-a-time

**What and why:** A workflow's built-in token gets only the permissions you list.
- `id-token: write` is what lets the job ask GitHub for the OIDC token.
- `packages: write` lets it push the image to GHCR.
- `concurrency` makes two quick merges deploy one after the other instead of racing.

```yaml
permissions:
  contents: read
  packages: write
  id-token: write

concurrency:
  group: deploy-production
  cancel-in-progress: false
```

### B3. The job, and which commit it deploys

**What and why:** `if:` skips the job when CI failed (a manual run always proceeds).
`SHA` is the commit to deploy: the one CI tested, or the current one for a manual run.
Image names on GHCR must be **lowercase**.

```yaml
jobs:
  deploy:
    if: github.event_name == 'workflow_dispatch' || github.event.workflow_run.conclusion == 'success'
    runs-on: ubuntu-latest
    timeout-minutes: 15
    env:
      SHA: ${{ github.event.workflow_run.head_sha || github.sha }}
      IMAGE: ghcr.io/capstone-pbra/backendengine
    steps:
      - uses: actions/checkout@v4
        with:
          ref: ${{ env.SHA }}
```

### B4. Build and push the image

**What and why:**
- `setup-buildx` enables the faster builder with caching.
- `login-action` signs in to GHCR with the workflow's own token (`GITHUB_TOKEN`), so
  there's no personal token to manage.
- `build-push-action` builds the `Dockerfile`, tags the image with the commit SHA (so
  every deploy is traceable) and `main` (latest), and passes the SHA in so the API
  reports which engine version produced each run.
- The `gha` cache reuses unchanged layers: the slow dependency install only reruns when
  `pyproject.toml` changes.

```yaml
      - uses: docker/setup-buildx-action@v3

      - uses: docker/login-action@v3
        with:
          registry: ghcr.io
          username: ${{ github.actor }}
          password: ${{ secrets.GITHUB_TOKEN }}

      - uses: docker/build-push-action@v6
        with:
          context: .
          push: true
          tags: |
            ${{ env.IMAGE }}:${{ env.SHA }}
            ${{ env.IMAGE }}:main
          build-args: GIT_SHA=${{ env.SHA }}
          cache-from: type=gha
          cache-to: type=gha,mode=max
```

### B5. Sign in to Azure (OIDC)

**What and why:** This is where the federated credential from A2 gets used. No secret
appears anywhere.

```yaml
      - uses: azure/login@v2
        with:
          client-id: ${{ vars.AZURE_CLIENT_ID }}
          tenant-id: ${{ vars.AZURE_TENANT_ID }}
          subscription-id: ${{ vars.AZURE_SUBSCRIPTION_ID }}
```

### B6. Point the app at the new image

**What and why:** The same command you ran by hand in guide 02 D6. Container Apps starts
a new *revision* with the new image. The app runs database migrations before it starts
serving (`scripts/start.sh`).

```yaml
      - name: Deploy the new image
        run: |
          az config set extension.use_dynamic_install=yes_without_prompt
          az containerapp update \
            --name "${{ vars.AZURE_CONTAINER_APP }}" \
            --resource-group "${{ vars.AZURE_RESOURCE_GROUP }}" \
            --image "${{ env.IMAGE }}:${{ env.SHA }}"
```

(These run on Linux, so lines continue with `\`, not PowerShell's backtick.)

### B7. Smoke test: fail the run if the new version isn't healthy

**What and why:** A green deploy should mean "the API is up", not "the command ran".
This asks the app for its URL, then retries `/health/ready` for up to 3 minutes, which
covers the cold start.

```yaml
      - name: Check the API is ready
        run: |
          FQDN=$(az containerapp show \
            --name "${{ vars.AZURE_CONTAINER_APP }}" \
            --resource-group "${{ vars.AZURE_RESOURCE_GROUP }}" \
            --query properties.configuration.ingress.fqdn -o tsv)
          for i in $(seq 1 18); do
            if curl -fsS "https://$FQDN/health/ready"; then echo; echo "Live: https://$FQDN"; exit 0; fi
            echo "not ready yet ($i/18)"; sleep 10
          done
          echo "The new revision never became ready"; exit 1
```

### B8. Open the PR

```powershell
git add .github/workflows/deploy.yml
git commit -m "D8: deploy to Container Apps on every merge to main"
git push -u origin D8-deploy-pipeline
```

Open the pull request on GitHub and ask Claude (or Ebube) to review it.

`workflow_run` only fires for workflows that are already on `main`. So the first real
deploy happens **after** this PR is merged. You can also trigger it from the **Actions**
tab → **Deploy** → **Run workflow**.

---

## Check it works

1. Merge a small PR (even a README line).
2. GitHub → **Actions**: **CI** runs, then **Deploy** starts by itself.
3. Deploy's last step prints `Live: https://...`.
4. Confirm the app runs the new image:

```powershell
az containerapp show --name $APP --resource-group $RG `
  --query "properties.template.containers[0].image" -o tsv
```

**You should see:** `ghcr.io/capstone-pbra/backendengine:<the merged commit's SHA>`.

Time from merge to `Live`: aim for under 10 minutes. CI takes ~3–4, the build ~2–4
(faster once cached), and the deploy and health check ~1–2.

---

## When it fails

| Error | Meaning | Fix |
|---|---|---|
| `AADSTS700213` / `No matching federated identity record found` | The subject doesn't match | A2: the subject must equal the `subject claim` line in the azure/login log, character for character (case matters; it may contain `@` IDs) |
| `AuthorizationFailed` on `containerapp update` | The role isn't applied yet, or is missing | A3; wait 5 minutes after assigning |
| `denied: permission_denied` when pushing to ghcr.io | The organisation blocks Actions from writing packages | Org → Settings → Actions → Workflow permissions; or package settings → Manage Actions access → add this repo with Write |
| App revision fails: `unauthorized` pulling the image | The package is private | Make the package public (guide 02 D6), or tell Claude to add registry credentials |
| Smoke test times out | The app crashed on start-up | `az containerapp logs show --name $APP --resource-group $RG --tail 100` |
| Deploy never starts after CI | The `workflows: [CI]` name doesn't match, or the workflow isn't on `main` yet | The name must equal `name: CI` in `ci.yml` |

---

<details>
<summary><b>Check your work: the complete deploy.yml</b></summary>

```yaml
name: Deploy

on:
  workflow_run:
    workflows: [CI]
    types: [completed]
    branches: [main]
  workflow_dispatch:

permissions:
  contents: read
  packages: write
  id-token: write

concurrency:
  group: deploy-production
  cancel-in-progress: false

jobs:
  deploy:
    if: github.event_name == 'workflow_dispatch' || github.event.workflow_run.conclusion == 'success'
    runs-on: ubuntu-latest
    timeout-minutes: 15
    env:
      SHA: ${{ github.event.workflow_run.head_sha || github.sha }}
      IMAGE: ghcr.io/capstone-pbra/backendengine
    steps:
      - uses: actions/checkout@v4
        with:
          ref: ${{ env.SHA }}

      - uses: docker/setup-buildx-action@v3

      - uses: docker/login-action@v3
        with:
          registry: ghcr.io
          username: ${{ github.actor }}
          password: ${{ secrets.GITHUB_TOKEN }}

      - uses: docker/build-push-action@v6
        with:
          context: .
          push: true
          tags: |
            ${{ env.IMAGE }}:${{ env.SHA }}
            ${{ env.IMAGE }}:main
          build-args: GIT_SHA=${{ env.SHA }}
          cache-from: type=gha
          cache-to: type=gha,mode=max

      - uses: azure/login@v2
        with:
          client-id: ${{ vars.AZURE_CLIENT_ID }}
          tenant-id: ${{ vars.AZURE_TENANT_ID }}
          subscription-id: ${{ vars.AZURE_SUBSCRIPTION_ID }}

      - name: Deploy the new image
        run: |
          az config set extension.use_dynamic_install=yes_without_prompt
          az containerapp update \
            --name "${{ vars.AZURE_CONTAINER_APP }}" \
            --resource-group "${{ vars.AZURE_RESOURCE_GROUP }}" \
            --image "${{ env.IMAGE }}:${{ env.SHA }}"

      - name: Check the API is ready
        run: |
          FQDN=$(az containerapp show \
            --name "${{ vars.AZURE_CONTAINER_APP }}" \
            --resource-group "${{ vars.AZURE_RESOURCE_GROUP }}" \
            --query properties.configuration.ingress.fqdn -o tsv)
          for i in $(seq 1 18); do
            if curl -fsS "https://$FQDN/health/ready"; then echo; echo "Live: https://$FQDN"; exit 0; fi
            echo "not ready yet ($i/18)"; sleep 10
          done
          echo "The new revision never became ready"; exit 1
```

</details>
