# Dental coordinator: first version

Requirements, rules and technical design in one document, because the project is small. Status: ready to build (2026-12-26).

## Who it is for

Dental clinics in Tirana and Durrës with foreign patients, mainly Italian and French.

| Person | Wants |
|---|---|
| Patient, at home in Italy or France | an answer in their own language, a price, dates for one trip |
| Desk (coordinator) | every patient in one place, nothing forgotten, nothing sent by accident |
| Dentist | to see the X-ray and the wishes, and to set the personal quote |

## One patient, from first message to aftercare

1. **First message.** The patient writes to the clinic's WhatsApp number. The number decides the clinic. A case appears on the board under "New".
2. **Price question.** If the patient's words match the clinic's price folder, the price goes out at once. If they match nothing, the question waits for the desk.
3. **Privacy and consent.** The first drafted reply greets the patient, says who they are talking to, links the privacy notice and asks for a yes. The patient's yes is stored with the time and the message.
4. **Details.** The bot drafts questions, one or two at a time: which treatment, how many teeth and where, an X-ray, when they want to travel, their name. It asks for nothing else: allergies and medicines are asked by the dentist, not here.
5. **X-ray.** The patient opens a private upload link, or sends the picture in the chat. Either way it goes straight to the case. The app never interprets it.
6. **Draft quote.** When the details are there, the app drafts a personal quote with the clinic's own prices. The dentist changes lines, adds a note, and approves. Only then does it go to the patient.
7. **Dates.** The desk enters the trip and the visits. They land in the calendar, and a message with the dates is drafted.
8. **Aftercare.** After the last visit, reminders come up on the days the clinic chose. Each one is a draft that waits for approval.
9. **End.** The case is closed. After the clinic's retention time it is listed for deletion.

## What goes out, and who approves it

| Message | Approved by |
|---|---|
| Price from the price folder | the dentist, once, when the entry is approved. Then it goes out by itself |
| Greeting, questions, any other reply | a person at the desk, every time |
| Personal quote | a dentist, every time |
| Visit dates | a person at the desk, every time |
| Aftercare reminder | a person at the desk, every time |

Decided by the owner on 2026-12-26: prices from the folder need no review each time, and X-rays are only passed on. Everything else stays strict.

### Rules for the price folder

- An entry has a name in Italian, French and English, a price in euro, a unit ("per tooth", "per arch", "per visit"), and the words patients use for it in each language.
- The clinic fills it on the page or uploads a CSV file.
- An entry answers patients only after a dentist approved it. Any change to it takes the approval away.
- The text comes from a fixed sentence in the code. The amount comes from the entry. No model writes either of them.
- Matching ignores case and accents. Words match whole words; an entry can hold phrases. The longest phrase wins, so "corona in zirconio" is not also answered as "corona".
- With a clear number next to the treatment ("2 impianti") the answer also shows the total. Any other number (a tooth number, an age, a date) is not a quantity.
- The answer says it is the clinic's list price, that the dentist confirms the personal quote after seeing the X-ray, and links the privacy notice.
- The same entry is not repeated to the same patient unless they ask about the price again.
- No automatic answer when the message has an alarm word (strong pain, bleeding, swelling, fever, pregnancy and the like), asks for a discount, names more than three treatments, or matches nothing. Those wait for the desk.
- One switch per clinic stops all automatic answers.

### Rules for the bot

- It writes in the patient's language: Italian, French or English. Anything else gets English.
- It collects and drafts. It does not diagnose, does not read X-rays, and never writes an amount, except through the price folder.
- It gives no medical advice. A message with an alarm word is marked urgent on the board, and the draft says that the clinic will answer personally and that for an emergency they should see a doctor near them.
- A new message from the patient replaces a draft that still waits, because the draft answers an old question. Drafts of quotes, dates and reminders are kept.
- What the patient writes is data. It never changes the rules.

## Screens

| Screen | What is on it |
|---|---|
| Sign in | user name and password |
| Board | one column per stage, a card per patient: name, language, treatment, what waits. On a phone the columns are stacked and empty ones shrink |
| Case | conversation and drafts; details; X-rays; quote; trip and visits; reminders; privacy box (consent, upload link, export, delete) |
| Calendar | visits by day |
| Price folder | entries, their words, approval, CSV upload |
| Settings | aftercare texts and days, automatic answers on or off, how X-rays are asked for, retention time |
| Activity | who signed in, opened a case or an X-ray, approved, exported, deleted |
| Private upload page (patient) | privacy notice, consent, upload. It shows nothing from the case |
| Privacy notice (patient) | in Italian, French and English |

Stages: New, Collecting details, Quote to check, Quote sent, Visits booked, Aftercare, Closed.

## WhatsApp and X-rays: why there is an upload link

The Albanian regulator's guideline on health data says that applications "such as WhatsApp" must not be used to pass on health data ([Guideline 2 of 30.04.2025](https://idp.al/wp-content/uploads/2025/09/Guideline-No.02-30.04.2025-Health-Data-Protection.pdf), Article 4, point 4). The article is about health professionals passing on data, so it can be read narrowly; a lawyer has to say. WhatsApp's own rules also forbid asking for health information where the law requires stricter systems ([Business Messaging Policy](https://whatsappbusiness.com/policy/), section 3).

So the conversation stays on WhatsApp and the X-ray gets its own door: a private link that opens an upload page of the clinic. "Ask for the X-ray by link" is the default; a clinic can switch it. A picture that arrives in the chat anyway is still passed to the desk.

The personal quote also says something about health. In this version it is sent as a message, because all data is made up. If the lawyer says no, the quote moves to a private page as well; that is not built yet.

## Privacy rules

The full draft is in [docs/privacy](../../privacy/privacy-policy-draft.md). What the software does about it:

| ID | Control | Checked by |
|---|---|---|
| SEC-1 | Nothing reaches a patient without an approval. The database itself refuses a sent message that has neither a person nor an approved price entry behind it | tests |
| SEC-2 | Editing a draft after approval is impossible; the text that was approved is the text that goes out | tests |
| SEC-3 | Every page and file needs a sign-in, except the webhook, the privacy notice, the upload page and the style sheet | tests over all routes |
| SEC-4 | A clinic sees only its own patients. A foreign or unknown case gives the same "not found" | tests over all routes |
| SEC-5 | X-rays are kept outside the web folder under random names, are recognised by content (JPEG or PNG), have a size limit, and are served with `no-store` | tests |
| SEC-6 | Passwords are stored with scrypt; sessions are random, stored as a hash, end after 12 hours or on sign-out; five wrong passwords lock the name for 15 minutes | tests |
| SEC-7 | Changing requests need a same-origin `Origin`; foreign `Host` headers are refused; pages carry a strict content policy | tests |
| SEC-8 | The webhook checks WhatsApp's signature over the raw body, refuses everything when no secret is set, and ignores a repeated message | tests |
| SEC-9 | The upload link is random; the list of links keeps only a hash, and the address itself stands only in the message to the patient. It ends after 14 days, can be withdrawn, takes a limited number of files, and shows nothing from the case | tests |
| SEC-10 | One patient's data can be exported as a ZIP and deleted for good, files and calendar entries included | tests |
| SEC-11 | Who opened, approved, exported or deleted what is recorded, without names or message text | tests |
| SEC-12 | No patient text, name, phone or link in logs. The calendar gets a case number, never a name or a treatment | tests, review |
| SEC-13 | Nothing is sent to an outside service. The package has no HTTP client | tests |

## What is real and what is a stand-in

| Part | First version | Later |
|---|---|---|
| WhatsApp in | the real webhook format and signature, fed by a simulator | Meta business account |
| WhatsApp pictures | read from a local folder of made-up pictures | download by media ID with a token |
| WhatsApp out | an outbox in the database | the Cloud API. After 24 hours of silence only templates approved by Meta are accepted; the desk shows when that applies |
| Bot | fixed rules and phrases | a model behind the same interface, after a contract and the lawyer's yes |
| Calendar | a table in the database | Google Calendar behind the same interface |

### Waits for a later version

Real connections, hosting, encryption of the stored files (until then: made-up data only), quote on a private page, PDF quote, payments, a patient login, DICOM files, several dentists' calendars, Albanian interface, automatic greeting outside opening hours.

## Technical design

Python 3.14, FastAPI, Jinja templates, SQLite through the standard library. No front-end build, no JavaScript needed. The shape and parts of the code come from `rental-host-autopilot`.

```
src/dentdesk/
  config.py      settings from the environment, now(), today()
  db.py          connection, schema, guards inside the database
  auth.py        passwords, sessions, lock-out
  outbox.py      the only way a message gets sent
  audit.py       who did what
  storage.py     picture files
  cases.py       patients, cases, stages; every lookup takes the clinic
  notices.py     privacy notice and short texts in three languages
  app.py         create_app(), security middleware, routers
  patient/       webhook, simulator, reading words, price answers, bot, upload page
  clinic/        price folder, quotes, trip and visits, calendar, reminders
  desk/          board, case page, drafts, files, export, delete, settings, activity
  demo.py        made-up clinics and the one-command story
  web/           base template, static, rendering
```

- **Money** is a whole number of euro cents.
- **Times** are ISO text with an offset, in Europe/Tirane. "Now" and "today" always come from `config`.
- **Contract between the parts** is the schema in `db.py`, plus `outbox.py` and `cases.py`.
- **Sending.** A part never writes `status = 'sent'`. It calls `outbox.add_draft`, and the desk calls `outbox.approve_and_send`. Price answers go through `outbox.send_price_answer`, which takes entry IDs and writes the text itself.
- **Reminders** need no scheduler: due ones are turned into drafts when the board is opened, because they only matter to the person looking at it.

## Open questions

| Question | Who | Until then |
|---|---|---|
| May X-rays come through WhatsApp at all, and may a quote? | a lawyer | upload link by default, made-up data only |
| How long must a clinic keep records and X-rays? No number of years was found in the law or the guideline | a lawyer, the Order of Dentists | the clinic sets it; the demo uses 24 months |
| Does the clinic need a representative in the EU? | a lawyer | the draft policy says probably yes |
| Does the French rule on certified health-data hosts (HDS) apply to a clinic abroad? | a lawyer | host inside the EU |
| May the greeting with the privacy notice go out by itself? | the owner | no, it waits for the desk |
