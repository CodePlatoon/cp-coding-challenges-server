# Django Admin

Source: `core/admin.py`. Mounted at `/admin/` in `api_proj/urls.py`.

Log in with a staff user's **email** and password (see `createsuperuser` in [setup.md](setup.md)).

| Model | Admin class | List columns | Filters / search |
|---|---|---|---|
| `User` | `UserAdmin` (extends Django's `UserAdmin`) | `email`, `completed`, `is_staff` | filter by `is_staff` and `completed`; search by `email`; ordered by `email` |
| `CodingChallenge` | `CodingChallengeAdmin` | `order`, `id` | ordered by `order` |
| `SelectedChallenge` | `SelectedChallengeAdmin` | `applicant`, `challenge`, `passed` | filter by `passed` |

```mermaid
flowchart LR
    S(["Staff (is_staff)"]) -- "email + password<br/>session login" --> ADM["/admin/"]
    ADM --> U["User<br/>(no hubspot_id field)"]
    ADM --> CC["CodingChallenge<br/>(tests visible + editable)"]
    ADM --> SC["SelectedChallenge"]
```

Notes:

- The `User` admin form has two sections, credentials (`email`, `password`) and status (`completed`, `is_active`, `is_staff`, `is_superuser`). The add form takes `email`, `password1` and `password2`.
- The admin exposes `CodingChallenge.tests`, so staff can see and edit the test code. Only the public API hides it.
- The admin is the supported way to edit an already-seeded challenge (see [challenges-and-seeding.md](challenges-and-seeding.md)).
- **`hubspot_id` isn't shown in the `User` admin.** It's missing from both `list_display` and `fieldsets`, so staff can't see or edit a user's HubSpot link in the admin. Use `python manage.py shell` for now, or add `hubspot_id` to `UserAdmin` (see [hubspot.md](hubspot.md)).
- `STATIC_ROOT` isn't set, so the admin's CSS and JS won't be served by gunicorn in the Docker image. See [deployment.md](deployment.md).
