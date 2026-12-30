# AITF skill review

A web application that finds which AI skills employers want, compares them with what CEDC courses teach, and turns the gaps into specializations, teaching content and scheduled delivery, with a person approving every step.

It is a modular monolith: a React + TypeScript faculty workspace, a Django REST API under `/api/v2`, Django admin for admins, a Celery worker, PostgreSQL with pgvector, Redis and MinIO, all in Docker Compose. Design decisions are recorded in [docs/decisions.md](docs/decisions.md).

## Prerequisites

- Docker with Compose v2.17 or later
- [uv](https://docs.astral.sh/uv/) (it installs Python 3.12 for the backend)
- Node.js 22 LTS and npm

Compose pulls pinned images: `pgvector/pgvector:pg16`, `redis:7`, a digest-pinned Chainguard MinIO, `python:3.12-slim` for `api` and `worker`, and for `web` `node:22.23.5-alpine3.24` (build stage only) and `nginx:1.30.8-alpine3.24`.

## Set up

Copy the example environment file:

```sh
cp .env.example .env
```

`.env.example` holds placeholders only. Replace every `change-me-...` value with your own. To sign in locally, set `AITF_DEV_PASSWORD` to a password of your choice: with `DEBUG=true`, start-up gives every user in `config/users.yaml` that password. Without it, config users cannot sign in. Never commit `.env`.

## Start

```sh
docker compose up -d --build
```

This starts six services:

| Service | What it does | Address |
| --- | --- | --- |
| `web` | nginx serving the faculty workspace and Django's static files at `/static/`, and proxying `/api` and `/admin` to `api` | http://localhost:8080 |
| `api` | Django API and admin under gunicorn; on every start it migrates, loads `config/`, creates the file-store bucket if missing and collects static files for `web` | http://localhost:8000 (direct, for development only; admin pages there are unstyled) |
| `worker` | Celery worker for background jobs, 3 at a time, with the scheduler built in | |
| `db` | PostgreSQL 16 with pgvector | localhost:5432 |
| `redis` | Celery broker (DB 0) and cache (DB 1) | localhost:6379 |
| `minio` | S3-compatible file store | localhost:9000, console on 9001 |

The AI model runs in [Ollama](https://ollama.com) on the host, not in Compose, so it can use the host's GPU. `api` and `worker` reach it as `http://ollama.internal:11434`, the address in `config/ai.yaml`. Install Ollama and pull the models that file names.

On a Linux server, Ollama must listen on the Docker bridge address, not on a public interface.

The smaller local models run inside `worker`, on the CPU: GLiNER2 for skill phrases, Kokoro for narration and Whisper `small.en` for captions. Only the `worker` image has them, with FFmpeg and fonts; the `api` image has none. Each model run is a short-lived child process, one at a time, so its memory is freed when it ends. The worker never downloads a model while it runs. Download the pinned versions once into the `models_data` volume:

```sh
docker compose run --rm worker python manage.py models_fetch
```

It is safe to run again: files already in the volume are kept. Until it has run, a model step fails with an error that names this command.

Check that it works:

```sh
curl -fsS localhost:8080/api/v2/health
docker compose exec api python manage.py files_smoke
docker compose exec api python manage.py jobs_smoke
```

The API reads departments, users and AI settings from `config/` at every start. Loading is idempotent, so restarting `api` changes nothing. To apply a config change, edit the file and run `docker compose restart api`.

Stop the stack with `docker compose down`. Adding `-v` also deletes the database, the file store and the downloaded models.

## Sign in

Open http://localhost:8080 and sign in with a user from `config/users.yaml` and your `AITF_DEV_PASSWORD`:

| User | Sees |
| --- | --- |
| `admin` | all departments; after signing in, can also use Django admin at http://localhost:8080/admin/ |
| `faculty-cs` | Computer Science |
| `faculty-me` | Mechanical Engineering |
| `faculty-multi` | Computer Science and Mechanical Engineering |

### Manual check

1. Sign in as `faculty-cs`.
2. Open **Settings**. The page shows the Computer Science weights with no department selector, and http://localhost:8080/api/v2/departments lists only CS.
3. Change two weights so the four still sum to 1.0 (for example demand 0.3 and gap 0.4), then select **Save**. The page says "Settings saved."
4. Open http://localhost:8080/api/v2/history in the same browser. It lists one change event for the CS settings, with the before and after values of the changed weights.

## Run tests

Backend (needs `db` and `redis`: `docker compose up -d db redis`):

```sh
cd backend
uv run ruff check . && uv run ruff format --check . && uv run pytest
```

The tests use their own placeholder settings, so unset `DEBUG` and `SECRET_KEY` in your shell first if you set them. Tests never call MinIO, the AI model or a job source.

Frontend:

```sh
cd frontend
npm ci && npm run typecheck && npm run lint && npm test -- --run && npm run build
```

For frontend work with hot reload, run `npm run dev` in `frontend/`. Vite proxies `/api` and `/admin` to the API on port 8000.

CI runs the same commands on every push and pull request.

## Layout

```
backend/            Django project (aitf/) and one app per module (modules/<name>/)
frontend/           React + TypeScript faculty workspace, its Dockerfile and nginx config
config/             departments, users and AI settings, loaded at start-up
docs/decisions.md   decision records
```

Each module owns its tables. Other modules use only its `services.py`, and a test fails on any other cross-module import.
