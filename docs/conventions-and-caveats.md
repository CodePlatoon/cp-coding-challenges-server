# Conventions, Invariants and Known Caveats

## Conventions to preserve

These come from `CLAUDE.md` and are visible in the code.

| Rule | Where | Why it matters |
|---|---|---|
| `SaveSubmissionView` must not touch Judge0 | `core/views.py` (`SaveSubmissionView`) | Saving is cheap and frequent. Judge0 calls cost money and time. |
| `judge0` is imported locally inside `RunCodeView.post` | `core/views.py` (`RunCodeView.post`) | Enforces that only the run view can reach Judge0. |
| `CodingChallengeSerializer` omits `tests` | `core/serializers.py` | Test code must never reach the client. |
| `passed` only flips False → True | `core/views.py` (`RunCodeView.post`) | A later failing run doesn't revert earlier progress. |
| `UserCompleteView` requires all 3 challenges passed | `core/views.py` (`UserCompleteView`) | The completion gate. |
| Challenge ids in URLs are `SelectedChallenge` ids | `api_proj/urls.py`, `core/views.py` | Lookups are scoped to `request.user`, which prevents cross-user access. |
| Judge0 errors map to 504 (timeout) and 502 (connection) | `core/views.py` (`RunCodeView.post`) | Gives the frontend distinct, retry-friendly failures. |
| Public views opt out explicitly with `AllowAny` | `core/views.py`, `api_proj/settings.py` | `IsAuthenticated` is the global default. |
| Registration requires an existing HubSpot contact | `core/serializers.py` (`RegisterSerializer.validate_email`) | Only applicants who completed step 1 can register. The check runs in validation, so no user is created on failure. |
| HubSpot property updates go through `sync_hubspot` and never fail the request | `core/views.py` | The CRM is a reporting side channel. A HubSpot outage must not block applicants. |
| `current_coding_challenge_step` only changes when `passed` first flips to True | `core/views.py` (`RunCodeView.post`) | Re-runs don't spam HubSpot or move the step backwards. |
| The challenge number is its position (1–3) among the user's assignments ordered by `challenge__order`, not `CodingChallenge.order` | `core/views.py` (`RunCodeView.post`) | Matches the order `ChallengeListView` shows the challenges in. |

## Where external calls happen

```mermaid
flowchart LR
    REG["RegisterSerializer /<br/>RegisterView"] -- "lookup + update" --> HS(["HubSpot"])
    RUN["RunCodeView"] -- "execute" --> J0(["Judge0"])
    RUN -- "update (first pass)" --> HS
    DONE["UserCompleteView"] -- "update" --> HS
    LIST["ChallengeListView"]:::local
    SAVE["SaveSubmissionView"]:::local
    classDef local fill:#eee,stroke:#999
```

`ChallengeListView` and `SaveSubmissionView` (shown in grey) make **no** external calls, and they must stay that way.

## Caveats and potential improvements

These are observations from reading the code, not changes made.

1. **Registration is not atomic.** In `RegisterView.post`, the user is created *before* the "at least 3 challenges" check. If the database isn't seeded, the request returns 500 but the user row has already been saved. A retry with the same email then fails with a duplicate-email 400. Wrapping the view in `transaction.atomic()`, or checking the challenge count first, would fix this.
2. **Throttles are per IP for public endpoints.** Users behind one NAT share a bucket, and correct client-IP detection depends on `NUM_PROXIES` matching the real proxy chain (see [deployment.md](deployment.md)). A wrong value either throttles everyone together or lets clients spoof `X-Forwarded-For`. Throttle counters live in the shared `django_cache` table, so a missing table makes throttled endpoints return 500.
3. **`RunCodeView` accepts any value for `submission`.** A non-string JSON value (a list or number) would raise on `.strip()` and return 500, because the type isn't validated. `SaveSubmissionView` likewise stores whatever `request.data` provides.
4. **Judge0 settings are read at import time** in `core/judge0.py`. Changing the environment variables requires a process restart.
5. **Unedited starter templates are invalid Python** by design, so they always produce a `SyntaxError`.
6. **Seed edits don't propagate.** See [challenges-and-seeding.md](challenges-and-seeding.md).
7. **Little test coverage.** `core/tests.py` only covers password reset and a login smoke test. The invariants above are the best candidates for tests: `passed` never reverts, `tests` never serialized, cross-user access returns 404, completion is blocked until all 3 pass, and the HubSpot calls (with `core.hub_spot` mocked) fire with the right properties.
8. **Documentation drift.** `CLAUDE.md` says "randomly assigned 3 challenges" and the seed provides 9. The two are consistent (3 are sampled from 9), but registration only needs a pool of at least 3.
9. **Unused import.** `core/models.py` imports `random` but never uses it.
10. **The HubSpot lookup can't tell "not found" from "error".** `get_contact_id_by_email` returns `None` on any failure, so a bad `HS_SERVICE_KEY` or a HubSpot outage shows applicants "This email is not found...". Returning distinct results (and a 502 for upstream errors) would make this easier to diagnose.
11. **`HS_SERVICE_KEY` is required at import.** Every process, including `manage.py migrate`, fails without it. This includes CI and local runs that never touch HubSpot.
12. **The HubSpot step can go backwards if challenges are solved out of order.** For example, passing the 3rd challenge first sets "Completed", and passing the 2nd afterwards sets "Challenge #3". This is fine as long as the frontend enforces the order.
13. **HubSpot calls are synchronous with no retry.** Failed updates are only logged (see [hubspot.md](hubspot.md)), and each call can add up to 10 s to a request.
14. **Password-reset throttles are keyed on the submitted email, not the account.** The per-email limit (3/hour) and the per-IP limit give an identical 429 for existing and unknown emails. An attacker can still lock a victim out of requesting a reset for an hour by spamming their address from many IPs.
15. **Access tokens survive a reset.** A reset blacklists the user's refresh tokens, but access tokens are stateless, so those issued before the reset work until they expire (up to 60 minutes). The `token_blacklist` tables also grow with every login. Run `manage.py flushexpiredtokens` periodically.
16. **Revocation only covers refresh tokens issued after the `token_blacklist` migration is applied.** Older refresh tokens have no `OutstandingToken` row and stay valid until they expire (within 7 days).
17. **Reset emails are sent from a 2-worker thread pool** (`EMAIL_TIMEOUT` bounds each SMTP attempt) with no retry. The queue is unbounded in code, but in practice bounded by the reset throttles. A failure is only logged, and a process shutdown can drop a queued email.
18. **Deleted users leave orphaned token rows.** simplejwt's `OutstandingToken.user` is `on_delete=SET_NULL`, so deleting a user keeps its token rows with `user_id = NULL`. They are harmless, and `flushexpiredtokens` removes them once they expire. Keep this in mind for the pre-release database cleanse.
19. **Run results are cached for 24 h** (`run:{selected_id}:{sha256(code)}:{sha256(test_code)}`) in the shared cache. A hit skips Judge0 but still saves the submission, flips `passed` and syncs HubSpot like a miss, and still counts against `code_run`. Only Accepted, Wrong Answer, Compilation Error and Runtime Error outcomes are stored; timeouts, connection errors and Judge0-side statuses (5, 13, 14) are not. Editing a challenge's `test_code` changes the key, so a reseed invalidates old entries. Clearing the cache table is always safe.
