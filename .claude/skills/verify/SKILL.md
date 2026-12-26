---
name: verify
description: How to run and check the dental coordinator end to end - the tests, the one-command demo, what to look at in the browser, new input worth trying, and the limits. Use after any change to this project, before a commit or pull request, and when asked to verify, test, or check that it works. The general method is the shtabi:verify skill.
---

# Verify the dental coordinator: the project's details

If the `shtabi:verify` skill is available, follow it and take the details from here. If it isn't, do the sections below in order, try new input for your change including cases that must fail, and report what ran and what was skipped.

**Working means:** nothing reaches a patient without an approval, one clinic never sees another's patients, and every amount comes from the price folder or the dentist.

## The right copy

pytest finds the `src` folder next to it, so run it from the root of the copy you changed. A worktree has no `.venv`: call the main checkout's Python by its full path. To run the app from a worktree, set `PYTHONPATH` to that copy's `src`.

## Tests (under a minute)

The groups don't depend on each other. Run them at the same time:

```sh
.venv/Scripts/python -m pytest -q tests/test_shell.py tests/test_outbox.py
.venv/Scripts/python -m pytest -q tests/test_desk_*.py
.venv/Scripts/python -m pytest -q tests/test_clinic_*.py
.venv/Scripts/python -m pytest -q tests/test_patient_*.py
.venv/Scripts/python -m pytest -q tests/test_story.py
.venv/Scripts/python -m ruff check .
.venv/Scripts/python -m ruff format --check .
```

`test_story.py` plays the whole flow through the signed webhook, the upload page and the desk's own forms. `python -m pytest -q` runs everything one after the other, and also a new test file that no group names.

## The running app

Work in a throwaway folder, because the demo writes to `data/demo` below the folder you start it in, and use a port of your own:

```sh
cd "$(mktemp -d)" && PYTHONUTF8=1 PYTHONPATH=<copy>/src <main checkout>/.venv/Scripts/python.exe -u -m dentdesk demo --port 8061
```

It prints the story, then the address and how to sign in. Stop it when done. `--no-serve` ends after the story.

In the browser, at 1280 px and at 375 px wide: the board, all cases, the calendar, the price folder, settings, activity, "Patient's phone", the privacy page and an upload link. Nothing sticks out sideways (`document.documentElement.scrollWidth <= innerWidth`), and the console has no errors.

By hand: approve Demo Marta's quote as the dentist and see it on "Patient's phone". The desk user has no approve button for a quote. At the other clinic (`desk.durres`) none of the Tirana cases exist.

## New input worth trying

- **Prices:** a price question hidden in a friendly message, in Italian and French; with pain in the same message; with a request for a discount; about two treatments; about one that is not in the folder. Only a plain question about an approved entry gets an answer by itself.
- **Quotes:** two dentists at once, a change after the page was opened, an amount with a comma, a line without a price.
- **Pictures:** a file that is not a picture, one that is too large, an upload link that ended.
- **Dates:** a visit moved after a reminder was drafted, and a visit across the change to summer time.

## Limits

- Never test on `data/` or on a desk that is already running on port 8050.
- Made-up patients, phone numbers and pictures only.
- Real WhatsApp and a real calendar are never called, so they are not covered. Say so in the report.
