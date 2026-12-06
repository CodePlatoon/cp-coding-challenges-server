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

`migrate` also creates the simplejwt token-blacklist tables (`token_blacklist` app), needed for refresh-token revocation on password reset. `seed_challenges` is idempotent, so it is safe to run more than once. Registration needs at least 3 challenges in the database.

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

`core/tests.py` covers the password-reset endpoints and a login smoke test. Tests need PostgreSQL (Django creates `test_<DB_NAME>`) and `HS_SERVICE_KEY` set, because `core/hub_spot.py` raises at import. They make no HubSpot, Judge0 or SMTP calls: the test runner uses the in-memory mail backend, and the email dispatch is patched to run inline. If a run fails with "database test_postgres is being accessed by other users", close the other session or use `--keepdb`.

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
| `FRONTEND_URL` | `http://localhost:5173` | Base URL of the client, used to build password-reset links. |
| `EMAIL_BACKEND` | console backend | Set to the SMTP backend for real delivery. |
| `EMAIL_HOST` | `localhost` | |
| `EMAIL_PORT` | `25` | Integer. |
| `EMAIL_HOST_USER` | empty | |
| `EMAIL_HOST_PASSWORD` | empty | |
| `EMAIL_USE_TLS` | `False` | The string `"True"` enables it. |
| `EMAIL_TIMEOUT` | `10` | SMTP socket timeout in seconds. |
| `DEFAULT_FROM_EMAIL` | `webmaster@localhost` | Sender of reset emails. |
| `HS_SERVICE_KEY` | **none (required)** | HubSpot private-app token, sent as `Authorization: Bearer ...`. `core/hub_spot.py` raises `Exception("HS SERVICE KEY is currently missing")` at import if it is unset, which stops `runserver`, gunicorn and `manage.py` commands such as `migrate`. |

`core/judge0.py` and `core/hub_spot.py` read their variables with `os.environ` when the module is imported. `.env` is loaded earlier, in settings, so this works. Changing them requires a restart. See [code-execution.md](code-execution.md) and [hubspot.md](hubspot.md).

## Creating an admin user

```bash
python manage.py createsuperuser
```

The custom user model uses `email` as its login field, so the command prompts for an email and password. See [admin.md](admin.md).
