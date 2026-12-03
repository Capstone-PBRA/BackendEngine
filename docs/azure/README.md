# Azure set-up guides

Step-by-step guides for building PBRA's Azure environment by hand with the Azure CLI.
Each step says what it creates, why, the command, and how to check it worked.

| Guide | Task | What you end up with |
|---|---|---|
| [01-account.md](01-account.md) | T03 | CLI signed in, providers registered, `rg-pbra`, budget alert, Ebube's access |
| [02-resources.md](02-resources.md) | D7 | PostgreSQL + PostGIS, Blob Storage, Document Intelligence, the Container App at a public URL, then loading the City of Calgary open data (Part E) |
| [03-deploy-pipeline.md](03-deploy-pipeline.md) | D8 | GitHub Actions deploys every merge to `main` (OIDC, no stored password) |
| [04-teardown-and-costs.md](04-teardown-and-costs.md) | — | Stopping the database to stay under $10/month; deleting everything after the demo |

Rules that apply throughout:
- Commands are for **PowerShell**. Start each session with `. "$HOME\pbra-azure.ps1"` (guide 01, step 2).
- **Secrets** (database password and URL, storage connection string, Document Intelligence
  key, GitHub tokens) go in a password manager and in the Container App's secrets, **never**
  in the repo, a commit, Teams or a chat.
- Keep **every resource in one region** (`$LOC`).
