# Coding Challenge API — Documentation

Django 6 + Django REST Framework backend for a coding-challenge application flow.

1. An applicant **registers** with the email they used in step 1 of the application. That email must already exist as a **HubSpot contact**. They are then randomly assigned 3 challenges from a pool (9 are seeded).
2. They **edit and save** Python solutions, and **run** them. Execution happens remotely on [Judge0](https://judge0.com) via RapidAPI.
3. Once all 3 challenges pass, they **submit** the application, which sets `user.completed = True`.

Throughout the flow, the applicant's HubSpot contact is kept up to date: when the account was created, which challenge they're on, and whether they've submitted. See [hubspot.md](docs/hubspot.md).

The frontend lives in a separate repository. The default CORS origin is `http://localhost:5173`.

```mermaid
journey
    title Applicant journey
    section Register
      Enter step-1 email + password: 5: Applicant
      Email verified in HubSpot: 3: Server
      3 random challenges assigned: 3: Server
    section Solve
      Read lesson, edit and save code: 4: Applicant
      Run code on Judge0: 4: Applicant, Server
      HubSpot step advanced on first pass: 3: Server
    section Submit
      Submit application: 5: Applicant
      HubSpot marked completed: 3: Server
```

## Stack

| Concern | Technology |
|---|---|
| Framework | Django 6.0, Django REST Framework 3.17 |
| Auth | JWT via `djangorestframework-simplejwt` (Bearer) |
| Database | PostgreSQL only (`psycopg` 3), no SQLite fallback |
| Code execution | Judge0 CE through RapidAPI (`requests`) |
| CRM | HubSpot CRM Contacts API (`requests`) |
| CORS | `django-cors-headers` |
| Config | `python-dotenv` (`.env`) |
| Serving | gunicorn under systemd on EC2 (venv) behind nginx + Certbot; Docker image (`python:3.14-slim-trixie`) as the alternative |

## Documentation map

| Portion of the system | Doc | Source files |
|---|---|---|
| Local setup, commands, environment variables | [setup.md](docs/setup.md) | `manage.py`, `requirements.txt`, `.env` (not in git) |
| Project settings, middleware, CORS, JWT config | [configuration.md](docs/configuration.md) | `api_proj/settings.py`, `api_proj/wsgi.py`, `api_proj/asgi.py` |
| URL routing and endpoint reference | [api-reference.md](docs/api-reference.md) | `api_proj/urls.py`, `core/views.py`, `core/serializers.py` |
| Authentication and registration | [authentication.md](docs/authentication.md) | `core/views.py` (`RegisterView`), `core/serializers.py` (`RegisterSerializer`), `core/models.py` (`User`, `UserManager`), `api_proj/settings.py` (`SIMPLE_JWT`, `REST_FRAMEWORK`) |
| Data model and migrations | [data-model.md](docs/data-model.md) | `core/models.py`, `core/migrations/` |
| Remote code execution (Judge0) | [code-execution.md](docs/code-execution.md) | `core/judge0.py`, `core/views.py` (`RunCodeView`, `clean_stderr`) |
| HubSpot CRM sync (registration gate, contact properties) | [hubspot.md](docs/hubspot.md) | `core/hub_spot.py`, `core/serializers.py` (`RegisterSerializer.validate_email`), `core/views.py` (`sync_hubspot`) |
| Challenge content and seeding | [challenges-and-seeding.md](docs/challenges-and-seeding.md) | `core/management/commands/seed_challenges.py` |
| Django admin | [admin.md](docs/admin.md) | `core/admin.py` |
| Deployment (EC2 and Docker) | [deployment.md](docs/deployment.md) | `Dockerfile`, `api_proj/wsgi.py` |
| Design rules, invariants and known gaps | [conventions-and-caveats.md](docs/conventions-and-caveats.md) | `CLAUDE.md`, `core/views.py`, `core/serializers.py` |

## Repository layout

```
server/
├── manage.py
├── requirements.txt
├── Dockerfile
├── CLAUDE.md                      # guidance for Claude Code
├── api_proj/                      # project package
│   ├── settings.py
│   ├── urls.py
│   ├── wsgi.py / asgi.py
└── core/                          # the single Django app
    ├── models.py                  # User, CodingChallenge, SelectedChallenge
    ├── serializers.py
    ├── views.py                   # all API views
    ├── judge0.py                  # Judge0 client
    ├── hub_spot.py                # HubSpot CRM client
    ├── admin.py
    ├── tests.py                   # currently empty
    ├── migrations/
    └── management/commands/seed_challenges.py
```

## Request flow at a glance

```mermaid
flowchart LR
    C["Client<br/>(frontend)"] -- "JWT Bearer" --> U["api_proj/urls.py"]
    U --> V["core/views.py"]
    V --> S["core/serializers.py"]
    V --> M["core/models.py"]
    S --> M
    M --> DB[("PostgreSQL")]
    V -- "RunCodeView only" --> J["core/judge0.py"]
    J --> J0(["Judge0<br/>(RapidAPI)"])
    S -- "register: email lookup" --> H["core/hub_spot.py"]
    V -- "sync_hubspot()" --> H
    H --> HS(["HubSpot CRM"])
```

## System context

```mermaid
flowchart TB
    A(["Applicant"]) --> FE["Frontend<br/>localhost:5173"]
    ST(["Staff"]) --> ADM["/admin/<br/>Django admin"]
    FE -- "REST /api/*" --> API["Django + DRF API<br/>(gunicorn)"]
    ADM --- API
    API --> PG[("PostgreSQL")]
    API -- "run code" --> J0(["Judge0 CE via RapidAPI"])
    API -- "verify email, update contact" --> HS(["HubSpot CRM"])
    HS -. "contact created in<br/>application step 1" .- A
```
