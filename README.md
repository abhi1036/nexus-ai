# Nexus AI — Backend

The backend powering Nexus AI, a multi-model intelligent AI platform.

Built with FastAPI, PostgreSQL, SQLAlchemy, Alembic, and NVIDIA's API.

## Features

- **Multi-model routing:** Classifies requests and selects suitable models.
- **Fallback execution:** Handles provider failures through configured fallback chains.
- **Streaming responses:** Streams generated responses using Server-Sent Events (SSE).
- **Authentication:** JWT-based authentication and password hashing.
- **Email verification:** Account verification using Gmail SMTP.
- **Session management:** Persistent conversations with user ownership controls.
- **Security:** Token revocation, login rate limiting, IP rate limiting, and request-origin validation.
- **Database provisioning:** Creates the application database and applies migrations automatically.
- **Health monitoring:** Liveness and database readiness endpoints.
- **Background cleanup:** Handles scheduled cleanup tasks during application runtime.

## Technology Stack

| Component | Technology |
|---|---|
| API framework | FastAPI |
| Language | Python 3.12 |
| Database | PostgreSQL |
| ORM | SQLAlchemy |
| Migrations | Alembic |
| Model provider | NVIDIA API |
| API client | OpenAI-compatible Python SDK |
| Authentication | PyJWT |
| Password hashing | Argon2 |
| Email | Gmail SMTP |
| Testing | Pytest, HTTPX |

## Architecture

```text
                Frontend
                   |
                   v
             FastAPI Backend
                   |
          +--------+--------+
          |        |        |
          v        v        v
        Auth     Chat    Sessions
                   |
                   v
             Request Router
                   |
             Task Classifier
                   |
             Model Selector
                   |
             Model Executor
                   |
          +--------+--------+
          |        |        |
          v        v        v
        Model A  Model B  Model C
                   |
             Fallback Handler
                   |
                   v
             Streaming Response
                   |
                   v
                Frontend


             PostgreSQL Database
                   |
        +----------+-----------+
        |          |           |
        v          v           v
      Users   Conversations  Messages

Project Structure
nexus-ai/
|
|-- alembic/
|   |-- versions/
|   |-- env.py
|   `-- script.py.mako
|
|-- backend/
|   |-- api/
|   |-- core/
|   |-- database/
|   |-- models/
|   |-- providers/
|   |-- router/
|   |-- sessions/
|   |-- users/
|   |-- workers/
|   |-- main.py
|   `-- start.py
|
|-- scripts/
|-- tests/
|-- .env.example
|-- .gitignore
|-- alembic.ini
|-- pytest.ini
|-- requirements.txt
|-- requirements-dev.txt
`-- start.txt


Prerequisites
- Python 3.12
- PostgreSQL
- NVIDIA API key
- Gmail account with an App Password (for email verification)
Installation
Clone the repository:
git clone <BACKEND_REPOSITORY_URL>
cd nexus-ai


Create and activate a virtual environment:
python -m venv .venv


Windows PowerShell:
.\.venv\Scripts\Activate.ps1


Install dependencies:
python -m pip install -r requirements-dev.txt


Environment Configuration
Create your local environment file:
Copy-Item .env.example .env


Configure the variables in .env.
Required configuration
Variable    Purpose
NVIDIA_API_KEY    NVIDIA API authentication
DATABASE_URL    Application PostgreSQL connection
DB_ADMIN_URL    PostgreSQL administrative connection for provisioning
JWT_SECRET_KEY    JWT signing secret, minimum 32 bytes
SMTP_USERNAME    Gmail SMTP username
SMTP_PASSWORD    Gmail App Password
Important configuration
- DATABASE_URL must use the postgresql+psycopg:// driver.
- DB_ADMIN_URL should connect to a PostgreSQL maintenance database such as postgres.
- The administrative database user needs permission to create databases and acquire advisory locks.
- The application database user needs the permissions required by the migrations.
- FRONTEND_URL controls the email verification link destination.
- TRUSTED_PROXY_IPS accepts comma-separated IP addresses. CIDR ranges are not currently supported.
- Never commit .env or expose API credentials.
Refer to .env.example for the complete configuration list and defaults.
Running the Backend
Start the application:
python -m backend.start


The launcher provisions the database, applies migrations, and starts the API.

The default local address is:
http://127.0.0.1:8000


Interactive API documentation:
http://127.0.0.1:8000/docs


Health Endpoints
Endpoint    Description
GET /    Application information
GET /health    Basic health check
GET /health/live    Liveness check
GET /health/ready    Database and migration readiness
Database Migrations
Database migrations are applied automatically by the startup launcher.

To apply migrations manually:
python -m alembic upgrade head


Migration scripts are maintained in alembic/versions/.
Testing
Run the automated test suite:
python -m pytest -q


The project uses:
- Pytest for automated testing.
- HTTPX for API integration testing.
Frontend Integration
The backend exposes API routes under /api.

The frontend communicates with the backend for authentication, model information, chat generation, and conversation management.

Chat generation uses streaming responses.

The current local CORS configuration allows:
http://localhost:5173


Before deploying the frontend and backend publicly, configure CORS to allow the actual frontend origin.
Security Notes
- Keep API keys and credentials in environment variables.
- Use a strong randomly generated JWT secret.
- Use Gmail App Passwords rather than normal account passwords.
- Keep administrative database credentials restricted.
- Configure trusted proxies only when operating behind a trusted reverse proxy.
- Use HTTPS and appropriate production security settings when deploying.
Project Status
This project is under active development.

The automated backend test suite currently passes:

136 tests passed.
License
No license has been selected for this repository yet.
