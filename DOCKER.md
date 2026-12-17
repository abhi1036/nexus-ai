# Nexus AI backend — local Docker setup

This Compose project runs the backend API and PostgreSQL. The frontend remains in its own repository and can run with Vite or as a separate NGINX container.

## Requirements

- Docker Desktop with the Linux container engine enabled on Windows.
- Docker Compose v2 (`docker compose`).
- An NVIDIA API key for model requests.

## Configure local environment

From the backend repository root:

```powershell
Copy-Item docker.env.example docker.env
notepad docker.env
```

Replace `NVIDIA_API_KEY` with a valid key. Generate fresh URL-safe PostgreSQL and JWT secrets. The sample values are only for local development. Keep `POSTGRES_PASSWORD` URL-safe (hex is ideal) because the Compose file embeds it in SQLAlchemy connection URLs.

PowerShell example to generate a 48-character hex secret:

```powershell
$generator = [System.Security.Cryptography.RandomNumberGenerator]::Create()
$bytes = New-Object byte[] 24
$generator.GetBytes($bytes)
$secret = -join ($bytes | ForEach-Object { $_.ToString('x2') })
$generator.Dispose()
$secret
```

Generate separate values for `POSTGRES_PASSWORD` and `JWT_SECRET_KEY`.

## Validate and start the backend stack

```powershell
docker compose --env-file docker.env config
docker compose --env-file docker.env up --build -d
docker compose --env-file docker.env ps
docker compose --env-file docker.env logs -f api
```

The API waits for PostgreSQL to pass its health check. The backend startup launcher then provisions the local development database and applies Alembic migrations before starting Uvicorn.

Check:

- API liveness: <http://127.0.0.1:8000/health/live>
- API readiness: <http://127.0.0.1:8000/health/ready>
- API documentation: <http://127.0.0.1:8000/docs>
- PostgreSQL host port: `127.0.0.1:5433`

The Compose stack deliberately uses `APP_ENV=development` and one local PostgreSQL account for the API, migration, and provisioning paths. It does not simulate the production three-role setup; that was verified separately with the disposable login-role and provisioning integration tests. Do not use this Compose environment as a production deployment configuration.

## Run the frontend from its separate repository

In a second PowerShell terminal, open the frontend repository:

```powershell
Copy-Item .env.example .env
```

Set the frontend `.env` value to:

```dotenv
VITE_API_BASE_URL=http://localhost:8000
```

Then:

```powershell
npm ci
npm run lint
npm run build
npm run dev
```

Open the Vite URL (usually <http://localhost:5173>). The backend Compose configuration already allows the local Vite origin.

## Optional: build the frontend container

From the frontend repository root:

```powershell
docker build --build-arg VITE_API_BASE_URL=http://localhost:8000 -t nexus-ai-frontend .
docker run --rm -d --name nexus-ai-frontend -p 127.0.0.1:8080:8080 nexus-ai-frontend
```

Open <http://localhost:8080>. The backend CORS default also allows this origin.

The Vite API URL is embedded into the frontend build. Rebuild the image whenever the API base URL changes.

## Stop and preserve data

```powershell
docker compose --env-file docker.env down
```

This stops and removes containers but preserves the named PostgreSQL volume. **Do not add `-v` unless you intentionally want to delete the local Docker database.**

## Security and production notes

- `docker.env` is a local secret file; do not commit it or paste its contents into chat.
- The Docker build excludes `.env`, virtual environments, tests, uploads, test images, backups, and database dump files.
- The API image runs as a non-root user. Compose drops Linux capabilities and enables `no-new-privileges`.
- The PostgreSQL port and API port are bound to loopback for local use.
- This Compose file is for development verification only. Production must use managed PostgreSQL, distinct admin/migration/API credentials, HTTPS, production CORS origins, a secret manager, and a managed scheduled cleanup job. Do not deploy the local Compose credentials.
