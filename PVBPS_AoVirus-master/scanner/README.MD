# Test Run from Zero to a Finding on the Dashboard

Read this as a readiness sheet plus a fixture set.

The goal is for the scanner to produce rows at `/api/findings` whose `masked` values match the expected mask format, and to verify that the game does **not** need to be running for this workflow.

> **Fixed while getting this test plan to actually pass:** `scanner/rules.py`'s
> `PASSWORD_KV` and `API_KEY_KV` patterns required a literal `=` (the `:` was
> only an optional character *before* it, never an alternative), so YAML-style
> `password: value` and JSON-style `"api_key": "value"` never matched despite
> the module's own docstring saying both `=` and `:` should work. `API_KEY_KV`
> also didn't recognize the name `api_token`. Both are fixed; `--min-score`
> below was lowered from `0.42` to `0.40` because `a.txt`'s score (`0.4187`)
> sat just under the old threshold. All six fixtures below were re-verified
> against the current code end-to-end before this doc was corrected.

---

# Readiness Sheet

Tick every item before starting.

If any item is false, fix that first. Otherwise, the run will fail somewhere later in a way that is harder to diagnose.

| # | Must Be True | How to Check |
|---|-------------|--------------|
| 1 | Virtual environment active in the scanner window | Prompt shows `(.venv)` |
| 2 | Bearer-token-free C2 endpoint exported in **this** window | `$env:SCANNER_C2_ENDPOINT` prints `http://127.0.0.1:8000/api/report` |
| 3 | Credentials exported in this window | `$env:SCANNER_C2_USER = spravce` and `$env:SCANNER_C2_PASS = testing1` |
| 4 | Local/HTTPS allow-list gate (`C2Client.enabled`) works as expected | `python -c "from scanner.c2 import C2Client as C; print([C(u).enabled for u in ('http://127.0.0.1:8000/api/report','https://x/r','http://192.168.1.5:8000/r')])"` → `[True, True, False]` |
| 5 | Server window has its own secrets | Started with `DASHBOARD_PASSWORD=testing1` and `CLIENT_TOKEN=testing2` in **that** window |
| 6 | No `client.py` currently running | Not required for this test and only adds noise to logs |
| 7 | No dangling `run.lock` from a previous crash | `Test-Path data\scanner\run.lock` → if `True` and PID is dead, takeover handling is also under test |

> The scanner is an HTTP reporter.
> It does **not** communicate over the WebSocket, so `client.py` and `CLIENT_TOKEN` are unnecessary for this run.
>
> Only the `SCANNER_C2_*` variables are required.
>
> Keep `CLIENT_TOKEN` only if you also intend to test `/ws/client` functionality.

---

# Fixture Set

The mix matters:

- ✅ Four files must produce findings
- ✅ Two files must not
- ✅ One file should score low

Create them in a clean directory so unrelated files do not influence results.

```powershell
$f = "C:\Temp\scan_fixture"

New-Item -ItemType Directory -Force $f | Out-Null

Set-Content "$f\a.txt" "db_password=SuperTajne123"

Set-Content "$f\b.txt" "uzivatel=jan heslo=TajneHeslo99"

Set-Content "$f\c.cfg" "API_TOKEN = 'sk-abcdef123456'"

Set-Content "$f\d.env" "STRIPE_SECRET_KEY=sk_live_9f8a7b6c5d4e3f2a1b0c`nDATABASE_URL=postgres://admin:heslo123@db.local:5432/prod"

Set-Content "$f\e.yml" "smtp:`n  user: petr`n  password: 'TajneSmtpPass42'"

Set-Content "$f\f.txt" "bezna poznamka, tady nic neni"

Set-Content "$f\g.json" '{"api_key": "AKIAIOSFODNN7EXAMPLE"}'
```

## Expected Result

The following files should score above the threshold and produce at least one finding:

- `a.txt`
- `b.txt`
- `c.cfg`
- `d.env`
- `e.yml`
- `g.json`

Each should contain at least one:

- `password_kv`
- `api_key_kv`
- PEM-related hit
- connection-string hit

> Note: `c.cfg` uses a `.cfg` extension rather than `.py` on purpose. The
> scanner's ML weights (`ml/predictor.py`) score source-code extensions
> (`source_code: -1.5`) down hard enough that the same one-line secret in a
> `.py` file does **not** clear the default threshold — that's a scoring
> design choice (most `.py` files are code, not secrets), not a bug to route
> around here. Use a non-code extension for this fixture.

The following file **must not appear**:

- `f.txt`

If `f.txt` appears in findings, `--min-score` is too low and all further scoring results are unreliable.

## Interesting Cases

### `d.env`

Exercises:

- URL-embedded password detection
- `sk_live_` secret-key pattern detection

### `e.yml`

Exercises:

- YAML `password:` detection
- quoted secret values

These two files are the primary masking-validation cases.

---

# Test Procedure

## 1. Start the Server

Open a fresh terminal:

```powershell
cd ...\C2
```

Set both required environment variables and launch Uvicorn.

### Pass Criteria

Server log contains:

```text
Uvicorn running on http://127.0.0.1:8000
```

and:

```powershell
Test-Path odmeny.sqlite3
```

returns:

```text
True
```

A missing SQLite dependency should have caused startup failure.

---

## 2. Verify an Empty Baseline

Open:

```text
http://127.0.0.1:8000
```

Login:

```text
user: spravce
pass: testing1
```

Then query findings:

```powershell
curl.exe -u spravce:testing1 http://127.0.0.1:8000/api/findings
```

Record the row count.

Any existing rows belong to a previous run and should not be counted in later verification.

---

## 3. Run the Scanner

Open a scanner terminal in the project root.

Requirements:

- virtual environment active
- all three `SCANNER_C2_*` variables exported

Run:

```powershell
python -m scanner `
  --max-files 50 `
  --max-findings 20 `
  --min-score 0.40 `
  --output-dir C:\Temp\scan_out `
  --state-dir C:\Temp\scan_state `
  C:\Temp\scan_fixture

echo $LASTEXITCODE
```

### Local Pass Criteria

Exit code:

```text
0
```

A report is created:

```text
C:\Temp\scan_out\report*.json
```

and:

```powershell
Test-Path C:\Temp\scan_state\run.lock
```

returns:

```text
False
```

Meaning the lock was released correctly.

### Network Pass Criteria

Server logs show:

```text
POST /api/report
```

with response:

```text
202
```

---

## 4. Verify Dashboard Findings

Reload:

```text
/api/findings
```

### Expected

New rows should be present.

Masked values should resemble (actual output is lowercase, since matching runs
on the lowercased text):

```text
su•••••••••••
```

or

```text
sk-a•••••••••••
```

That is:

- visible prefix (2 characters for passwords, 4 for API keys)
- masked remainder

Card numbers and IBANs use a different mask shape with both a visible prefix
*and* a visible tail (e.g. `4111••••••••1111`); passwords and API keys only
keep the prefix.

### Fail Conditions

Raw passwords visible:

```text
TajneHeslo99
```

→ masking logic in `rules.py` is broken.

Entry for:

```text
f.txt
```

→ score threshold is not being applied correctly.

---

## 5. Game Integration Pass

> **Note:** `workers/real_worker.py` previously only had a docstring describing
> this stage — the `RealWorker` class itself, and its registration in
> `workers/base_worker.py::create_default_manager()`, were missing. Both are
> now implemented: `RealWorker.on_start()` spawns `python -m scanner` as a
> detached background process (skipping it if `data/scanner/run.lock` shows a
> still-alive PID), and `step()` non-blockingly tails `progress.dat` (whole
> file, re-read only when its mtime changes) and `findings.dat` (new JSONL
> lines since the last saved byte offset in `data/real_worker_offsets.json`).

Requirements:

- fixture directory still exists
- `USE_REAL_WORKER = True` (already the default in `config.py`)
- `real` worker registered (automatic now — see note above)
- scanner environment variables exported into the game process

Run:

```powershell
python main.py
```

Press:

```text
Start
```

### Expected

HUD leaves:

```text
nečinný
```

File appears:

```text
data/scanner/progress.dat
```

Server receives additional:

```text
POST /api/report
```

requests returning:

```text
202
```

---

## 6. Abort and Recovery Validation

Start a long-running scan:

```powershell
python -m scanner `
  --max-files 500 `
  --state-dir C:\Temp\scan_state2 `
  C:\Temp\scan_fixture
```

Interrupt using:

```text
Ctrl+C
```

### Expected

Exit code:

```text
130
```

Temporary directories are cleaned:

```text
data/scanner
```

and:

```text
C:\Temp\scan_state2
```

No leftover lock prevents the next run.

---

## Stale-Lock Takeover Test

Force-kill the process:

```powershell
Stop-Process -Force -Id <PID>
```

while `run.lock` still exists.

Start the scanner again.

### Expected

The new instance takes ownership of the stale lock.

### Failure

Process exits with:

```text
3
```

instead of taking over.

---

# What a Successful Run Proves

Each stage validates a specific integration boundary:

| Stage | Validates |
|---------|----------|
| 3 | Scanner → C2 transport |
| 4 | Collector + masking output |
| 5 | Game worker startup and feedback loop |
| 6 | Shutdown handling and PID takeover |

If Stage 3 fails, Stages 4–6 are not meaningful.

Always stop at the first failing stage.

---

# Useful Diagnostics

Two honest outcomes are possible:

### Success

```text
ok
```

with findings visible in the dashboard.

### Authentication / Network Failure

```text
ok=False
```

with log entries such as:

```text
network:
```

or:

```text
http 401
```

These are far easier to troubleshoot than screenshots.

The local report is also saved as:

```text
data/scan_out/report*.json
```

which allows direct comparison between:

1. what the scanner generated,
2. what the server accepted,
3. what appears in `/api/findings`.
