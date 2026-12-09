# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Overview

Django 6 + Django REST Framework backend for a coding-challenge application flow. An applicant registers, is randomly assigned 3 challenges, edits/runs Python solutions (executed remotely via Judge0), and finally submits the application once all 3 pass. The React-style frontend lives elsewhere (CORS default `http://localhost:5173`).

## Commands

```bash
source .venv/bin/activate
pip install -r requirements.txt
python manage.py migrate
python manage.py createcachetable       # django_cache table (throttles + run cache)
python manage.py seed_challenges        # required before any user can register (needs >= 3 challenges)
python manage.py runserver
python manage.py test                    # all tests (core/tests.py covers password reset; needs HS_SERVICE_KEY set)
python manage.py test core.tests.ClassName.test_name   # single test
# Production (EC2) runs gunicorn under systemd in a venv, no Docker; see docs/deployment.md.
# Alternative, Docker path:
docker build -t server . && docker run -p 8000:8000 --env-file .env server   # gunicorn api_proj.wsgi
```

Config comes from `.env` (see `.env.example`): `SECRET_KEY`, `DEBUG`, `DB_*`, `JUDGE0_API_KEY`, `JUDGE0_API_HOST`, `HS_SERVICE_KEY` (required — `core/hub_spot.py` raises at import without it), `CORS_ALLOWED_ORIGINS` (comma-separated), password-reset/email settings (`FRONTEND_URL` default `http://localhost:5173`, `EMAIL_BACKEND` default console backend, `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `EMAIL_USE_TLS`, `EMAIL_TIMEOUT` (default 10), `DEFAULT_FROM_EMAIL`; `PASSWORD_RESET_TIMEOUT` is fixed at 3600 in settings), `CACHE_BACKEND` (`db` default | `locmem`), `NUM_PROXIES` (unset = 0, REMOTE_ADDR only; production behind nginx 1), `THROTTLE_PASSWORD_RESET`, `THROTTLE_PASSWORD_RESET_EMAIL`, `THROTTLE_PASSWORD_RESET_CONFIRM`, `THROTTLE_LOGIN`, `THROTTLE_REGISTER`, `THROTTLE_REFRESH`, `THROTTLE_CODE_RUN` (DRF rate strings), `GUNICORN_WORKERS` (3), `GUNICORN_TIMEOUT` (60), and optionally `ALLOWED_HOSTS`. The database is PostgreSQL only (no SQLite fallback), defaulting to `postgres@localhost:5432`.

## Architecture

- `api_proj/` — project settings and URL routing. All routes are under `api/` (auth, challenges, user/complete). Auth is JWT via simplejwt (Bearer); the `token_blacklist` app is installed and a password reset blacklists the user's refresh tokens (run `migrate`, and `flushexpiredtokens` periodically); `IsAuthenticated` is the global default, so public views must opt out with `AllowAny`.
- `core/` — the single app. Custom `User` (`AUTH_USER_MODEL = core.User`, email as login, UUID pk). All models use UUID primary keys.
- Data model: `CodingChallenge` (lesson, `tests` JSON, starter template, `order`) → `SelectedChallenge` (per-applicant assignment holding `submission` and `passed`; unique per applicant/challenge). Registration creates 3 random `SelectedChallenge` rows seeded with `init_temp`.
- Challenge IDs in URLs (`/challenges/<uuid>/save|run/`) are `SelectedChallenge` ids, not `CodingChallenge` ids, and lookups are scoped to `request.user`.

### Code execution flow (`core/judge0.py`, `RunCodeView`)
`challenge.tests['test_code']` (assert statements) is appended to the user's code and sent as one Python (language 71) program to Judge0 via RapidAPI, then polled until done. Judge0 status 3 = passed. Test code is plain Python in the seed data (`core/management/commands/seed_challenges.py`); to add challenges, edit `CHALLENGES` there.

### HubSpot sync (`core/hub_spot.py`)
Applicants must already be HubSpot contacts. `RegisterSerializer.validate_email` rejects emails `get_contact_id_by_email` can't find and stores the contact id on `User.hubspot_id`. Contact properties are pushed via `sync_hubspot` in `views.py` (failures are logged, never fail the request; skipped when `hubspot_id` is None):
- Register → `coding_challenge_account_created` (UTC `YYYY-MM-DD`), `current_coding_challenge_step="Challenge #1"`, `coding_challenge_completed="false"`.
- First pass in `RunCodeView` → `current_coding_challenge_step` = `"Challenge #N+1"` or `"Completed"`, where N is the challenge's position (1–3) among the user's challenges ordered by `challenge__order`.
- `UserCompleteView` → `coding_challenge_completed="true"`.

## Conventions to preserve

- `SaveSubmissionView` must NOT touch Judge0; `judge0` is imported locally inside `RunCodeView.post` deliberately.
- `CodingChallengeSerializer` intentionally omits `tests` — never expose test code to the client.
- `passed` only ever flips False → True; a later failing run does not revert it.
- `UserCompleteView` requires all 3 assigned challenges to be passed before setting `user.completed`.
- Throttles are per view (`core/throttles.py`, rates in settings); `/run/` caches completed user-code results for 24h and never caches 502/504 or Judge0-side errors.
- Judge0 errors map to HTTP 504 (timeout) / 502 (connection); stderr is trimmed by `clean_stderr` in `views.py`.
