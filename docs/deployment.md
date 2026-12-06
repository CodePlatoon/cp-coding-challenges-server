# Docker and Deployment

Source: `Dockerfile`, `api_proj/wsgi.py`

## Image

```dockerfile
FROM python:3.14-slim-trixie
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
RUN pip install gunicorn
COPY . .
EXPOSE 8000
CMD ["gunicorn", "api_proj.wsgi", "--bind", "0.0.0.0:8000"]
```

`requirements.txt` is copied and installed before the rest of the source, so the dependency layer is cached until the requirements change. `gunicorn` is installed separately and is not listed in `requirements.txt`.

## Build and run

```bash
docker build -t server .
docker run -p 8000:8000 --env-file .env server
```

The container reads its configuration from the environment (`--env-file .env`). See [setup.md](setup.md) for the variables. `DB_HOST` must point at a PostgreSQL instance the container can reach. `localhost` inside the container is the container itself.

```mermaid
flowchart LR
    subgraph Host["Docker host"]
        subgraph C["container: server"]
            G["gunicorn :8000"] --> W["api_proj.wsgi<br/>Django app"]
        end
    end
    ENV[".env<br/>(--env-file)"] -.-> C
    FE["Frontend"] -- "HTTP :8000" --> G
    W --> PG[("PostgreSQL<br/>DB_HOST:DB_PORT")]
    W -- "HTTPS" --> J0(["Judge0 / RapidAPI"])
    W -- "HTTPS" --> HS(["api.hubapi.com"])
```

The container needs outbound HTTPS access to both RapidAPI and `api.hubapi.com`.

## First-deploy checklist

The image does **not** run migrations or seeding. Run them against the production database before the first registration. Existing deployments must also apply `0003_user_hubspot_id` before the HubSpot-enabled code goes live. Deployments that predate password reset must run `migrate` before the new code serves traffic, to create the `token_blacklist` tables (simplejwt's migrations). Without them, login, registration and refresh fail with a database error. The image does not run `migrate` automatically, so the deployer must run it. Password-reset revocation only covers refresh tokens issued after this migration is applied. Older ones stay valid until they expire, within 7 days. Optionally schedule `python manage.py flushexpiredtokens` to prune expired tokens.

```bash
python manage.py migrate
python manage.py seed_challenges
```

You can do this with `docker run --env-file .env server python manage.py migrate` (and likewise for `seed_challenges`).

Also set:

- `SECRET_KEY` to a real secret. The fallback is an insecure dev key.
- `DEBUG=False`
- `ALLOWED_HOSTS` to your domain(s).
- `CORS_ALLOWED_ORIGINS` to the deployed frontend origin(s).
- `JUDGE0_API_KEY` and `JUDGE0_API_HOST`.
- `HS_SERVICE_KEY`. Without it the container won't start, and `migrate` fails too. Use the key for the production HubSpot portal, with contacts read and write scopes.

```mermaid
flowchart TD
    A["docker build"] --> B["Set env: SECRET_KEY, DEBUG=False,<br/>ALLOWED_HOSTS, CORS, DB_*,<br/>JUDGE0_*, HS_SERVICE_KEY"]
    B --> C["docker run ... migrate"]
    C --> D["docker run ... seed_challenges"]
    D --> E["docker run -p 8000:8000"]
    E --> F["Smoke test: register with a<br/>known HubSpot contact email"]
```

## Known gaps

- No `STATIC_ROOT` or static file serving (such as WhiteNoise) is configured, so `/admin/` renders without its static assets when run under gunicorn.
- gunicorn runs with its default settings (a single sync worker). Because `RunCodeView` blocks for up to about 15 s while it polls Judge0, plus up to 10 s per synchronous HubSpot call, concurrent requests will queue behind each other. Consider adding `--workers` or `--threads`.
- HubSpot failure warnings only go to stderr (no `LOGGING` config), so make sure container logs are kept somewhere you can search them.
- There is no `.dockerignore` in the repository, so `COPY . .` copies anything in the build context, which can include `.env` and `.venv`.
