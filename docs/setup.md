# Setup and Commands

## Prerequisites

- Python 3.14 (matches the Dockerfile)
- A running PostgreSQL instance
- A RapidAPI key with access to Judge0 CE (only needed for the run endpoint)
- A HubSpot private-app (service) key with contacts read and write scopes. It is **required for the app to start**. The three custom contact properties listed in [hubspot.md](hubspot.md) must exist in the HubSpot portal.

## Install and run

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python manage.py migrate
python manage.py seed_challenges     # required before any user can register
python manage.py runserver
```

`seed_challenges` is idempotent, so it is safe to run more than once. Registration needs at least 3 challenges in the database.

```mermaid
flowchart LR
    A["Create .venv +<br/>pip install"] --> B["Fill in .env<br/>(DB, Judge0, HS_SERVICE_KEY)"]
    B --> C["manage.py migrate"]
    C --> D["manage.py seed_challenges"]
    D --> E["manage.py runserver"]
    E --> F["Register with an email<br/>that exists in HubSpot"]
```

To test registration locally, use an email that exists as a contact in the HubSpot portal `HS_SERVICE_KEY` points to. Any other email gets a 400.

## Tests

```bash
python manage.py test                                  # all tests
python manage.py test core.tests.ClassName.test_name   # a single test
```

`core/tests.py` is currently empty, so there are no tests yet.

## Environment variables

Loaded from `.env` at the project root by `python-dotenv` (`api_proj/settings.py:6`). `.env` is not committed.

| Variable | Default | Purpose |
|---|---|---|
| `SECRET_KEY` | `dev-only-insecure-key-replace-in-env` | Django secret key. **Set it in production.** |
| `DEBUG` | `True` | The string `"True"` enables debug. Any other value disables it. |
| `ALLOWED_HOSTS` | `localhost,127.0.0.1` | Comma-separated. |
| `DB_NAME` | `postgres` | |
| `DB_USER` | `postgres` | |
| `DB_PASSWORD` | empty | |
| `DB_HOST` | `localhost` | |
| `DB_PORT` | `5432` | |
| `CORS_ALLOWED_ORIGINS` | `http://localhost:5173` | Comma-separated. |
| `JUDGE0_API_KEY` | empty | Sent as `X-RapidAPI-Key`. |
| `JUDGE0_API_HOST` | empty | RapidAPI host for Judge0, used to build the request URLs. |
| `HS_SERVICE_KEY` | **none (required)** | HubSpot private-app token, sent as `Authorization: Bearer ...`. `core/hub_spot.py` raises `Exception("HS SERVICE KEY is currently missing")` at import if it is unset, which stops `runserver`, gunicorn and `manage.py` commands such as `migrate`. |

`core/judge0.py` and `core/hub_spot.py` read their variables with `os.environ` when the module is imported. `.env` is loaded earlier, in settings, so this works. Changing them requires a restart. See [code-execution.md](code-execution.md) and [hubspot.md](hubspot.md).

## Creating an admin user

```bash
python manage.py createsuperuser
```

The custom user model uses `email` as its login field, so the command prompts for an email and password. See [admin.md](admin.md).
