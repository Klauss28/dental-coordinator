# Privacy policy: DRAFT

> **Draft of 2026-12-26. Not legal advice and not in force.** A lawyer who knows Albanian data protection law and the GDPR must check it before the first real patient. Until then the software holds made-up patients and pictures only.

Text in [square brackets] is filled in by each clinic.

## Part 1. The policy for patients

### Who is responsible

[Clinic name, address, NIPT, email, phone] decides why and how your data is used (the "controller"). [Company that runs the software] runs the software for the clinic, under a written contract, and may use your data only as the clinic tells it to (the "processor").

Data protection contact: [name, email]. Representative in the European Union: [name, address in Italy or France].

### What we collect

| Data | Why |
|---|---|
| Phone number, name, language | to answer you |
| Your messages | to answer you and prepare your quote |
| The treatment you want, how many teeth and where | to prepare your quote |
| X-rays and photos you send | so that the dentist can prepare your quote |
| Travel dates and visits | to plan your treatment |
| Your consent, with the time | to prove that you agreed |

Please don't send identity documents, card numbers or bank details in the chat. We don't ask for medicines, allergies or other illnesses here; the dentist talks about those with you directly.

### Why we may use it

- **Your health data** (X-rays, treatment, quote): because you explicitly agreed. [Lawyer: or because it is needed for care by a professional bound by secrecy; see part 3.]
- **Your contact details and dates**: because you asked for a quote or booked a treatment.

You can take your consent back at any time by writing to us. What was done before stays lawful. Without the X-ray and the treatment you want, we can only give you list prices.

### What is automatic

If you ask for a price, you may get an automatic answer from the clinic's price list. It is a list price, not a decision about you. A person reads your X-ray and prepares your personal quote. No software judges your X-ray or your health.

### Who sees it

- The staff of the clinic, bound by professional secrecy.
- [Company that runs the software], only to keep it running.
- WhatsApp (Meta) carries the chat. Meta says it keeps messages for up to 30 days to deliver them. For X-rays, use the private link we send you; it doesn't go through WhatsApp.
- [Hosting company, country.]
- [Google, if the clinic links Google Calendar: only the time and a case number, no name and no treatment.]

We don't sell your data or use it for advertising.

### Where it is

The clinic is in Albania, which is outside the European Union. The European Commission has not decided that Albania protects data as the EU does. You send us your data directly. The data is stored in [country; recommended: a data centre in the EU].

### How long we keep it

| Data | How long |
|---|---|
| Request that never became a treatment | [24] months after your last message |
| Treatment, X-rays and quote | [as long as the law requires for clinical records: lawyer to fill in] |
| Record of who opened your case | [24] months |
| Private upload link | 14 days |

After that the clinic deletes it.

### Your rights

You can ask to see your data, get a copy, correct it, delete it, limit its use, object, or move it to someone else. Write to [email]. We answer within 30 days, free of charge. If the law makes us keep a clinical record, we tell you which part and why.

You can complain to:

- Albania: Commissioner for the Right to Information and Protection of Personal Data, [idp.al](https://idp.al)
- Italy: Garante per la protezione dei dati personali, [garanteprivacy.it](https://www.garanteprivacy.it)
- France: CNIL, [cnil.fr](https://www.cnil.fr)

### Children

For a patient who cannot consent alone, a parent or legal guardian writes to us and gives the consent.

### If something goes wrong

If your data is lost or seen by someone who should not see it, and that is a risk for you, we tell the authority within 72 hours and we tell you.

## Part 2. What the clinic and the software do

What the first version already does is in the [design](../design/first-version/README.md#privacy-rules). In short: sign-in for everything, each clinic apart, every access recorded, nothing sent without approval, export and deletion of one patient, a private link for X-rays, nothing to outside services.

**Before the first real patient, all of these must be done:**

1. A lawyer has checked this policy, the consent text, and whether X-rays and quotes may go through WhatsApp at all.
2. A written contract between the clinic and the company that runs the software.
3. A data protection impact assessment. It becomes mandatory in Albania on 17 January 2027 where the risk is high, and health data with new technology probably is.
4. A decision on a data protection officer and on a representative in the EU.
5. The clinic's internal rules on health data, and a record of what is processed.
6. Hosting with HTTPS, encrypted disks and files, encrypted backups that are tested, and personal accounts for everyone.
7. The retention time for clinical records, from the lawyer or the Order of Dentists.
8. A plan for a data breach: who decides, who writes to the Commissioner within 72 hours.
9. Deleting old entries of the activity list after the retention time. Today the clinic sees which patients are past it and deletes them by hand; the activity list keeps case numbers and staff names without an end.
10. A WhatsApp message that could not be stored is asked for again. Today the app says "received" to WhatsApp first and stores it right after, so a full disk or a locked database would lose it.
11. The consent check looked at again: today fixed word rules read a "yes" in the chat, and ask again when in doubt. A button with the exact consent text would be stronger proof.
12. For each outside service (Meta, hosting, a language model, Google): a contract, the country, and an entry in this policy.

## Part 3. Sources and open points for the lawyer

Read on 2026-12-26. The Albanian texts were read in the Commissioner's English translation.

| Rule | Source |
|---|---|
| Health data is sensitive. It may be used with explicit consent, or for care under a contract with a health professional bound by secrecy | Law 124/2024, Article 9 ([text](https://idp.al/wp-content/uploads/2025/03/Law-no.124-2024.pdf)); GDPR, [Article 9](https://gdpr-info.eu/art-9-gdpr/) |
| What the patient must be told | Law 124/2024, Article 13; GDPR, [Article 13](https://gdpr-info.eu/art-13-gdpr/) |
| Tell the patient before collecting, or at the first contact | Guideline 2 of 30.04.2025, Article 7 ([text](https://idp.al/wp-content/uploads/2025/09/Guideline-No.02-30.04.2025-Health-Data-Protection.pdf)) |
| Answer requests within 30 days, 60 when complex | Law 124/2024, Article 12 |
| Breach: Commissioner within 72 hours | Law 124/2024, Article 29 |
| Impact assessment (Article 31) and prior consultation (Article 32) apply two years after publication, so from January 2027 | Law 124/2024, Article 101 |
| Data protection officer when large-scale health data is the core activity | Law 124/2024, Article 33 |
| Security: encryption, access control, a record of who saw and entered what, backups | Law 124/2024, Article 28; Guideline 2, Article 8 |
| Applications "such as WhatsApp" must not be used to pass on health data | Guideline 2, Article 4, point 4 |
| Fines up to 2 billion lek or 4% of yearly turnover | Law 124/2024, Article 94 |
| The GDPR also applies to a clinic outside the EU that aims at people in the EU. Signs: their language, their currency, tourism, advertising there | EDPB [Guidelines 3/2018](https://www.edpb.europa.eu/sites/default/files/files/file1/edpb_guidelines_3_2018_territorial_scope_after_public_consultation_en_1.pdf), section 2 |
| Representative in the EU, unless the processing is occasional, not large-scale health data, and low risk | GDPR, [Article 27](https://gdpr-info.eu/art-27-gdpr/) |
| No EU adequacy decision for Albania as of December 2026 | [Commissioner, 14.12.2026](https://idp.al/en/2026/12/14/dervishi-at-the-confindustria-albania-conference-an-eu-decision-on-data-protection-would-benefit-albanian-businesses-even-before-accession/) |
| No health information over WhatsApp where the law requires stricter systems; no card or ID numbers | [WhatsApp Business Messaging Policy](https://whatsappbusiness.com/policy/), section 3 |
| Meta keeps messages up to 30 days and acts as processor | [Meta, Cloud API data privacy](https://developers.facebook.com/documentation/business-messaging/whatsapp/data-privacy-and-security) |

**Open, not found or not certain:**

- How many years a private dental clinic in Albania must keep records and X-rays. The guideline (Article 5) only points to "specific legislation".
- Whether Guideline 2, Article 4 forbids a *patient* to send an X-ray to the clinic by WhatsApp, or only passing it on between professionals.
- Whether explicit consent or care under a contract is the better legal ground.
- Whether the French rule on certified health-data hosts (HDS, Code de la santé publique, L1111-8) reaches a clinic abroad. Only commercial sources were found.
- Whether WhatsApp treats a dental clinic as a restricted business. The policy restricts "medical and healthcare products"; it doesn't name dental services.
