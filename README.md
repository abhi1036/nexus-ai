# Nexus AI — Backend

The production FastAPI service behind **Nexus AI**, a multi-model AI workspace that brings intelligent model routing, streamed conversations, and account-based chat history into one application.

**Live application:** https://www.nexus-ai-nv.run.place/  
**Frontend repository:** https://github.com/abhi1036/nexus-ai-frontend  
**Backend repository:** https://github.com/abhi1036/nexus-ai

## Production deployment

Nexus AI is deployed as a full-stack application:

| Component | Platform / technology |
|---|---|
| Frontend | React + Vite on Cloudflare Pages |
| Backend API | FastAPI on Oracle Cloud |
| Database | PostgreSQL |
| Model inference | NVIDIA API |
| Transactional email | Brevo HTTPS API |
| Public application URL | [www.nexus-ai-nv.run.place](https://www.nexus-ai-nv.run.place/) |

The backend serves authentication, model discovery, chat generation, conversation management, and health endpoints. The frontend communicates with it over HTTPS and receives generated responses through authenticated Server-Sent Events (SSE).

Production configuration is supplied through environment variables. Credentials and internal service addresses are intentionally not committed to this repository.

## Features

- **Intelligent model routing:** Classifies incoming tasks and selects a suitable enabled model.
- **Live web intelligence:** Detects freshness-sensitive questions, searches current web/news results through Tavily, and injects source snippets and publication dates into the selected model's context.
- **Source attribution:** Streams source titles, URLs, and publication dates to the frontend; the model is instructed to cite only retrieved URLs.
- **Multi-model execution:** Uses a model registry and provider adapters to keep inference integrations modular.
- **Fallback execution:** Uses eligible fallback models for retryable failures before response output begins.
- **Streaming responses:** Streams generated content and completion metrics through Server-Sent Events.
- **Authentication:** JWT access tokens, password hashing, token revocation, and user identity validation.
- **Email verification:** Sends account verification links through Brevo's transactional email API in production, with an SMTP fallback for local development.
- **Session management:** Persistent conversations with user ownership and access controls.
- **Rate limiting:** Per-user chat limits and authentication protections.
- **Security controls:** Request-origin validation, CORS allow-listing, trusted-proxy configuration, and restricted database roles.
- **Database migrations:** Alembic-managed schema migrations.
- **Health monitoring:** Liveness and readiness endpoints.
- **Background cleanup:** Scheduled cleanup work coordinated through database locking.
- **Model-aware context management:** Estimates prompt size, applies per-model context/output limits, and reserves room for generation and safety margins.
- **Sliding conversation window:** Sends recent turns instead of repeatedly sending the entire message history.
- **Rolling conversation summaries:** Summarizes older history in bounded batches, stores the summary on the conversation, and keeps the original messages intact.
- **Per-user usage accounting:** Records input/output tokens by user, conversation, model, and operation.
- **Token quotas:** Enforces an atomic rolling 24-hour per-user token budget, including concurrent requests and internal summarization.
- **Usage APIs:** Provides private account usage and an optional admin-only platform usage view.


## Technology stack

| Component | Technology |
|---|---|
| API framework | FastAPI |
| Language | Python 3.12 |
| Database | PostgreSQL |
| ORM | SQLAlchemy |
| Migrations | Alembic |
| Model provider | NVIDIA API |
| Live web search | Tavily Search API (optional) |
| API client | OpenAI-compatible Python SDK |
| Authentication | PyJWT |
| Password hashing | Argon2 |
| Production email | Brevo HTTPS API |
| Local email fallback | SMTP |
| Testing | Pytest, HTTPX |

## Architecture

```text
                         Browser
                            |
                     React + Vite UI
                            |
                       HTTPS / REST
                    Authenticated SSE
                            |
                      FastAPI Backend
                            |
        +-------------------+-------------------+
        |                   |                   |
   Authentication       Chat API          Sessions API
                            |
                     Task Classifier
                            |
                      Model Selector
                            |
                      Model Executor
                            |
                Provider / Fallback Layer
                            |
                       NVIDIA API
                            |
                     Streamed Response

                  PostgreSQL Database
                 /         |          \
              Users   Conversations   Messages

             Brevo HTTPS API for verification email
```

## Project structure

```text
nexus-ai/
├── alembic/
│   └── versions/
├── backend/
│   ├── api/
│   ├── core/
│   ├── database/
│   ├── models/
│   ├── providers/
│   ├── router/
│   ├── sessions/
│   ├── users/
│   ├── workers/
│   ├── main.py
│   └── start.py
├── scripts/
├── tests/
├── .env.example
├── alembic.ini
├── Dockerfile
├── compose.yaml
├── requirements.txt
└── requirements-dev.txt
```

## Local development

### Prerequisites

- Python 3.12
- PostgreSQL
- NVIDIA API key
- Brevo API key and a verified sender for transactional email testing, or SMTP credentials for the local fallback

### 1. Clone the repository

```bash
git clone https://github.com/abhi1036/nexus-ai.git
cd nexus-ai
```

### 2. Create and activate a virtual environment

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

### 3. Install dependencies

```bash
python -m pip install -r requirements-dev.txt
```

### 4. Configure environment variables

Copy the example configuration:

```powershell
Copy-Item .env.example .env
```

Configure the values for your local environment. Important variables include:

| Variable | Purpose |
|---|---|
| `NVIDIA_API_KEY` | Authenticates requests to NVIDIA's model API |
| `DATABASE_URL` | Application PostgreSQL connection |
| `DB_ADMIN_URL` | Restricted administrative connection used for provisioning where configured |
| `DB_MIGRATION_URL` | Dedicated Alembic migration connection |
| `JWT_SECRET_KEY` | Secret used to sign access tokens |
| `BREVO_API_KEY` | Production transactional email API key |
| `TAVILY_API_KEY` | Optional live web search API key for current/news queries |
| `BREVO_SENDER_EMAIL` | Verified sender address in Brevo |
| `FRONTEND_URL` | Base URL used in email verification links |
| `USER_DAILY_TOKEN_LIMIT` | Rolling 24-hour per-user token budget (default: 500,000) |
| `ADMIN_EMAILS` | Optional comma-separated allow-list for platform-wide usage access |
| `MODEL_PRICING_JSON` | Optional USD-per-million-token rates by internal model ID; estimates remain blank when unset |

| `CORS_ORIGINS` | Comma-separated, exact frontend origins |

For the production application, the frontend origin is:

```text
https://www.nexus-ai-nv.run.place
```

Use local origins such as `http://localhost:5173` for local development. Never commit `.env` or expose real credentials.

### 5. Start the backend

```bash
python -m backend.start
```

The launcher performs the configured database startup and migration steps before starting the API.

Local API address:

```text
http://127.0.0.1:8000
```

Interactive API documentation:

```text
http://127.0.0.1:8000/docs
```

## Health endpoints

| Endpoint | Description |
|---|---|
| `GET /` | Application information |
| `GET /health` | Basic health check |
| `GET /health/live` | Liveness check |
| `GET /health/ready` | Database and migration readiness |

## Database migrations

Apply migrations manually when needed:

```bash
python -m alembic upgrade head
```

Migration scripts are maintained in `alembic/versions/`.

## Testing

Run the automated backend test suite:

```bash
python -m pytest -q
```

The tests cover API behavior, authentication, database services, model routing, provider execution, fallback behavior, configuration validation, and rate limiting.

## Frontend integration

The companion frontend is maintained in [nexus-ai-frontend](https://github.com/abhi1036/nexus-ai-frontend).

For freshness-sensitive questions (for example, latest news, current developments, or today's updates), the backend can perform a Tavily search before model execution. The search service uses a short-lived cache, limits the number and size of returned snippets, validates source URLs, and keeps the provider key server-side. If Tavily is not configured or unavailable, the model is instructed not to pretend that it searched or verified current facts.

### Context, usage, and quotas

- Model context capacities are defined in the model registry and are applied independently per request.
- Token estimates are used to assemble context; provider-reported prompt/completion token counts are stored when available.
- Older turns are summarized only when the conversation no longer fits the selected model's budget. Summaries are stored separately; original messages are not deleted.
- Each account has a configurable rolling 24-hour token allowance. The default is 500,000 tokens per user.
- `GET /api/usage/me` returns the authenticated user's usage. `GET /api/usage/admin` returns platform totals and per-user usage only when the signed-in email is in `ADMIN_EMAILS`.
- USD estimates are optional and require explicit rates in `MODEL_PRICING_JSON`; the application does not invent provider prices.

The frontend uses the backend for:

- Account registration, login, and email verification.
- Current-user and model discovery endpoints.
- Conversation creation, search, retrieval, renaming, and deletion.
- Authenticated chat generation with streamed SSE responses.

The frontend's `VITE_API_BASE_URL` must point to the public HTTPS API endpoint. The backend's `FRONTEND_URL` controls verification-link destinations, and `CORS_ORIGINS` must include the exact production frontend origin.

## Security notes

- Keep NVIDIA, Brevo, JWT, and database credentials on the backend.
- Use separate database roles for application access and migrations.
- Use a strong, randomly generated JWT secret.
- Restrict CORS to known frontend origins; do not use wildcard origins with authenticated requests.
- Configure trusted proxy addresses only for infrastructure you control.
- Use HTTPS for production API and streaming traffic.
- Never commit `.env`, database dumps, or provider credentials.

## License

No license has been selected for this repository yet.
