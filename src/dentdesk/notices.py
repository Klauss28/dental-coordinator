"""Fixed texts for patients in Italian, French and English: the price answer and the privacy
notice. The notice is a draft: a lawyer has to check it before the first real patient. Change
NOTICE_VERSION whenever its meaning changes, because consent is stored with the version."""

import sqlite3

from . import config

NOTICE_VERSION = "draft-2026-12-26"

UNITS = {
    "it": {"tooth": "a dente", "arch": "per arcata", "visit": "a visita", "item": "l'uno"},
    "fr": {"tooth": "par dent", "arch": "par arcade", "visit": "par visite", "item": "l'unité"},
    "en": {"tooth": "per tooth", "arch": "per arch", "visit": "per visit", "item": "each"},
}

_PRICE_ANSWER = {
    "it": (
        "Ecco i prezzi di listino di {clinic}:",
        "Sono prezzi indicativi. Il dentista prepara il preventivo personale dopo aver visto la "
        "radiografia.\nRisposta automatica dal listino. Privacy: {url}",
    ),
    "fr": (
        "Voici les tarifs de {clinic} :",
        "Ces prix sont indicatifs. Le dentiste prépare votre devis personnel après avoir vu la "
        "radiographie.\nRéponse automatique d'après le tarif. Confidentialité : {url}",
    ),
    "en": (
        "Here are the list prices of {clinic}:",
        "These prices are a guide. The dentist prepares your personal quote after seeing the "
        "X-ray.\nAutomatic answer from the price list. Privacy: {url}",
    ),
}


def price_answer(language: str, clinic_name: str, lines: list[str], url: str) -> str:
    start, end = _PRICE_ANSWER[language]
    body = "\n".join(f"• {line}" for line in lines)
    return f"{start.format(clinic=clinic_name)}\n{body}\n\n{end.format(url=url)}"


def privacy_url(clinic: sqlite3.Row, case: sqlite3.Row) -> str:
    return f"{config.base_url()}/privacy/{clinic['slug']}?lang={case['language']}"


# The page /privacy/<clinic>. {clinic}, {city}, {email}, {months} and {xray} are
# filled in; {xray} is the sentence for the way the clinic asks for X-rays.
PRIVACY_TITLE = {
    "it": "Informativa sulla privacy",
    "fr": "Politique de confidentialité",
    "en": "Privacy notice",
}
PRIVACY_DRAFT = {
    "it": "Bozza: un avvocato deve ancora controllarla. Questa versione usa solo dati inventati.",
    "fr": "Projet : un avocat doit encore le vérifier. Cette version n'utilise que des données "
    "fictives.",
    "en": "Draft: a lawyer still has to check it. This version uses made-up data only.",
}
PRIVACY_XRAY = {
    "it": {
        "link": "Per le radiografie usa il link privato che ti mandiamo: non passa da WhatsApp.",
        "chat": "Anche le radiografie che mandi nella chat passano da WhatsApp.",
    },
    "fr": {
        "link": "Pour les radiographies, utilisez le lien privé que nous vous envoyons : il ne "
        "passe pas par WhatsApp.",
        "chat": "Les radiographies que vous envoyez dans la conversation passent aussi par "
        "WhatsApp.",
    },
    "en": {
        "link": "For X-rays, use the private link we send you: it does not go through WhatsApp.",
        "chat": "X-rays that you send in the chat go through WhatsApp too.",
    },
}
PRIVACY = {
    "it": [
        (
            "Chi è responsabile",
            "{clinic}, {city}, Albania, decide come usare i tuoi dati. Per ogni domanda o "
            "richiesta scrivi a {email}.",
        ),
        (
            "Quali dati e perché",
            "Il tuo numero, il nome e i messaggi, per risponderti. Il trattamento che desideri e "
            "le radiografie, perché il dentista possa preparare il preventivo. Le date del "
            "viaggio e delle visite, per organizzare la cura.",
        ),
        (
            "Con quale base",
            "Usiamo i dati sulla salute solo con il tuo consenso esplicito. Puoi ritirarlo quando "
            "vuoi scrivendo a {email}. Senza radiografia possiamo darti solo i prezzi di listino.",
        ),
        (
            "Che cosa è automatico",
            "Se chiedi un prezzo puoi ricevere una risposta automatica dal listino. Nessun "
            "programma valuta la tua radiografia: la guarda il dentista.",
        ),
        (
            "Chi li vede",
            "Il personale della clinica, tenuto al segreto professionale, e chi gestisce il "
            "programma per conto della clinica. La chat passa da WhatsApp (Meta). {xray}",
        ),
        (
            "Dove e per quanto tempo",
            "La clinica è in Albania, fuori dall'Unione europea. Se una richiesta non diventa "
            "una cura, la clinica la cancella {months} mesi dopo il tuo ultimo messaggio. "
            "La cartella di una cura si conserva per il tempo richiesto dalla legge.",
        ),
        (
            "I tuoi diritti",
            "Puoi chiedere di vedere, copiare, correggere, cancellare, limitare o trasferire i "
            "tuoi dati, oppure opporti. Rispondiamo entro 30 giorni. Puoi anche rivolgerti al "
            "Garante per la protezione dei dati personali in Italia o al Commissario albanese "
            "(idp.al).",
        ),
        (
            "Minori",
            "Per chi non può dare il consenso da solo, scrive un genitore o il tutore.",
        ),
    ],
    "fr": [
        (
            "Qui est responsable",
            "{clinic}, {city}, Albanie, décide de l'utilisation de vos données. Pour toute "
            "question ou demande, écrivez à {email}.",
        ),
        (
            "Quelles données et pourquoi",
            "Votre numéro, votre nom et vos messages, pour vous répondre. Le traitement souhaité "
            "et les radiographies, pour que le dentiste prépare votre devis. Les dates du voyage "
            "et des rendez-vous, pour organiser les soins.",
        ),
        (
            "Sur quelle base",
            "Nous n'utilisons les données de santé qu'avec votre consentement explicite. Vous "
            "pouvez le retirer à tout moment en écrivant à {email}. Sans radiographie, nous ne "
            "pouvons donner que les prix du tarif.",
        ),
        (
            "Ce qui est automatique",
            "Si vous demandez un prix, vous pouvez recevoir une réponse automatique d'après le "
            "tarif. Aucun logiciel n'évalue votre radiographie : c'est le dentiste qui la regarde.",
        ),
        (
            "Qui les voit",
            "Le personnel de la clinique, tenu au secret professionnel, et le prestataire qui "
            "gère le logiciel pour la clinique. La conversation passe par WhatsApp (Meta). {xray}",
        ),
        (
            "Où et combien de temps",
            "La clinique est en Albanie, hors de l'Union européenne. La clinique supprime "
            "une demande sans suite {months} mois après votre dernier message. "
            "Le dossier d'un traitement est conservé le temps exigé par la loi.",
        ),
        (
            "Vos droits",
            "Vous pouvez demander à voir, copier, corriger, supprimer, limiter ou transférer vos "
            "données, ou vous opposer à leur utilisation. Nous répondons sous 30 jours. Vous "
            "pouvez aussi vous adresser à la CNIL en France ou au Commissaire albanais (idp.al).",
        ),
        (
            "Mineurs",
            "Pour une personne qui ne peut pas consentir seule, un parent ou le tuteur écrit.",
        ),
    ],
    "en": [
        (
            "Who is responsible",
            "{clinic}, {city}, Albania, decides how your data is used. For any question or "
            "request, write to {email}.",
        ),
        (
            "Which data and why",
            "Your number, name and messages, to answer you. The treatment you want and your "
            "X-rays, so that the dentist can prepare your quote. Your travel and visit dates, to "
            "plan the treatment.",
        ),
        (
            "On what basis",
            "We use health data only with your explicit consent. You can take it back at any time "
            "by writing to {email}. Without an X-ray we can only give you list prices.",
        ),
        (
            "What is automatic",
            "If you ask for a price, you may get an automatic answer from the price list. No "
            "software judges your X-ray: the dentist looks at it.",
        ),
        (
            "Who sees it",
            "The clinic's staff, bound by professional secrecy, and the company that runs the "
            "software for the clinic. The chat goes through WhatsApp (Meta). {xray}",
        ),
        (
            "Where and for how long",
            "The clinic is in Albania, outside the European Union. If a request does not become "
            "a treatment, the clinic deletes it {months} months after your last message. "
            "The record of a treatment is kept as long as the law requires.",
        ),
        (
            "Your rights",
            "You can ask to see, copy, correct, delete, limit or move your data, or object to its "
            "use. We answer within 30 days. You can also complain to the data protection "
            "authority of your country or to the Albanian Commissioner (idp.al).",
        ),
        (
            "Children",
            "For someone who cannot consent alone, a parent or legal guardian writes to us.",
        ),
    ],
}

# The bot says this when it has everything. Once the quote is sent, a waiting one is out of date.
QUOTE_COMING = {
    "it": (
        "Grazie! Il dentista sta preparando il suo preventivo personale: glielo invieremo "
        "appena è pronto."
    ),
    "fr": (
        "Merci ! Le dentiste prépare votre devis personnel. Nous vous l'enverrons dès "
        "qu'il sera prêt."
    ),
    "en": (
        "Thank you! The dentist is preparing your personal quote. We will send it to you as "
        "soon as it is ready."
    ),
}
