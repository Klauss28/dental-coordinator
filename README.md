# Dental coordinator

A patient coordinator for dental clinics in Tirana and Durrës that treat patients from Italy and France. Patients write on WhatsApp in their own language. The clinic works from a web desk.

**This is a first version with made-up patients only.** WhatsApp and the calendar are stand-ins on this computer. Do not put real patient data in it before the conditions in the [privacy policy draft](docs/privacy/privacy-policy-draft.md) are met.

## See it

```sh
python -m venv .venv
.venv/Scripts/python -m pip install -e ".[dev]"
.venv/Scripts/python -m dentdesk demo
```

On Linux or macOS the interpreter is `.venv/bin/python`.

The last command plays a story and prints each step: an Italian and a French patient ask for a price, send an X-ray, get a quote the dentist approved, and get their visit dates. Then it opens the desk on http://127.0.0.1:8050 and prints how to sign in. Every start begins again from zero, in `data/demo`.

Things to try there:

- Sign in as the dentist, open Demo Marta, change the quote and approve it.
- Approve Demo Giulia's aftercare reminder.
- Open "Patient's phone" to see what patients received, and write as a new patient.
- Sign in at the other clinic, `desk.durres`: none of these patients are there.

## How it works

| What | Who decides |
|---|---|
| List price ("how much is an implant?") | goes out at once, from the price folder a dentist approved |
| Every other reply | a person at the desk approves it |
| Personal quote | a dentist checks and approves it |
| Visit dates, aftercare reminders | a person at the desk approves them |
| X-rays | go straight to the desk; the app never reads them |

- **Price folder:** the clinic's prices with the words patients use for them. Each entry needs a dentist's approval; a changed entry needs it again. A question that matches nothing, a discount request or a mention of pain waits for the desk.
- **No AI model is used.** Patient words are matched by fixed rules, and an amount only ever comes from the price folder or the dentist.
- **Sending without approval is refused by the database itself,** not only by the pages.
- **Each clinic sees only its own patients.** Anything else is "not found".
- **One patient's data** can be exported and deleted from the case page.

The full design, with the security controls: [docs/design/first-version](docs/design/first-version/README.md).

## Real and stand-in

| Works | Stand-in or missing |
|---|---|
| desk, sign-in, price folder, quotes, visits, reminders | WhatsApp sending: messages land in a table, shown under "Patient's phone" |
| the WhatsApp webhook with its signature check | fetching pictures from WhatsApp: only the demo pictures |
| private upload link for X-rays | the clinic's calendar: a table, shown under "Calendar" |
| export and deletion of a patient | hosting, HTTPS, backups, WhatsApp templates after 24 hours |

## Start it empty

```sh
.venv/Scripts/python -m dentdesk serve
```

There is no page yet to add a clinic. `dentdesk add-user` adds a person to an existing one and asks for the password.

| Setting | Meaning |
|---|---|
| `DENTDESK_DB`, `DENTDESK_FILES` | where the database and the pictures are |
| `DENTDESK_BASE_URL`, `DENTDESK_HOSTS` | the public address, and which host names are accepted |
| `DENTDESK_SIMULATOR` | `1` shows "Patient's phone"; for demos only |
| `WHATSAPP_APP_SECRET`, `WHATSAPP_VERIFY_TOKEN` | WhatsApp webhook; without the secret it refuses everything |

## Tests

```sh
.venv/Scripts/python -m pytest -q
.venv/Scripts/python -m ruff check .
```

`tests/test_story.py` plays the whole flow through the real pages.
