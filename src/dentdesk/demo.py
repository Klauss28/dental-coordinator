"""Made-up clinics, people and prices. No real clinic, patient, price list or phone number.

`fill` writes the clinics with their price folders and aftercare texts, and no patients. The
patients come in through the front door: see the demo story."""

import sqlite3

from . import auth, config

# For the made-up accounts below, in demos and tests only.
DEMO_PASSWORD = "demo-desk-2026"  # noqa: S105

CLINICS = [
    ("demo-tirana", "Demo Dental Tirana", "Tirana", "privacy@tirana.example.test", "100000000001"),
    ("demo-durres", "Demo Dental Durrës", "Durrës", "privacy@durres.example.test", "100000000002"),
]
# username, clinic, name, role
USERS = [
    ("dentist.tirana", "demo-tirana", "Dr. Demo Arta", "dentist"),
    ("desk.tirana", "demo-tirana", "Demo Blerina", "desk"),
    ("dentist.durres", "demo-durres", "Dr. Demo Genti", "dentist"),
    ("desk.durres", "demo-durres", "Demo Dorina", "desk"),
]
# code, unit, euro cents, names (it, fr, en), words (it, fr, en)
PRICES = [
    (
        "implant",
        "tooth",
        45000,
        ("Impianto in titanio", "Implant en titane", "Titanium implant"),
        ("impianto, impianti, impianto dentale", "implant, implants", "implant, implants"),
    ),
    (
        "zirconia-crown",
        "tooth",
        22000,
        ("Corona in zirconio", "Couronne en zircone", "Zirconia crown"),
        (
            "corona in zirconio, corone in zirconio, capsula, capsule",
            "couronne en zircone, couronnes en zircone, couronne zircone",
            "zirconia crown, zirconia crowns",
        ),
    ),
    (
        "ceramic-crown",
        "tooth",
        15000,
        ("Corona in ceramica", "Couronne en céramique", "Ceramic crown"),
        (
            "corona, corone, corona in ceramica, corone in ceramica",
            "couronne, couronnes, couronne en céramique, couronnes en céramique",
            "crown, crowns, ceramic crown",
        ),
    ),
    (
        "veneer",
        "tooth",
        25000,
        ("Faccetta estetica", "Facette esthétique", "Veneer"),
        ("faccetta, faccette", "facette, facettes", "veneer, veneers"),
    ),
    (
        "all-on-4",
        "arch",
        390000,
        ("All-on-4 con protesi", "All-on-4 avec prothèse", "All-on-4 with bridge"),
        ("all on 4, all on four", "all on 4, all on four", "all on 4, all on four"),
    ),
    (
        "whitening",
        "visit",
        12000,
        ("Sbiancamento", "Blanchiment", "Whitening"),
        ("sbiancamento, sbiancare", "blanchiment, blanchir", "whitening"),
    ),
]
AFTERCARE = [
    (
        1,
        "Buongiorno, qui è la clinica. Come si sente oggi dopo la cura? Se ha dolore forte, "
        "gonfiore o febbre ci scriva subito.",
        "Bonjour, ici la clinique. Comment vous sentez-vous aujourd'hui après les soins ? En cas "
        "de forte douleur, de gonflement ou de fièvre, écrivez-nous tout de suite.",
        "Hello, this is the clinic. How do you feel today after the treatment? If you have strong "
        "pain, swelling or a fever, write to us right away.",
    ),
    (
        14,
        "Buongiorno, sono passate due settimane dalla cura. Va tutto bene? Se ha domande siamo "
        "qui.",
        "Bonjour, deux semaines ont passé depuis les soins. Tout va bien ? Si vous avez des "
        "questions, nous sommes là.",
        "Hello, it has been two weeks since your treatment. Is everything fine? If you have "
        "questions, we are here.",
    ),
    (
        180,
        "Buongiorno, sono passati sei mesi dalla cura: è un buon momento per un controllo. Vuole "
        "fissare una data?",
        "Bonjour, six mois ont passé depuis les soins : c'est le bon moment pour un contrôle. "
        "Voulez-vous fixer une date ?",
        "Hello, it has been six months since your treatment: a good time for a check-up. Would you "
        "like to pick a date?",
    ),
]


class NotEmptyError(Exception):
    pass


def fill(db: sqlite3.Connection, approve_prices: bool = True) -> None:
    """Fill an empty database. With approve_prices the dentist has approved the whole folder."""
    if db.execute("SELECT 1 FROM clinics LIMIT 1").fetchone():
        raise NotEmptyError("The database already has clinics in it. Nothing was changed.")
    password_hash = auth.hash_password(DEMO_PASSWORD)
    with db:
        ids = {}
        for slug, name, city, email, number in CLINICS:
            ids[slug] = db.execute(
                """INSERT INTO clinics (slug, name, city, email, wa_number_id)
                   VALUES (?, ?, ?, ?, ?)""",
                (slug, name, city, email, number),
            ).lastrowid
        dentists = {}
        for username, slug, name, role in USERS:
            user_id = db.execute(
                """INSERT INTO users (clinic_id, username, name, role, password_hash)
                   VALUES (?, ?, ?, ?, ?)""",
                (ids[slug], username, name, role, password_hash),
            ).lastrowid
            if role == "dentist":
                dentists[slug] = user_id
        for slug, clinic_id in ids.items():
            for code, unit, cents, names, words in PRICES:
                # The second clinic is a little cheaper, so a mix-up between clinics shows.
                amount = cents if slug == "demo-tirana" else cents - 2000
                db.execute(
                    """INSERT INTO prices (clinic_id, code, unit, price_cents, name_it, name_fr,
                       name_en, words_it, words_fr, words_en)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (clinic_id, code, unit, amount, *names, *words),
                )
            if approve_prices:
                db.execute(
                    "UPDATE prices SET approved_by = ?, approved_at = ? WHERE clinic_id = ?",
                    (dentists[slug], config.stamp(), clinic_id),
                )
            db.executemany(
                """INSERT INTO aftercare_rules (clinic_id, days_after, text_it, text_fr, text_en)
                   VALUES (?, ?, ?, ?, ?)""",
                [(clinic_id, *rule) for rule in AFTERCARE],
            )
