# SeaweedFS Console

[![CI](https://github.com/AsaZhou923/seaweedfs-console/actions/workflows/ci.yml/badge.svg)](https://github.com/AsaZhou923/seaweedfs-console/actions/workflows/ci.yml)

**A third-party web console for SeaweedFS cluster management and image asset workflows.**

English | [简体中文](README.zh-CN.md)

Manage clusters, buckets, IAM, files, and background services through one interface, with an image workbench for browsing, previews, diagnostics, duplicate detection, and derived variants.

SeaweedFS Console is an independent project, not the official SeaweedFS Admin UI. Its management adapters target a pinned **SeaweedFS OSS 4.48** baseline. Capabilities depend on the services and permissions available in your deployment.

## Features

| Area | Capabilities |
| --- | --- |
| Cluster | Dashboard, topology, configured service health, volumes, erasure coding, and collections |
| Buckets | Creation and guarded deletion, quotas, ownership, lifecycle rules, policies, versioning, and object lock |
| IAM | Users, access keys, groups, service accounts, and policies |
| Files and objects | Filer browsing and file operations; scoped S3 browsing, uploads, copies, downloads, and guarded version deletion |
| Workers and modules | Worker/plugin status, jobs, maintenance actions, MQ management, configured Mount clients, and S3 Tables/Iceberg/Lance previews |
| Image workbench | Indexed browsing and filters, bounded previews, metadata and access diagnostics, SHA256 duplicate candidates, presets, derived images, and capacity reports |

- **English and Simplified Chinese** interfaces, with English as the default.
- **Local administrator login** with server-side sessions, CSRF protection, and action/Scope checks.
- **Backend-only credentials**, restricted to explicitly approved endpoints.
- **Guarded writes** with durable intents, stable idempotency keys, and readback verification.
- **Persistent jobs** handled by a standalone worker and SQLite WAL.

## Quick start

The maintained local setup uses **Windows, PowerShell 7.5, Python 3.12, and Node.js 24**. You also need access to a SeaweedFS deployment; this project does not start SeaweedFS itself.

From the project root:

### 1. Configure credentials

```powershell
if (-not (Test-Path .\secrets.json)) {
    Copy-Item .\secrets.example.json .\secrets.json
}
```

Edit `secrets.json` and replace the example credentials and endpoints with your own. See [secrets.example.json](secrets.example.json) for S3, Admin, native HTTP, and optional gRPC configuration.

S3 credentials require a nonempty `allowed_endpoint_url`. Admin credentials bind the Admin URL and explicitly list approved native service endpoints. Only configure endpoints you intend the backend to access.

### 2. Install and start

```powershell
$env:CONSOLE_ADMIN_PASSWORD = 'replace-with-a-strong-password'
$env:CONSOLE_SECRETS_FILE = Join-Path (Get-Location) 'secrets.json'
pwsh -NoProfile -File scripts/start.ps1 -Install
```

The script creates a Python virtual environment, installs locked dependencies, builds the frontend, and starts the API and worker in the background.

Open **http://127.0.0.1:18765** and sign in as `admin` with the password you configured. Logs and process records are written to `output/`.

The administrator password is stored as a hash on first startup. Changing the environment variable later does not reset an existing account.

Sessions have an 8-hour idle timeout (`CONSOLE_SESSION_TTL_SECONDS`) and a 24-hour absolute lifetime (`CONSOLE_SESSION_ABSOLUTE_TTL_SECONDS`) by default. The server refreshes active sessions at intervals of up to one minute. Sign in again after expiry.

Login admits up to 5 attempts per direct peer and 30 in total per 60-second window, including successful attempts. Two password-verification slots are shared across API processes. An abandoned slot expires after 30 seconds. When a limit is reached, HTTP 429 includes a `Retry-After` header. The bundled launcher uses the TCP peer address, so users behind the same proxy share a peer limit. Existing sessions continue working during a login limit.

Cursor and CSRF tokens use independent random keys. On first use, the console creates `cursor-signing.key` and `csrf-signing.key` in `CONSOLE_DATA_DIR`. To supply the keys yourself, set separate values in `CONSOLE_CURSOR_SIGNING_KEY` and `CONSOLE_CSRF_SIGNING_KEY` for both the API and the worker. When upgrading from password-derived keys, reload the page to fetch a new CSRF token and restart any paginated listing.

### 3. Connect your services

1. Open **Settings** and create a Management Connection using your registered Admin credential reference.
2. Configure the approved Admin and native service endpoints. Associate an S3 connection where S3 functionality is needed.
3. For scoped object browsing or the image workbench, create a project and a Scope bound to a bucket and literal key prefix. Enable preview, original download, or writes only as needed.
4. For indexed image workflows, submit a scan to index objects. Submit a separate checksum scan to find exact duplicate candidates. Live Objects can browse an authorized Scope immediately.

Management writes are disabled by default. Enable only the actions and target ranges you need. Missing dependencies and unsupported capabilities are reported explicitly.

Bucket and Filer write results belong to the target where you submitted the change. If you switch buckets or directories before a write finishes, check operation history for its outcome before retrying.

Operation history shows the method, resource path and recorded target alongside the outcome. To check the current health of configured Filer and Master endpoints, open **Topology**.

When creating an additional IAM access key, open **Execution result → Raw API evidence** and save the key pair from `created_credentials` in the first confirmed receipt. Replaying the operation returns its recorded outcome without the secret. On SeaweedFS 4.48, blank service-account update fields keep their current values.

The image workbench uses the same visual layout as the management pages. Assets keeps filters and selection actions above the gallery, with jobs and duplicate/capacity evidence beside it. Jobs, Diagnostics, Operations, and Presets clear Scope-bound inputs and results when you change context.

Use **Browse files** on a bucket row to open its contents, or **Configuration** to edit its settings. Live Objects resolves a matching Scope across your available projects and keeps the requested management connection and bucket. If scoped access needs configuration, the page shows the requested target and opens Settings with its connection and bucket filled in. After adding a Scope, return to that target to browse immediately.

Filer files under `/buckets/<bucket>/` provide **Open object**, which carries the exact object key into scoped browsing. Downloads require original-download permission. Browsing works with management writes disabled. Live Objects shows the bucket, authorized root prefix, and current browsing prefix together, with raw evidence available in collapsed details.

In Filer Files and Live Objects, use the breadcrumbs or **Up** to return to a parent within the authorized root. Copy the address to reopen a directory after signing in, or use the sidebar to return to the directory you left. For S3, the address identifies the selected Scope as well as the bucket and literal prefix.

### Stop or restart

```powershell
pwsh -NoProfile -File scripts/stop.ps1
pwsh -NoProfile -File scripts/start.ps1
```

Keep your configuration environment variables set when restarting. API and worker processes can also be started separately from `backend/` with the same absolute data and credential paths.

Copy batches and derived images require the source Scope’s original-download permission, including when a queued worker starts. Preview permission alone does not authorize exporting a full original or a derived image into another Scope. Version deletion checks the exact version’s legal hold and retention even when the bucket has no Object Lock configuration; unknown protection state blocks deletion.

With versioning suspended, SeaweedFS 4.48 can reject protection lookups for the literal version ID `"null"`. The console disables deletion in that case, even if the endpoint passed the conditional-delete probe.

## Configuration

[.env.example](.env.example) documents the available environment variables. The startup scripts **do not automatically load this file**.

| Variable | Purpose |
| --- | --- |
| `CONSOLE_ADMIN_USERNAME` | Administrator username; defaults to `admin` |
| `CONSOLE_ADMIN_PASSWORD` | Required startup password; initializes the account on first use |
| `CONSOLE_DATA_DIR` | SQLite database and private preview data; defaults to the project's `data/` with the startup script |
| `CONSOLE_SECRETS_FILE` | Backend credential registry path |
| `CONSOLE_ALLOWED_ORIGINS` | Comma-separated allowed browser origins |
| `CONSOLE_DEV_INSECURE_COOKIE` | `1` for local HTTP development; use `0` with HTTPS |
| `CONSOLE_CACHE_MAX_BYTES` | Private preview cache size limit |
| `CONSOLE_CACHE_TTL_SECONDS` | Private preview cache retention period |

Use absolute data and registry paths when starting processes from different directories. Never commit `secrets.json`, `.env`, database files, sessions, or generated credentials.

## How it works

```text
Browser → FastAPI API → approved SeaweedFS Admin / native / S3 endpoints
                   ↘ SQLite WAL ← standalone worker
```

The React application and API share an origin in the local setup. The backend owns upstream credentials and sessions; the browser talks to the console API. SQLite stores configuration, indexes, job state, manifests, and operation history. Source objects remain in SeaweedFS.

Built with **React, TypeScript, Vite, FastAPI, boto3, Pillow, and SQLite**. Optional module adapters use gRPC and bounded table decoders.

## Development

Dependency versions are recorded in [backend/requirements-lock.txt](backend/requirements-lock.txt) and [frontend/package-lock.json](frontend/package-lock.json).

Use `npm ci --include=dev --prefix frontend` on a build machine. TypeScript and Vite are development dependencies. The API serves the resulting `frontend/dist` assets. To run the standalone worker, use `python -m console.jobs` from `backend/`, or `python backend/run_worker.py` from the project root with the same environment.

After the first installation, you can run the frontend development server against the API on port `8000`:

```powershell
pwsh -NoProfile -File scripts/stop.ps1
$env:CONSOLE_ALLOWED_ORIGINS = 'http://127.0.0.1:5173,http://127.0.0.1:8000'
pwsh -NoProfile -File scripts/start.ps1 -Port 8000
npm run dev --prefix frontend
```

Use the same administrator password and credential environment variables as in the quick start. Open **http://127.0.0.1:5173**. Vite proxies `/api` to `http://127.0.0.1:8000`; restart the API/worker after backend changes.

### Checks

```powershell
.venv\Scripts\python.exe -m pytest backend/tests -q -p no:cacheprovider -o addopts=
.venv\Scripts\python.exe -m pytest tests/scripts -q -p no:cacheprovider -o addopts=
npm run build --prefix frontend
npm run test:i18n --prefix frontend
node scripts/verify_table_preview_ui.cjs
node scripts/verify_frontend_review_regressions.cjs
```

The frontend regression script requires a built `frontend/dist` and Chrome or Edge. It uses a fully mocked local service. Live integration scripts have real side effects; read them and confirm their target scope before running them.

[GitHub Actions CI](https://github.com/AsaZhou923/seaweedfs-console/actions/workflows/ci.yml) runs on pushes to `main`, pull requests, and manual dispatch. Ubuntu 24.04 and Windows 2025 run the backend suite, dependency checks, packaging checks, frontend build, bilingual/SSR checks, and mocked Chrome regressions. Windows additionally verifies the PowerShell startup/shutdown scripts. Python 3.12 and Node.js 24 use the committed dependency files; failed Python checks retain JUnit reports for seven days. CI does not access a real SeaweedFS deployment or require server credentials; live integration remains a separate opt-in check.

### Configure an integration environment

Supply the registry and the endpoints approved for the test instance. Management integration scripts take `--secrets-file`, `--admin-url` and `--s3-endpoint`. The read-only management smoke also takes `--sample-bucket` and an optional `--sample-prefix` for an existing fixture. The standalone S3 smoke uses `--endpoint`. Run a script with `--help` to see its options.

Use your existing backend registry, or convert an approved local credential export with `scripts/fetch_test_credentials.py --source <export.json> --s3-endpoint <approved-url>`. The converter also accepts `--source -` for standard input. Specify `--identity` for a multi-identity export and `--admin-url` to include exported Admin credentials. The generated references are `server-test` for S3 and `server-admin` for Admin. Native endpoint approvals are optional. The default output is `output/server-secrets.json`. Use `--force` to replace an existing output registry. Keep the export and registry private.

`ui_fixture.py` takes a fresh `--data-dir`, `--secrets-file` and `--s3-secret-ref`; it creates a sample bucket and a private fixture record. Pass that record to `seed_management_preview.py --fixture-file <record> --admin-secret-ref <ref>` to add the read-only connection. For a standalone S3 Tables test instance, `s3tables_test_instance.py start` requires `--ssh-host`. Status and cleanup use the host in the saved instance record.

### Live browser tests with the local e2e checkout

The source checkout's `tests/e2e/live-console.e2e.ts` browser suite consumes the built SDK and web engine from an existing `e2e` checkout; it adds no application dependencies. Set `SWC_E2E_REPO` to that checkout. The fixture helper creates one random `swc-integration-e2e-*` bucket on the endpoint approved by your registry, uploads synthetic images, and creates a fresh local Console database. Management access stays read-only.

In the first terminal, use a fresh artifact directory and an explicitly approved registry:

```powershell
$env:SWC_E2E_REPO = 'E:\Project Code\useful_repo\e2e'
$env:SWC_E2E_FIXTURE = 'output/my-e2e-run/live-fixture.json'
$env:SWC_E2E_OUTPUT = 'output/my-e2e-run/runner'
rtk proxy .venv\Scripts\python.exe scripts/e2e_live_fixture.py prepare --directory output/my-e2e-run --registry output/server-secrets.json
rtk proxy .venv\Scripts\python.exe scripts/e2e_live_fixture.py serve --directory output/my-e2e-run
```

In a second terminal, set the same three variables and run `rtk proxy node "$env:SWC_E2E_REPO\packages\e2e\dist\cli\bin.js" run --config e2e.config.ts`. Stop the fixture server with Ctrl+C before running `rtk proxy .venv\Scripts\python.exe scripts/e2e_live_fixture.py cleanup --directory output/my-e2e-run`. Cleanup touches only the bucket recorded as owned by that fixture and preserves local evidence. Passwords and saved sessions are private runtime data; do not publish the fixture directory.

### Local bundles

Build the frontend before creating a source-and-static bundle. Choose a fresh destination outside source directories and historical release directories:

```powershell
.venv\Scripts\python.exe scripts/package.py --destination output/local-build/console.zip
.venv\Scripts\python.exe scripts/verify_package.py --package output/local-build/console.zip --registry secrets.json
```

Package verification checks the archive, manifest, required files, relative documentation links, and credential values from the supplied and discovered registries. A build alone does not prove that credential bytes are absent.

If you used a UI fixture, pass its private record as an additional `--registry` to scan for the generated Console password. For example, add `--registry output/my-ui-run/ui-fixture.json` for a fixture created with `--data-dir output/my-ui-run`.

## Backup and recovery

```powershell
.venv\Scripts\python.exe scripts/backup.py backup data/console.db output/backups/console.db
.venv\Scripts\python.exe scripts/backup.py verify output/backups/console.db
.venv\Scripts\python.exe scripts/backup.py restore output/backups/console.db output/restore/console.db
```

Backup and restore destinations must be new paths. The helper uses SQLite's backup API and verifies integrity and foreign keys. Stop the API and worker before activating a restored database, then set `CONSOLE_DATA_DIR` to the restored directory and restart. Back up credentials and environment configuration separately.

Back up both signing-key files privately alongside the database if existing tokens must survive a restore. Restore them into the active data directory before starting either process, or restore the matching explicit overrides. Replacing one key and restarting the API and worker invalidates tokens signed for that purpose.

This backs up console state, not S3 objects or Filer metadata.

## Current scope

- Maintained for a single local administrator and the pinned SeaweedFS OSS baseline. Enterprise OIDC, multi-user roles, and multi-cluster HA are outside the current scope.
- Table previews are bounded samples, not complete logical queries. Lance samples require an available Worker; missing dependencies remain unknown.
- Unmeasured capacity and disconnected business references remain unknown. ETag is not a complete content hash. Automatic source-image deletion remains disabled without reference and concurrency protection.
- Large-scale workloads, arbitrary old-database upgrades, and production global-write behavior require separate validation. The full migration-audit ledger is still pending.
- The startup script binds the API to localhost. Network exposure requires separate HTTPS and origin configuration.

## Contributing

Bug reports and focused pull requests are welcome. Include the affected module, reproduction steps, your SeaweedFS version, and sanitized errors. Omit credentials, signed URLs, session data, and private object contents.

Keep changes scoped, add meaningful regression coverage for behavior changes, and update both language catalogs for owned UI text. See [AGENTS.md](AGENTS.md) for project conventions and the [management API reference](docs/management-api.md) for adapter contracts.

## License

Original project code is licensed under the [Apache License 2.0](LICENSE). See [NOTICE](NOTICE) for attribution. Third-party components retain their respective licenses, including the [vendored SeaweedFS protocol license](backend/console/vendor/SEAWEEDFS-LICENSE.txt).
