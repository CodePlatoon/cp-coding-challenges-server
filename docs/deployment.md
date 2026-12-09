# Deployment (EC2 and Docker)

Source: `Dockerfile`, `api_proj/wsgi.py`

## Production (EC2, current setup)

Production does **not** use Docker. The Docker sections below are the alternative, containerized path.

- The app runs from a git checkout of `main` on the EC2 host, inside a Python virtualenv.
- gunicorn runs as a systemd service (`<gunicorn-service>`). It binds to `127.0.0.1:<port>` (or a unix socket) and only nginx proxies to it, so it is not reachable from the internet. This matters: if gunicorn were exposed, clients could bypass nginx and spoof `X-Forwarded-For` to dodge the throttles. (Verified in production: the gunicorn port is not reachable from outside.)
- `gunicorn` is not in `requirements.txt`, so on first setup run `pip install gunicorn` in the venv.
- nginx terminates HTTPS (Let's Encrypt certs via Certbot) and proxies to gunicorn.
- Settings load from `server/.env` (`settings.py` calls `load_dotenv` on the project folder). The process environment wins over `.env`, so `Environment=` or `EnvironmentFile=` lines in the systemd unit override it.
- `NUM_PROXIES=1`, and nginx must send `proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;`.

Update procedure, from the checkout:

```bash
git pull
source .venv/bin/activate
pip install -r requirements.txt
python manage.py migrate
python manage.py createcachetable
python manage.py check --deploy
sudo systemctl restart <gunicorn-service>
```

Pulling code does not change the running app. gunicorn must restart to pick up code and `.env` changes.

Logs:

```bash
sudo journalctl -u <gunicorn-service> -f
```

Check them after email changes. A failed email send is only logged by `core.views`, and the API still returns 200. HubSpot failure warnings land here too.

## Image (Docker, alternative)

Production currently does not use this image or the Docker steps below.

```dockerfile
FROM python:3.14-slim-trixie
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
RUN pip install gunicorn
COPY . .
EXPOSE 8000
CMD gunicorn api_proj.wsgi --bind 0.0.0.0:8000 --workers ${GUNICORN_WORKERS:-3} --timeout ${GUNICORN_TIMEOUT:-60}
```

`requirements.txt` is copied and installed before the rest of the source, so the dependency layer is cached until the requirements change. `gunicorn` is installed separately and is not listed in `requirements.txt`.

## Build and run (Docker)

```bash
docker build -t server .
docker run -p 127.0.0.1:8000:8000 --env-file .env server
```

Publish the port only on `127.0.0.1` (or block 8000 in the security group) so clients can only reach the app through nginx. Otherwise they can hit gunicorn directly and spoof `X-Forwarded-For` to dodge the IP throttles.

The container reads its configuration from the environment (`--env-file .env`). See [setup.md](setup.md) for the variables. `DB_HOST` must point at a PostgreSQL instance the container can reach. `localhost` inside the container is the container itself.

Diagram of the Docker path. The current EC2 setup is the same shape, except gunicorn runs as a systemd service in a virtualenv instead of a container, and nginx proxies to it on the host.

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

Neither the image nor the systemd service runs migrations or seeding. Run them against the production database before the first registration. Existing deployments must also apply `0003_user_hubspot_id` before the HubSpot-enabled code goes live. Deployments that predate password reset must run `migrate` before the new code serves traffic, to create the `token_blacklist` tables (simplejwt's migrations). Without them, login, registration and refresh fail with a database error. `migrate` is never run automatically, so the deployer must run it. Password-reset revocation only covers refresh tokens issued after this migration is applied. Older ones stay valid until they expire, within 7 days. Optionally schedule `python manage.py flushexpiredtokens` to prune expired tokens.

```bash
python manage.py migrate
python manage.py createcachetable   # django_cache table for throttles and the run cache
python manage.py seed_challenges
```

Run `createcachetable` in every environment, next to `migrate`. If `django_cache` is missing, throttled endpoints return 500.

With Docker instead, run `docker run --env-file .env server python manage.py migrate` (and likewise for `createcachetable` and `seed_challenges`).

Also set:

- `SECRET_KEY` to a real secret. The fallback is an insecure dev key.
- `DEBUG=False`
- `ALLOWED_HOSTS` to bare host names only: no scheme, no port, no spaces, comma-separated (for example `<api-domain>`, plus the Elastic IP if the API is called by IP directly). A wrong value makes every request fail with `DisallowedHost` (400).
- `CORS_ALLOWED_ORIGINS` to the deployed frontend origin(s). Unlike `ALLOWED_HOSTS`, these are full origins with scheme, for example `https://<vercel-prod-domain>`.
- `NUM_PROXIES=1` (nginx/Caddy on the host; this is the EC2 setup). The proxy must send `proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;` (nginx) so the last hop is the real client IP. If the proxy sends no `X-Forwarded-For`, DRF falls back to `REMOTE_ADDR` (the nginx or docker bridge IP) and all clients share one bucket. Optionally tune `THROTTLE_*` (see [configuration.md](configuration.md)). `GUNICORN_WORKERS` and `GUNICORN_TIMEOUT` apply only to the Docker `CMD`. On EC2 set `--workers` and `--timeout` in the systemd `ExecStart`.
- The email settings from the next section.
- `JUDGE0_API_KEY` and `JUDGE0_API_HOST`.
- `HS_SERVICE_KEY`. Without it gunicorn (or the container) won't start, and `migrate` fails too. Use the key for the production HubSpot portal, with contacts read and write scopes.

Docker path (on EC2, the equivalent is `git pull`, `pip install`, `migrate`, `createcachetable`, `seed_challenges`, then restart `<gunicorn-service>`):

```mermaid
flowchart TD
    A["docker build"] --> B["Set env: SECRET_KEY, DEBUG=False,<br/>ALLOWED_HOSTS, CORS, DB_*,<br/>JUDGE0_*, HS_SERVICE_KEY"]
    B --> C["docker run ... migrate"]
    C --> D["docker run ... seed_challenges"]
    D --> E["docker run -p 8000:8000"]
    E --> F["Smoke test: register with a<br/>known HubSpot contact email"]
```

## Production email (Google Workspace SMTP relay)

Password-reset emails go through the Google Workspace relay `smtp-relay.gmail.com:587`. It is allowlisted by the EC2 Elastic IP and uses no SMTP authentication.

```bash
EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend
EMAIL_HOST=smtp-relay.gmail.com
EMAIL_PORT=587
EMAIL_USE_TLS=True            # must be exactly "True"
EMAIL_HOST_USER=              # empty: Django skips login when the user is empty
EMAIL_HOST_PASSWORD=
EMAIL_TIMEOUT=10
DEFAULT_FROM_EMAIL=Code Platoon <noreply@codeplatoon.org>
FRONTEND_URL=https://<vercel-prod-domain>
```

`DEFAULT_FROM_EMAIL` must be an `@codeplatoon.org` address. If it is empty, Django falls back to `webmaster@localhost`, which the relay rejects.

Prerequisites:

- In Google Admin, under Gmail, then Routing, then SMTP relay: allowed senders = "Only addresses in my domains", IP allowlist = the Elastic IP, and require TLS.
- The EC2 security group must allow outbound port 587. AWS blocks port 25.

Smoke test, on the production host (venv active, from the server folder):

```bash
python manage.py sendtestemail <external-inbox>
```

With Docker instead:

```bash
docker run --env-file .env <image> python manage.py sendtestemail <external-inbox>
```

The message arrives from `noreply@codeplatoon.org`. Open it, choose "Show original", and check that SPF, DKIM and DMARC all show PASS.

Troubleshooting:

- `421 ... EHLO` error: without Docker, Django sends the host's hostname as EHLO. The default EC2 hostname worked. If the relay rejects it, run `sudo hostnamectl set-hostname <api-domain>` and restart gunicorn. With Docker, run the container with `--hostname <api-domain>`.
- Rejected message: the Elastic IP is not in the relay allowlist, or the From address is not on the domain.
- A failed send is logged by `core.views` (`logger.exception`) and the API still returns 200, so check `journalctl -u <gunicorn-service>` (or the container logs).
- Local runs cannot use the relay (it is IP-allowlisted), so development uses the console backend. See [setup.md](setup.md).

### DNS and deliverability status

- `codeplatoon.org` DNS is hosted at GoDaddy. All email records (SPF, DKIM, DMARC) go there.
- The app's own domain lives in a separate Route 53 zone. It should hold only A, NS and SOA records for the API. Any email records there (SPF, `_dmarc`, `google._domainkey` for the app domain) are leftovers from an earlier mistake. They have no effect on `@codeplatoon.org` mail and should be deleted.
- SPF already includes `_spf.google.com`. Do not add a second SPF record.
- DMARC exists with `p=none`.
- DKIM is enabled as of 2026-12-08. The TXT record `google._domainkey` (2048-bit, selector `google`) is in GoDaddy, and Google Admin shows "Authenticating email with DKIM".
- **Do not click "Generate new record" in Google Admin.** It creates a key that no longer matches the DNS record, and DKIM would break.

## Known gaps

- No `STATIC_ROOT` or static file serving (such as WhiteNoise) is configured, so `/admin/` renders without its static assets when run under gunicorn.
- gunicorn's own defaults are 1 sync worker and a 30 s timeout. The Docker `CMD` sets 3 and 60 via `GUNICORN_WORKERS`/`GUNICORN_TIMEOUT`. On EC2 set `--workers` and `--timeout` explicitly in the systemd unit's `ExecStart` (e.g. 3 and 60). Because `RunCodeView` blocks for up to about 15 s while it polls Judge0, plus up to 10 s per synchronous HubSpot call, concurrent requests will queue behind each other. Consider raising the worker count or adding `--threads`.
- HubSpot failure warnings only go to stderr (no `LOGGING` config), so make sure the logs (`journalctl -u <gunicorn-service>`, or container logs with Docker) are kept somewhere you can search them.
- Docker only: there is no `.dockerignore` in the repository, so `COPY . .` copies anything in the build context, which can include `.env` and `.venv`. Not relevant to the EC2 checkout.
