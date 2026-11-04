# HubSpot CRM Sync

Sources: `core/hub_spot.py` (HTTP client), `core/serializers.py` (`RegisterSerializer.validate_email`), `core/views.py` (`sync_hubspot`, `RegisterView`, `RunCodeView`, `UserCompleteView`), `core/models.py` (`User.hubspot_id`).

Applicants start their application in HubSpot (step 1 of the application) before they reach this server. The server:

1. **Gates registration.** The email must already exist as a HubSpot contact.
2. **Links the account.** The contact's HubSpot id is stored on `User.hubspot_id`.
3. **Reports progress.** Three contact properties are updated as the applicant registers, passes challenges and submits.

```mermaid
flowchart LR
    subgraph Server["Django server"]
        RS["RegisterSerializer<br/>validate_email"]
        RV["RegisterView"]
        RC["RunCodeView"]
        UC["UserCompleteView"]
        SH["sync_hubspot()"]
    end
    subgraph Client["core/hub_spot.py"]
        GET["get_contact_id_by_email()"]
        UPD["update_contact()"]
    end
    HS[("HubSpot CRM<br/>Contacts API")]

    RS --> GET
    RV --> SH
    RC --> SH
    UC --> SH
    SH --> UPD
    GET -- "GET /contacts/{email}?idProperty=email" --> HS
    UPD -- "PATCH /contacts/{id}" --> HS
```

## Contact properties

These properties must exist on the HubSpot **Contact** object with exactly these internal names.

| Property | Values written | Written by |
|---|---|---|
| `coding_challenge_account_created` | Date, `YYYY-MM-DD` (UTC) | `RegisterView` |
| `current_coding_challenge_step` | `"Challenge #1"`, `"Challenge #2"`, `"Challenge #3"`, `"Completed"` | `RegisterView`, `RunCodeView` |
| `coding_challenge_completed` | `"false"` / `"true"` (sent as strings, which HubSpot checkbox properties accept) | `RegisterView`, `UserCompleteView` |

## Lifecycle of a contact

How the HubSpot properties change as one applicant moves through the flow:

```mermaid
stateDiagram-v2
    direction LR
    [*] --> NotRegistered: contact exists from application step 1
    NotRegistered --> Challenge1: POST /api/auth/register/
    Challenge1 --> Challenge2: 1st challenge passes
    Challenge2 --> Challenge3: 2nd challenge passes
    Challenge3 --> StepCompleted: 3rd challenge passes
    StepCompleted --> Submitted: PATCH /api/user/complete/
    Submitted --> [*]

    NotRegistered: No coding-challenge properties yet
    Challenge1: step = "Challenge #1"<br/>completed = false<br/>account_created = today
    Challenge2: step = "Challenge #2"
    Challenge3: step = "Challenge #3"
    StepCompleted: step = "Completed"<br/>completed = false
    Submitted: completed = true
```

"1st/2nd/3rd challenge" means the challenge's **position** among the applicant's 3 assignments, sorted by `CodingChallenge.order`. That's the same order `GET /api/challenges/` returns them in. It is *not* the challenge's global `order` (1–9).

## 1. Registration gate

`RegisterSerializer.validate_email` runs during `serializer.is_valid()`, **after** DRF's unique-email validator. So an email that's already registered is rejected without a HubSpot call.

```mermaid
sequenceDiagram
    autonumber
    actor A as Applicant (frontend)
    participant V as RegisterView
    participant S as RegisterSerializer
    participant HC as hub_spot.py
    participant HS as HubSpot
    participant DB as PostgreSQL

    A->>V: POST /api/auth/register/ {email, password}
    V->>S: is_valid()
    S->>DB: unique email check
    alt email already registered
        S-->>V: error
        V-->>A: 400 {"email": ["user with this email already exists."]}
    else new email
        S->>HC: get_contact_id_by_email(email)
        HC->>HS: GET /crm/objects/2026-09/contacts/{email}?idProperty=email
        alt contact not found (or any error)
            HS-->>HC: 404 / error
            HC-->>S: None
            S-->>V: ValidationError
            V-->>A: 400 {"email": ["This email is not found, ensure to use<br/>the same email from step 1 of the application"]}
        else contact found
            HS-->>HC: 200 {"id": "12345678901", ...}
            HC-->>S: 12345678901
            S->>DB: create_user(email, password, hubspot_id)
            Note over V,DB: challenges assigned, then step 2 below
        end
    end
```

Because the check happens during validation, **no `User` row is created** when the email isn't in HubSpot.

## 2. Properties set on registration

After the 3 `SelectedChallenge` rows are created, `RegisterView` calls:

```python
sync_hubspot(user, {
    'coding_challenge_account_created': timezone.now().date().isoformat(),  # e.g. "2026-11-04"
    'current_coding_challenge_step': 'Challenge #1',
    'coding_challenge_completed': 'false',
})
```

The date is the UTC date (`TIME_ZONE = 'UTC'`).

## 3. Step advanced in `RunCodeView`

HubSpot is only called when a run **flips `passed` from False to True**. Failing runs and re-runs of a challenge that already passed don't call HubSpot.

```mermaid
flowchart TD
    A["Judge0 result"] --> B{"result.passed<br/>and not selected.passed?"}
    B -- no --> Z["Return response<br/>(no HubSpot call)"]
    B -- yes --> C["selected.passed = True, save"]
    C --> D["List the user's SelectedChallenge ids<br/>ordered by challenge__order"]
    D --> E["position = index of selected + 1"]
    E --> F{"position == 3?"}
    F -- yes --> G["step = 'Completed'"]
    F -- no --> H["step = 'Challenge #' + (position + 1)"]
    G --> I["sync_hubspot(user, {current_coding_challenge_step: step})"]
    H --> I
    I --> Z
```

## 4. Completion

After `user.completed = True` is saved, `UserCompleteView` calls `sync_hubspot(user, {'coding_challenge_completed': 'true'})`. The existing gate still applies, so this only happens once all 3 challenges have passed.

## `sync_hubspot` (`core/views.py`)

Every property update goes through this helper:

- If `user.hubspot_id is None` (accounts created before the HubSpot integration), it returns without calling HubSpot.
- Otherwise it calls `update_contact`. If that returns False, it logs a **warning** on the `core.views` logger with the email, HubSpot id and properties.
- It **never raises and never changes the HTTP response**. A HubSpot outage doesn't stop applicants from registering, running code or submitting.

With no `LOGGING` configured, these warnings go to stderr (the `runserver` console, or the gunicorn/container logs).

## HTTP client (`core/hub_spot.py`)

| Item | Value |
|---|---|
| Auth | `Authorization: Bearer $HS_SERVICE_KEY` (a HubSpot private-app / service key with contacts read + write scopes) |
| Base URL | `https://api.hubapi.com/crm/objects/2026-09/contacts/` |
| Timeout | 10 s per request |
| `get_contact_id_by_email(email)` | `GET {BASE}{url-encoded email}?idProperty=email`. Returns `int(body["id"])` on 200, otherwise `None`. |
| `update_contact(id, properties)` | `PATCH {BASE}{id}` with `{"properties": {...}}`. Returns `True` only on 200. |

Both functions catch every exception and return `None` / `False`.

## Caveats

1. **"Email not found" can hide other errors.** `get_contact_id_by_email` returns `None` on *any* failure (a bad or expired `HS_SERVICE_KEY`, missing scopes, a timeout or a HubSpot outage). Valid applicants then see the "email not found" message. If every registration fails, check the key first.
2. **`HS_SERVICE_KEY` is required to start the app.** `hub_spot.py` raises at import if it's missing. `serializers.py` and `views.py` import it, and Django loads them through the URLconf, so `runserver`, gunicorn and any `manage.py` command that runs system checks (including `migrate`) fail without it.
3. **The step follows the challenge just passed, not a count.** If an applicant passes their 3rd challenge before their 2nd, HubSpot shows `"Completed"`. Passing the 2nd afterwards sets it back to `"Challenge #3"`. This is fine as long as the frontend makes applicants go in order.
4. **Calls are synchronous.** Each HubSpot call can add up to 10 s to the request: registration makes 2 calls, a first pass makes 1 and completion makes 1.
5. **No retry.** A failed update is only logged. Fix it by hand in HubSpot using the logged values.
6. **`hubspot_id` isn't shown in the Django admin.** See [admin.md](admin.md).
