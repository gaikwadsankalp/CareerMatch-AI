# Local production deployment

The production rehearsal serves the static same-origin workspace and FastAPI on loopback. PostgreSQL is available to the app on the Compose network and keeps data in a project-specific named volume. A second named volume stores the pinned MiniLM files for offline use. No cloud resources or external AI inference are configured.

## Prerequisites and configuration

Install Docker Desktop with Linux containers and Compose v2. Keep the development credentials and data volume separate. Generate a fresh local password and save it in the ignored .env.production file:

    $dbPassword = [Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(32))
    $localConfig = "DEMO_DB_PASSWORD=$dbPassword" + [char]10 + "DEMO_PORT=8092" + [char]10
    [IO.File]::WriteAllText(".env.production", $localConfig, [Text.Encoding]::ASCII)
    Remove-Variable dbPassword, localConfig

The Compose project name scopes both persistent volumes. The port is bound to 127.0.0.1. The app and database have health checks. The database starts before the app, and the app runs Alembic before Uvicorn. Startup fails if required migrations fail. PostgreSQL storage persists across container restarts.

## Initialize the synthetic demonstration

Build and start the dedicated project:

    docker compose --project-name careermatch-demo --env-file .env.production -f compose.production.yml up -d --build --wait

The runtime image pins all installed Python packages. It copies application code, migrations, the fictional fixture seed and sanitized evaluation aggregates. Its build context is restricted by Dockerfile.production.dockerignore. It runs as UID 10001. It does not contain the historical dataset, C3 review packets, tests, credentials or the C10 runner.

The image includes the pinned local embedding implementation. Initialize its isolated named model volume from a model snapshot provisioned locally in the development cache. This transfers no job corpus:

    docker compose --project-name careermatch-demo --env-file .env.production -f compose.production.yml run --rm --no-deps --user 0:0 -v ./data/hf-cache:/source:ro app sh -ec "mkdir -p /cache/hub && cp -a /source/hub/models--sentence-transformers--all-MiniLM-L6-v2 /cache/hub/"

Now import and embed the eight original fictional C8 postings:

    docker compose --project-name careermatch-demo --env-file .env.production -f compose.production.yml run --rm --no-deps app python -m scripts.seed_demo

The idempotent seed command validates that it is connected to the dedicated empty synthetic database. A repeat import verifies the fixture content hashes and skips unchanged records. It never targets the canonical development database.

Check the local page at http://127.0.0.1:8092/. It supports anonymous retrieval, identity provisioning, preferences, personalized ranking, source evidence, owner-scoped feedback and sanitized evaluation results. Public live model inference remains disabled. Live chat reports the established provider authorization response.

The local API port, image size and observed memory use are recorded in release-verification.md. They are local measurements, not capacity guarantees.

## Persistence and shutdown

To recreate containers while preserving demo state, use the same Compose project without the volume flag:

    docker compose --project-name careermatch-demo --env-file .env.production -f compose.production.yml down
    docker compose --project-name careermatch-demo --env-file .env.production -f compose.production.yml up -d

To fully remove the local demo only after the records are no longer needed, verify the project label first:

    docker volume ls --filter label=com.docker.compose.project=careermatch-demo
    docker compose --project-name careermatch-demo --env-file .env.production -f compose.production.yml down --volumes

Then remove only its local password file. Never use the demo project name for the development stack.

## Future single-VM HTTPS deployment

Public deployment is postponed. A future small-VM setup would place a managed HTTPS reverse proxy in front of the app, restrict PostgreSQL to a private interface, and use separately provisioned least-privilege migration and application roles. It would inject distinct database secrets through the host's secret facility, protect persistent database and model volumes with encrypted backups, and include a tested restore path. Firewall rules would allow only HTTPS from intended users and operational access from a restricted administrator network. Rate limits, health checks, resource limits, log retention, alert thresholds and the model cache would be reviewed before launch. The web app would continue to deny public LLM calls until the owner authorizes a provider and data scope.

No cloud provider, public endpoint, capacity target or spending commitment has been selected. External HTTPS access, production backups and restore tests have not been verified.
