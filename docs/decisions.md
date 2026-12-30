# Decision records

Each record gives the choice, the reason, the alternatives rejected and its status. Status is one of: **Proposed** (in use, open to change), **Decided**, **Answered** (a question the team settled) or **Team to confirm**. A later record replaces an earlier one; it does not edit it.

## 1. Architecture style: modular monolith

- **Status:** Proposed
- **Choice:** One Django application with one database, split into modules: four stages (`skills`, `specializations`, `content`, `delivery`) and shared modules (`identity`, `departments`, `ingest`, `syllabi`, `history`, `exports`, `jobs`, `ai`, `files`). Each module owns its tables. One stage never edits another stage's items; an upstream change records an event, and the downstream module turns it into a flag for a person.
- **Reason:** One deploy, one database and simple transactions, which one person can run. Any stage can be split out later if it ever needs to be.
- **Alternatives rejected:** A service per stage (network calls, several databases and much more to run, with no scaling need). Scripts plus a simple app (no real roles, versions or concurrent editing).

## 2. Tech stack: Django + React, PostgreSQL

- **Status:** Decided
- **Choice:** React + TypeScript faculty workspace; Django + Django REST Framework API; Django admin for admins; PostgreSQL 16 with pgvector; Docker Compose with web, API, worker, Redis, PostgreSQL and MinIO. The `web` service builds the workspace with Node 22 LTS (`node:22.23.5-alpine3.24`) and serves it with nginx (`nginx:1.30.8-alpine3.24`), which also proxies the API and admin, so the browser sees one origin.
- **Reason:** Django's users, groups, admin and SSO plugins cover department access and long-term maintenance by university IT. pgvector keeps similarity search in the one database.
- **Alternatives rejected:** FastAPI with SQLAlchemy (sign-in, admin and permissions built by hand). Full-stack TypeScript with a separate Python worker (two back ends on one database). A low-code tool (weak for rich editing, versions and fine-grained roles). A separate vector database (more to run for little data).

## 3. Job runner: Celery + Redis

- **Status:** Decided
- **Choice:** Every slow job (data runs, AI drafting, video rendering, exports) runs in a Celery worker with Redis as the broker. The `jobs` module keeps one row per job with progress, a cancel flag and an idempotency key. Tasks are published only after the row commits, run with `acks_late` and `task_reject_on_worker_lost`, and hold a PostgreSQL advisory lock on the job id so a redelivered message never runs the body twice at once. A job never runs inside a web request.
- **Reason:** A well-known, documented runner that handles long jobs, retries and many workers.
- **Alternatives rejected:** A PostgreSQL-backed queue such as Procrastinate (no extra server, but less common, which matters for handover). System cron (no progress, cancel or visibility in the app).

## 4. Hosting: one university server, cloud-capable

- **Status:** Answered
- **Choice:** One university server running the Docker Compose stack. Everything is in containers, so the stack can move to a cloud machine later.
- **Reason:** Under 50 users and under 10 at once need one machine. No approval is needed during development.
- **Alternatives rejected:** Cloud hosting from the start (no budget during development).

## 5. API v2 replaces the v1 gap API

- **Status:** Proposed
- **Choice:** A new API under `/api/v2`, scoped by department. It keeps v1's conventions: JSON; paged lists (`?page=`, 50 per page by default); errors shaped `{"error": {"code", "message", "details"}}`; writes send the `version` the user last saw, and a stale version gets 409 with the current item; 403 outside the user's departments and 404 for another department's item on a detail route.
- **Reason:** Version checks stop two reviewers overwriting each other silently, and the conventions already work.
- **Alternatives rejected:** Extending the v1 gap endpoints (built for one stage and one department).

## 6. Priority score formula and weights

- **Status:** Team to confirm
- **Choice:** Four parts (demand, growth, gap, expert), with weights set per department in its settings. The weights are numbers from 0 to 1 that sum to 1.0. The defaults (demand 0.4, growth 0.2, gap 0.3, expert 0.1) are placeholders. Growth keeps the earlier pipeline's two-window method and shows a confidence label beside the score.
- **Reason:** Each department tunes what matters to it, and every settings change goes into the change log.
- **Alternatives rejected:** A six-part score with a statistical trend test (harder to explain to faculty).

## 7. AI connector and data allowlist

- **Status:** Decided
- **Choice:** Only the `ai` module calls a model. `config/ai.yaml` names a provider, model and base URL for each stage (skills, specializations, content, video), and only hosts in its `allowed_hosts` list are accepted. Qwen3 8B through Ollama is the development model. Internal models only: no outside AI services. The connector itself, with an allowlist of the fields that may be sent and a log of what was sent, comes with Stage 3. Delivery uses rules only. An API key, when one is needed, comes from an environment variable named in the file, never from the file itself.
- **Reason:** The model is set and swapped in one place, and nothing leaves the university.
- **Alternatives rejected:** Calling a vendor from each stage. Outside AI services.

## 8. Versioning and approval locking

- **Status:** Proposed
- **Choice:** Every editable item has an integer `version`. The owning module's service locks its row, compares the version, applies the change, bumps the version and records the change in `history` in the same transaction. Approved content versions are read-only, and an edit makes a new version. Runs are immutable snapshots.
- **Reason:** No silent overwrites, and every number and draft can be traced to its inputs.
- **Alternatives rejected:** Last write wins. Editing approved content in place.

## 9. File storage: S3-compatible storage behind one module

- **Status:** Decided
- **Choice:** MinIO in Compose (S3 in the cloud later), reached only through `files.services` (`put`, `open`, `url`, `delete`). Tests use the local file system. On every API start, the files module creates the configured bucket if it is missing; it waits briefly while the store starts, then fails start-up with a clear error. It writes no rows.
- **Rule:** `put` and `delete` run in their own durable transaction. No module may call them inside its own `transaction.atomic`, and `ATOMIC_REQUESTS` stays off. Store the file first, then write the module's own row.
- **Known limits, accepted for now:** a failed commit right after a replacement write can leave new bytes under the old row; external corruption that keeps the same size is not detected; a concurrent `put` during the commit window of a `delete` can lose its blob. Before production: versioned blob names, or a checksum check on the no-op path.
- **Reason:** Files move between a server and the cloud by configuration alone.
- **Alternatives rejected:** A local folder (does not move to the cloud). Files in the database (bloats backups).

## 10. Departments as a unit tree

- **Status:** Decided
- **Choice:** `departments.Unit` stores units with a kind (campus, college, department) and a parent. The default tree is CU Denver, then CEDC, then five departments (CS, ME, EE, Civil, BioE). Every department-owned item points at a department unit. The tree comes from `config/departments.yaml` and is read-only in the app. A unit removed from the file becomes inactive, never deleted. The project uses only the word "department".
- **Reason:** The number of departments can change, and the tree leaves room for a campus-wide version.
- **Alternatives rejected:** A flat department list (no room to grow). Editing departments in the app (config is the single source).

## 11. Session sign-in with CSRF

- **Status:** Decided
- **Choice:** Django sessions with CSRF protection. The workspace is served from the same origin as the API through nginx, and it calls `GET /api/v2/auth/csrf` before its first write. The login view enforces CSRF explicitly, because DRF does not check it for anonymous requests. Users come from `config/users.yaml` during development; CU Denver SSO later plugs into the same `identity` module. Roles are the groups Faculty and Admin. Every list and action is filtered by the user's departments; admins see all.
- **Reason:** Cookies that scripts cannot read, built-in CSRF protection, and Django's sign-in and admin with no extra service.
- **Alternatives rejected:** Tokens stored in the browser (readable by scripts). JWT (revocation and refresh built by hand).
- **Follow-up:** DRF's plain session authentication answers 403 to a signed-out request, while `/auth/me` answers 401. Several modules each define a small subclass to answer 401. Later, set one project default in `DEFAULT_AUTHENTICATION_CLASSES` and remove the copies.

## 12. Module boundary rule

- **Status:** Decided
- **Choice:** Code in `modules/<a>/` may import from `modules/<b>/` only `modules.<b>.services` (and `modules.<b>.models` only for a foreign-key target in `models.py`). A test walks every Python file and fails on any other cross-module import. `history` receives plain dictionaries and never reads another module's tables.
- **Reason:** Keeps the modules from blurring together, so a stage can be split out later.
- **Alternatives rejected:** Convention only (boundaries erode without a check). Separate packages per module (more tooling for one developer).

## 13. uv for Python

- **Status:** Decided
- **Choice:** uv manages Python 3.12, the dependencies and the lock file (`backend/uv.lock`), locally, in CI and in the image.
- **Reason:** One fast tool that installs the right Python and reproduces the same versions everywhere.
- **Alternatives rejected:** pip with requirements files (no lock of the full tree). Poetry (slower, and it does not install Python).

## 14. Login throttle behind the project's proxy

- **Status:** Decided
- **Choice:** Login is limited per client address (100 a minute) and per username (5 a minute). The `web` nginx is the only proxy in front of the API. It replaces `X-Forwarded-For` with the address it saw, and the API trusts exactly one proxy (`NUM_PROXIES = 1`), so each client has its own budget. The throttle counts in the Django cache, on its own Redis database (DB 1), apart from the Celery broker (DB 0). Tests use an in-memory cache.
- **Reason:** Without this, every client behind nginx shares one address budget, and throttle keys mix with broker data.
- **Known limit:** port 8000 is published on localhost for development and bypasses nginx, so a local caller there can choose its forwarded address. The per-username limit still applies. Do not publish port 8000 on a shared host.
- **If a load balancer or TLS terminator is added in front of nginx:** configure nginx's real-IP module (`set_real_ip_from`, `real_ip_header`) for it, so `$remote_addr` stays the client's address. Do not raise `NUM_PROXIES` instead.
- **Alternatives rejected:** Keying on the connection address (the proxy's, so all clients share it). Trusting the left-most forwarded address (clients can forge it).

## 15. AI connector lands in Prototypes; embeddings model

- **Status:** Decided
- **Choice:** The AI connector, data allowlist and log of what was sent now land in milestone 2 (Prototypes), replacing that part of record 7's Stage 3 timing. Embeddings use `nomic-embed-text` through Ollama. Trusted prompt files supply instructions and output schemas; callers supply only allowlisted fields. Requests are logged and committed before sending.
- **Reason:** The prototypes need the same controlled model boundary that the later stages will reuse.
- **Alternatives rejected:** Waiting until Stage 3 for the connector. Calling models directly from prototype drivers. A separate external embedding service.

## 16. Syllabus parsing

- **Status:** Decided
- **Choice:** Parse PDFs with pdfplumber and Word `.docx` files with python-docx; use the standard library for `.odt`. Detect legacy `.doc` files and scanned PDFs and return them to the uploader. No OCR or LibreOffice conversion for now.
- **Reason:** Small, local parsers cover the supported formats and make unsupported files explicit for the uploader.
- **Alternatives rejected:** Docling, LibreOffice conversion and Tesseract OCR.

## 17. Stage 1 run pipeline

- **Status:** Decided
- **Choice:** `ingest` owns runs, postings and `POST /runs`, which queues the `skills.run` job. `skills` collects through `ingest`, tags known skills in each posting and scores them. A run's sources are `{"greenhouse": [...], "lever": [...], "hn": true}`, checked when the run starts. Collection resumes per source, and a failing source does not stop the others. A run copies its department's active and watch skills when it first runs, reuses that copy on retry, and never changes it. Tags, scores, run success and job success commit in one transaction. Postings, tags and scores are not logged row by row; the run's `finish` event holds the counts. Skill definitions come from `core.yaml` plus `<department code>.yaml`, a draft starter list until each department supplies its own.
- **Reason:** A retry or a mid-run edit to a skill cannot change which skills a run scores, and a run is never left half written. Per-row logging of machine-written, immutable rows would add volume without information.
- **Alternatives rejected:** Reading the live skill list on every retry. Committing tags and scores before the run is marked succeeded. Logging every posting, tag and score.

## 18. One HTTP base for the API

- **Status:** Decided
- **Choice:** `aitf/api.py` holds what every module's API shares: the session authentication that answers 401 to a signed-out request, the error envelope, the department parameter (400 when missing, 403 outside the user's departments), the 50-per-page paginator, and the 409 response with `current` for a stale version. Modules use it instead of their own copies. This settles record 11's follow-up.
- **Reason:** One place for behavior every screen depends on, so modules cannot drift apart.
- **Alternatives rejected:** A project default in `DEFAULT_AUTHENTICATION_CLASSES` only (it covers authentication, not the envelope, the department check or the 409). Keeping the copies.

## 19. Events become flags through receipts

- **Status:** Decided
- **Choice:** A downstream module reads upstream events with `history.pending_events(consumer, types)`, which returns every event that consumer has no receipt for, oldest first. In one transaction it stores a receipt (`mark_handled`) and raises its flags (`raise_flag`, one flag per item and event). Each consumer has its own receipts, so two consumers each see every event. Jobs started by a beat task or another job use `jobs.enqueue_system`, which has the same idempotency rule as `enqueue` but records no user; request handlers never call it.
- **Reason:** Event ids are assigned before commit, so they can commit out of order. A cursor on the highest id handled would skip an event that commits after a later one; receipts never skip.
- **Alternatives rejected:** An id cursor per consumer (skips events committed out of order). Upstream modules writing flags on downstream items (crosses module boundaries).

## 20. Serving the stack

- **Status:** Decided
- **Choice:** The `api` service runs gunicorn (3 workers, 60 s timeout) and collects static files into a volume that the `web` nginx serves at `/static/`, so Django admin is styled with `DEBUG=false`. nginx accepts request bodies up to 26 MB on the syllabus upload route only. The worker runs Celery with 3 processes. Ollama runs on the host: `api` and `worker` map the name `ollama.internal` to the host gateway, and `config/ai.yaml` uses `http://ollama.internal:11434`, so no extra service is needed and the host's GPU is used. Ollama bound to loopback refuses other host names, such as a plain `ollama`, with 403; it accepts `.internal` names. The image includes Pango and DejaVu fonts for WeasyPrint.
- **Reason:** Django's development server is not meant for production, and it does not serve static files with `DEBUG=false`. A model inside Docker on a Mac cannot use the GPU.
- **Alternatives rejected:** WhiteNoise (one more dependency where nginx already serves files). An Ollama container (no GPU on a Mac).

## Follow-ups

- **Job stuck after a lost lock:** when a job loses its database connection, it tries its advisory lock on a new connection and, if free, marks itself failed so a person can re-run it. The worker-startup sweep and manual command keep a 2 h cutoff. A periodic sweep runs every 5 min with a 5 min cutoff, failing only `running` jobs with free advisory locks. Celery beat is embedded in the worker, with its schedule stored at `/tmp/celerybeat-schedule`, so no extra service is needed. After a whole-worker loss, the job is marked failed if a worker with beat sweeps before the roughly 1 h redelivery takes the lock; if redelivery takes the lock first, the job is retried. Recovery within about 10 min depends on a running worker with beat and a free worker slot; nothing sweeps while the whole worker is down or all slots are busy. There is an accepted race when only a child process dies: redelivery takes about 0.4 s, and a sweep in that gap can fail a job older than 5 min, requiring a person to re-run it. Concurrent sweeps are safe, but move beat to its own service if workers are scaled to avoid duplicate schedules.
