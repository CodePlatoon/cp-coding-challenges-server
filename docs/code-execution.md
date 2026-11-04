# Remote Code Execution (Judge0)

Sources: `core/judge0.py`, `core/views.py` (`RunCodeView`, `clean_stderr`).

User code is never executed on this server. It is sent to Judge0 through RapidAPI.

## Flow (`RunCodeView.post`)

1. `from . import judge0` is imported **locally inside the method**, on purpose (see [conventions-and-caveats.md](conventions-and-caveats.md)).
2. Look up the `SelectedChallenge` by `pk` and `applicant=request.user` (404 if not found).
3. Take `submission` from the request body, falling back to the stored submission. Return 400 if it is blank.
4. Save the submission **before** running, regardless of the result.
5. `judge0.build_source(user_code, challenge.tests)` builds one program.
6. `judge0.submit_to_judge0(source)` returns a token.
7. `judge0.poll_result(token)` returns the result.
8. If the run passed and `selected.passed` is False, set it to True. It is never set back to False.
9. **On that first pass only**, work out the challenge's position (1–3) among the user's assignments, ordered by `challenge__order`. Then call `sync_hubspot` to set `current_coding_challenge_step` to `"Challenge #<position+1>"`, or to `"Completed"` for position 3. See [hubspot.md](hubspot.md).
10. Respond with `{passed, stdout, stderr}`, where `stderr` goes through `clean_stderr`.

```mermaid
sequenceDiagram
    autonumber
    actor FE as Frontend
    participant V as RunCodeView
    participant DB as PostgreSQL
    participant J as judge0.py
    participant J0 as Judge0 (RapidAPI)
    participant HS as HubSpot

    FE->>V: POST /api/challenges/{id}/run/ {submission}
    V->>DB: get SelectedChallenge (pk, applicant=user)
    alt blank code
        V-->>FE: 400 No code submitted.
    end
    V->>DB: save submission
    V->>J: build_source(code, tests)
    V->>J: submit_to_judge0(source)
    J->>J0: POST /submissions (base64)
    J0-->>J: token
    loop every 1.5 s, up to 15 s
        J->>J0: GET /submissions/{token}
        J0-->>J: status_id
    end
    alt timeout
        V-->>FE: 504
    else connection / HTTP error
        V-->>FE: 502
    else finished
        J-->>V: {passed, stdout, stderr}
        opt passed and not selected.passed
            V->>DB: passed = True
            V->>DB: ordered ids of user's challenges
            V->>HS: PATCH current_coding_challenge_step
            Note right of HS: failure is only logged
        end
        V-->>FE: 200 {passed, stdout, clean_stderr(stderr)}
    end
```

## How the program is built (`build_source`)

```
<user code>

<challenge.tests["test_code"]>
```

The test code is plain Python made of `assert` statements, followed by `print("All tests passed!")`. A failed assert raises `AssertionError`, which gives a non-zero exit and a Judge0 status other than 3. The user's code and the tests share one namespace, so the tests can call the user's functions or read their variables directly.

## Judge0 client (`core/judge0.py`)

| Constant | Value |
|---|---|
| `JUDGE0_HOST` / `JUDGE0_KEY` | From `JUDGE0_API_HOST` / `JUDGE0_API_KEY`, read when the module is imported |
| `PYTHON_LANGUAGE_ID` | `71` (Python 3) |
| `POLL_INTERVAL` | 1.5 s |
| `MAX_WAIT` | 15 s total polling budget |
| HTTP timeout | 10 s per request |

**Submit:** `POST https://{host}/submissions?base64_encoded=true` with headers `X-RapidAPI-Key`, `X-RapidAPI-Host` and `Content-Type`. The body is `{language_id, source_code (base64), stdin: ""}`. It returns the submission `token`.

**Poll:** `GET https://{host}/submissions/{token}?base64_encoded=true&fields=status,stdout,stderr,status_id`. Status ids 1 (In Queue) and 2 (Processing) mean sleep and poll again. Anything else is final. `stdout` and `stderr` are base64-decoded, using `errors='replace'` for the UTF-8 decode.

**Pass criterion:** `status_id == 3` (Accepted). Any other final status counts as a failure.

```mermaid
stateDiagram-v2
    direction LR
    [*] --> InQueue: submit
    InQueue --> Processing
    InQueue --> InQueue: poll (id 1)
    Processing --> Processing: poll (id 2)
    Processing --> Accepted: id 3
    Processing --> Failed: any other id<br/>(wrong answer, runtime error,<br/>compilation error, ...)
    Accepted --> [*]: passed = true
    Failed --> [*]: passed = false
```

## Error mapping

| Condition | Raised | HTTP response |
|---|---|---|
| `requests.Timeout` on submit or poll, or the 15 s budget runs out | `TimeoutError` | 504 |
| Any other `requests.RequestException` (including HTTP 4xx/5xx via `raise_for_status`) | `ConnectionError` | 502, with the message in `detail` |

HubSpot errors are **not** mapped to HTTP errors. A failed `current_coding_challenge_step` update is logged and the 200 response is returned unchanged.

## `clean_stderr`

Trims Python tracebacks down to the useful last line:

- Empty stderr, or stderr containing `SyntaxError`, is returned unchanged. A syntax error needs its context.
- Otherwise it returns the last non-blank line that does not start with `File ` or `Traceback`. That is usually something like `AssertionError: Expected 42 but got 6`.
- If no such line exists, the original stderr is returned.

```mermaid
flowchart TD
    A["stderr"] --> B{"empty, or contains<br/>SyntaxError?"}
    B -- yes --> R1["return unchanged"]
    B -- no --> C["scan lines bottom-up"]
    C --> D{"non-blank and not starting<br/>with 'File ' / 'Traceback'?"}
    D -- "found" --> R2["return that line"]
    D -- "none" --> R3["return original stderr"]
```

## Limitations

- The `fields` query param in `poll_result` asks Judge0 for `status,stdout,stderr,status_id`. Compile output and execution time are not returned to the client.
- Test code runs in the same program as user code, so the user's code could define or overwrite names the tests rely on. This is acceptable for a screening flow, but it isn't tamper-proof.
- A first pass makes one extra synchronous HubSpot call, which can add up to 10 s on top of the Judge0 polling time.
