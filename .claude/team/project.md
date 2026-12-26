---
stream: dental-coordinator
project_type: web
ticket_system: mkos
github_issues: off
merge_policy: on-request
trunk_branch: main
default_mode: full
qa_dir: .claude/qa
generated: 2026-12-26
---

# Project profile for the engineering team

## What this software is

A patient coordinator for dental clinics in Tirana and Durrës with Italian and French patients. Patients write on WhatsApp; the clinic works from a web desk. "Working" means: nothing reaches a patient without an approval, one clinic never sees another's patients, and every amount comes from the clinic. The rules are in `docs/design/first-version/README.md`.

## Ticket system

- **Tracker:** mkos (through the `shtabi` MCP server; project slug `dental-coordinator`)
- **Workflow states:** in progress = `claim_task`, in review = `submit_for_review`, QA = stay in review, done = `complete_task` after the merge
- **Acceptance criteria live in:** the task details and the design document

## Branch and PR conventions

- **Trunk:** main
- **Before any work:** pull first (`git fetch --all --prune`, `git pull --ff-only`), then look at the newest remote branches and open pull requests. An agent with a `Base commit:` in its brief stays on that commit.
- **Branch pattern:** `feature/<short-description>`
- **Pull requests:** one for the whole project for the first version; later one per task
- **PR tool:** gh. The repository is private. Still no real data, secrets or private notes in it.
- **Commits:** plain short sentences, in the owner's name, no co-author or "Generated with" line
- **Writing style:** plain short sentences

## External PR review

No automated PR reviewers.

## Models

No overrides.

## Human approval and notification

- **Merge policy:** on-request. The team merges only when the owner says so.
- **Notify via:** report in session only

## Build and run

```sh
python -m venv .venv
.venv/Scripts/python -m pip install -e ".[dev]"
.venv/Scripts/python -m dentdesk serve     # http://127.0.0.1:8050
```

- **In a worktree** there is no `.venv`. Use the main one by its full path, `<main checkout>/.venv/Scripts/python.exe`, from the worktree's root; pytest finds `src` of the worktree by itself. To run the app from a worktree, set `PYTHONPATH=src`, your own `DENTDESK_DB` and your own `--port`.
- **Prerequisites:** none. No key, no account, no network.

## Verification commands

```sh
.venv/Scripts/python -m pytest -q
.venv/Scripts/python -m ruff check .
.venv/Scripts/python -m ruff format --check .
```

Run tests and lint at the same time. Keep the suite quick: no test may use the network or sleep.

## Environments

| Environment | How to reach it | How to create / reset |
| ----------- | --------------- | --------------------- |
| local | http://127.0.0.1:8050 | delete your own test database, then the demo |

No preview, no staging.

## How QA exercises this project

Browser on the running desk with demo data, at desktop and phone width; HTTP probes for the webhook, the sign-in, the separation of clinics and the upload page. Use a database and a port of your own.

## Contract between the parts

- `db.py` is the schema and holds the last guards as triggers. Don't weaken a trigger to make something pass; ask.
- Functions that write don't commit. The route wraps the whole action in `with db:`. Exceptions say so in their docstring.
- `cases.get(db, user.clinic_id, case_id)` comes first in every route that touches a case. It answers 404 for a foreign case. Never read a case, file, quote or visit by its ID alone.
- Only `outbox.py` sends. Never write `status = 'sent'` or insert into `deliveries` anywhere else.
- `audit.record` for every action in `audit.ACTIONS`. No names, phones or text in it.
- `config.now()`, `config.today()` and `config.stamp()` are the only clock.
- A successful POST redirects with 303 to a page with `?done=<key>` from `web/render.py`. A refused one shows the page again with `error=` and status 400 or 409, and keeps what the person typed.
- Routes that only a dentist may use depend on `auth.dentist_only`.
- New routes are closed by default: `app.py` lists the few public prefixes.
- No JavaScript and no inline style: the content policy blocks both. Classes are in `web/static/style.css`; add your own at the end, under a comment with the part's name.

## Conventions and gotchas worth knowing

- Made-up data only. Names start with "Demo", phone numbers have zeros, addresses use `example.test`.
- Money is a whole number of euro cents.
- Italian and French texts must be natural, polite ("Lei", "vous"), and correct with accents.
- The interface is in English, in words a receptionist understands.
- "Desk" is the clinic's side, "patient" the other. Don't use other words for them.
