# Grade Tracker

Track weighted course grades, work out what you need on the rest of the term, and
keep an honest GPA. A single Flask app, a SQLite file, and no build step.

## What it does

- **Weighted rollups.** Weight every assignment (a 30% final, a 5% quiz) or leave
  weights blank to average inside categories, with categories sharing the course
  equally. The app tells you which rule a course is using.
- **"What do I need?"** Solves for the average percent required on your remaining
  graded work to hit a target letter, and says plainly when a target is already
  secured or out of reach.
- **What-if calculator.** Try a score on a hypothetical assignment and see the new
  course grade, letter and range before committing it.
- **GPA.** Credit-weighted, per term and cumulative, on a scale you choose
  (common US, plus/minus, strict, or your own bands).
- **Grade range.** Every course shows the best and worst case once outstanding
  work lands, so a "current" grade never quietly assumes ungraded work doesn't count.
- **Trends.** A sparkline of how the course grade moved as work was graded.
- **Bulk entry.** Paste `88, 92, 95` to add a run of assignments at once.
- **Backup.** JSON export/import and CSV export, because your grade data should
  not be trapped in an app.

## Running it

```bash
python -m venv .venv
.venv/bin/pip install -r requirements.txt      # Windows: .venv\Scripts\pip
.venv/bin/python app.py                        # http://127.0.0.1:5000
```

The database is created on first run at `instance/grades.db`. Set `GRADE_TRACKER_DB`
to point somewhere else.

No account yet? Register, then hit **Load sample data** for a realistic semester
(4 courses, weighted finals, a target GPA) to explore with.

## Configuration

| Variable | Default | Notes |
| --- | --- | --- |
| `SECRET_KEY` | random per boot | **Set this in production** or sessions reset on restart. |
| `GRADE_TRACKER_DB` | `instance/grades.db` | SQLite file location. |
| `PORT` | `5000` | Used by `python app.py`. |
| `COOKIE_SECURE` | `0` | Set to `1` when serving over HTTPS. |

## Tests

```bash
.venv/bin/python -m pytest tests -q     # 80 tests: grading engine + HTTP API
.venv/bin/python tests/check_js_brackets.py
```

The engine tests are the interesting ones: they pin the arithmetic for weighted
and categorical rollups, grade ranges, the required-score solve, credit-weighted
GPA and term ordering. The API tests cover auth, CSRF, ownership isolation
between accounts, validation, export/import round trips and the demo data.

`check_js_brackets.py` is a deliberate stopgap — the front end is plain ES modules
with no build step, and this catches gross syntax damage without a JS toolchain.

## How the grading works

A course percent is built from one of two modes, detected automatically:

**Weighted** — when *every* assignment has an explicit weight, the course is the
weighted blend of item percents. Weights are relative (1 and 3 means a quarter and
three quarters), not required to sum to 100.

**Categorical** — otherwise, items are averaged inside each category (honouring
weights within a category when they are all set) and each category takes an equal
share of the course.

Scores always normalise against the maximum, so 18/20 counts exactly like 90%.
The *current* grade reflects graded work only; `best`/`worst` bracket the outcome
once outstanding work lands. Both fall out of the same linear model
`(known + x·open) / total`, which is what makes the required-score answer exact
rather than an estimate — and why "secured" and "impossible" are reported instead
of a misleading number.

GPA is credit-weighted and leaves ungraded courses out until they have a score.

## Layout

```
app.py        application factory, page routes, JSON API
grading.py    pure grading engine -- no Flask, no SQL, fully unit tested
db.py         schema, migrations, queries, payload assembly
security.py   password hashing, CSRF, login throttling, route guards
templates/    Jinja pages (base + dashboard, course, settings, auth, error)
static/       one stylesheet, four ES modules, no build step
tests/        pytest suite for the engine and the HTTP layer
```

## Deploying

The `Procfile` runs gunicorn. Two things to get right:

1. **Set `SECRET_KEY`.** Without it a new key is generated on every boot and
   everyone is signed out.
2. **Persist the database.** SQLite lives in the container filesystem on most
   platforms, so mount a volume at `instance/` or point `GRADE_TRACKER_DB` at one.
   If your platform has no persistent disk, export a backup from Settings instead.

`GET /healthz` returns `{"status": "ok"}` for platform health checks.

## Security notes

- Passwords use scrypt via `werkzeug.security`; the plaintext is never stored or logged.
- The session is rotated on sign-in (fixation defence) and every mutating request
  requires a CSRF token matching the session.
- Login attempts are throttled per (IP, username): 8 failures in 5 minutes, then
  a 429. The counter is in-process, so it resets on restart and is not shared
  between workers — put a real rate limiter in front for a public deployment.
- Every query is parameterised, and every course/assignment lookup is scoped to
  the signed-in user; the API tests assert another account cannot read or mutate
  them.
- The front end never assigns `innerHTML` to server data, so course titles and
  assignment names cannot inject markup.

## Screenshots
![Dashboard](dashboard.png)
![Required score solver](solver.png)

## What I learned
While taking these screenshots, I found that course pages showed "Not found" on the live demo. The front end was requesting `/api/courses/<id>/detail`, but the Flask route was `/api/courses/<id>`. Passing backend tests don't prove the pages work, so I now also click through the app in the browser.


