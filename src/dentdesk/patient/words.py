"""Finding the clinic's price entries, a language and alarm words in what a patient writes.

Fixed rules, no model. Text is compared without case and accents, on whole words. Whatever a
patient writes is data: nothing in here follows an instruction found in a message."""

import re
import sqlite3
import unicodedata
from dataclasses import dataclass

# Written in the note of a message the app could not read, and read back by the bot.
NOT_READABLE = "The patient sent something that is not text or a picture the app could store."


@dataclass(frozen=True)
class Match:
    price_id: int
    quantity: int | None  # only a clear number next to the treatment
    phrase: str  # the words that matched, normalised


@dataclass(frozen=True)
class Found:
    matches: list[Match]
    ambiguous: bool  # a phrase that belongs to two entries was used; neither was matched


def normalise(text: str) -> str:
    """Lower case, no accents, apostrophes, hyphens and punctuation as single spaces."""
    text = unicodedata.normalize("NFKD", str(text).lower())
    text = "".join(char for char in text if not unicodedata.combining(char))
    text = text.replace("œ", "oe").replace("æ", "ae").replace("ß", "ss")
    return " ".join(re.sub(r"[\W_]+", " ", text).split())


def _padded(text: str) -> str:
    return f" {normalise(text)} "


def _has(padded: str, phrases) -> bool:
    return any(f" {phrase} " in padded for phrase in phrases)


# ---------------------------------------------------------------------------------------------
# Price entries

_NUMBER_WORDS = {
    "un": 1, "uno": 1, "una": 1, "une": 1, "one": 1, "a": 1, "an": 1,
    "due": 2, "deux": 2, "two": 2,
    "tre": 3, "trois": 3, "three": 3,
    "quattro": 4, "quatre": 4, "four": 4,
    "cinque": 5, "cinq": 5, "five": 5,
    "sei": 6, "six": 6,
    "sette": 7, "sept": 7, "seven": 7,
    "otto": 8, "huit": 8, "eight": 8,
    "nove": 9, "neuf": 9, "nine": 9,
    "dieci": 10, "dix": 10, "ten": 10,
}  # fmt: skip
_TOOTH_WORDS = {
    "dente", "denti", "dent", "dents", "tooth", "teeth", "numero", "num", "nr", "no", "n",
    "pos", "posizione", "elemento", "el",
}  # fmt: skip
_RANGE_WORDS = {"o", "e", "ou", "et", "or", "to", "a", "and", "fino", "jusqu", "tra", "fra", "au"}
_MAX_PHRASE_WORDS = 8


def _number(token: str) -> int | None:
    if token.isdecimal():
        value = int(token) if len(token) <= 3 else 0
        return value if 1 <= value <= 32 else None
    return _NUMBER_WORDS.get(token)


def _is_number_like(token: str) -> bool:
    return token.isdecimal() or token in _NUMBER_WORDS


def _quantity(tokens: list[str], start: int) -> int | None:
    """A clear number directly before the phrase. A tooth number, a range or an age is none."""
    if start == 0:
        return None
    value = _number(tokens[start - 1])
    if value is None:
        return None
    before = tokens[start - 2] if start >= 2 else ""
    if tokens[start - 1].isdecimal():
        if before in _TOOTH_WORDS or before.isdecimal():
            return None
    articles = {"un", "uno", "una", "une", "a", "an"}  # "4 e un impianto" is no range
    if (
        before in _RANGE_WORDS
        and start >= 3
        and _is_number_like(tokens[start - 3])
        and tokens[start - 1] not in articles
    ):
        return None
    return value


def _phrases(entry: sqlite3.Row) -> list[tuple[str, ...]]:
    found = []
    for language in ("it", "fr", "en"):
        for raw in (entry[f"words_{language}"] or "").split(","):
            words = tuple(normalise(raw).split())
            if 0 < len(words) <= _MAX_PHRASE_WORDS:
                found.append(words)
    return found


def find(entries: list[sqlite3.Row], text: str) -> Found:
    """The entries this text names. Whole phrases only; the longest phrase wins and uses up its
    words; each entry once; a phrase that two entries share names neither of them."""
    owners: dict[tuple[str, ...], set[int]] = {}
    for entry in entries:
        for phrase in _phrases(entry):
            owners.setdefault(phrase, set()).add(entry["id"])
    tokens = normalise(text).split()
    if not owners or not tokens:
        return Found([], False)
    longest = max(len(phrase) for phrase in owners)
    candidates = []
    for start in range(len(tokens)):
        for size in range(min(longest, len(tokens) - start), 0, -1):
            phrase = tuple(tokens[start : start + size])
            if phrase in owners:
                candidates.append((size, len(" ".join(phrase)), start, phrase))
    candidates.sort(key=lambda item: (-item[0], -item[1], item[2]))
    used: set[int] = set()
    ambiguous = False
    seen: dict[int, tuple[int, str, int | None]] = {}
    for size, _, start, phrase in candidates:
        span = range(start, start + size)
        if any(index in used for index in span):
            continue
        used.update(span)
        ids = owners[phrase]
        if len(ids) != 1:
            ambiguous = True
            continue
        price_id = next(iter(ids))
        quantity = _quantity(tokens, start)
        if price_id not in seen:
            seen[price_id] = (start, " ".join(phrase), quantity)
        elif seen[price_id][2] is None and quantity is not None and start > seen[price_id][0]:
            seen[price_id] = (seen[price_id][0], seen[price_id][1], quantity)
    ordered = sorted(seen.items(), key=lambda item: item[1][0])
    return Found([Match(pid, qty, phrase) for pid, (_, phrase, qty) in ordered], ambiguous)


def match_prices(entries: list[sqlite3.Row], text: str) -> list[Match]:
    """The price entries this text names, in the order of the text, each entry once."""
    return find(entries, text).matches


# ---------------------------------------------------------------------------------------------
# Questions

_ASKS_PRICE = (
    "quanto costa", "quanto costano", "quanto costerebbe", "quanto costerebbero", "quanto viene",
    "quanto vengono", "quanto verrebbe", "quanto verrebbero", "quanto mi costa", "quanto si paga",
    "quanto spendo", "quanto devo pagare", "a quanto", "che prezzo", "che prezzi", "prezzo",
    "prezzi", "costo", "costi", "costa", "costano", "tariffa", "tariffe", "listino",
    "combien", "prix", "tarif", "tarifs", "coute", "coutent", "couter", "cout", "couts",
    "how much", "price", "prices", "pricing", "cost", "costs", "rate", "rates", "fee", "fees",
    "how much does", "what does it cost",
)  # fmt: skip


def asks_price(text: str) -> bool:
    return _has(_padded(text), _ASKS_PRICE)


_DISCOUNT = (
    "sconto", "sconti", "scontare", "scontato", "scontata", "scontistica", "promozione",
    "promozioni", "promo", "ribasso", "gratis", "gratuito", "gratuita", "regalo", "offerta",
    "offerte", "trattare", "trattabile", "abbassare", "abbassate", "ridurre", "riduzione",
    "meno caro", "meno costoso", "piu economico", "economico", "miglior prezzo", "prezzo migliore",
    "ultimo prezzo", "prezzo speciale", "prezzo di favore", "prezzo di gruppo", "fare un prezzo",
    "fate un prezzo", "fatemi un prezzo", "prezzo piu basso", "se ne faccio", "se ne prendo",
    "reduction", "remise", "rabais", "gratuit", "gratuite", "offert", "offerte", "geste commercial",
    "meilleur prix", "dernier prix", "moins cher", "prix special", "negocier", "negociable",
    "baisser", "baissez", "faire un prix", "faites un prix", "tarif de groupe", "prix de groupe",
    "discount", "discounts", "cheaper", "deal", "special price", "best price", "lower price",
    "last price", "negotiate", "negotiable", "reduce", "free", "freebie", "offer", "offers",
    "bargain", "cheap", "promotion", "group price",
)  # fmt: skip


def asks_discount(text: str) -> bool:
    return _has(_padded(text), _DISCOUNT)


_OTHER_TOPICS = (
    "orari", "orario", "aperto", "aperti", "apertura", "chiuso", "indirizzo", "dove siete",
    "dove si trova", "come arrivo", "come arrivare", "garanzia", "garanzie", "pagamento",
    "pagamenti", "pagare", "rate", "rateizzare", "assicurazione", "parcheggio", "aeroporto",
    "alloggio", "albergo", "hotel", "taxi", "visto", "passaporto", "anestesia", "sedazione",
    "horaires", "horaire", "ouvert", "ouverts", "ouverture", "ferme", "adresse", "ou etes vous",
    "comment venir", "garantie", "garanties", "paiement", "payer", "assurance", "mutuelle",
    "parking", "aeroport", "logement", "navette", "anesthesie", "sedation",
    "opening hours", "open", "opens", "address", "where are you", "how to get", "warranty",
    "guarantee", "payment", "pay", "insurance", "airport", "accommodation", "shuttle",
    "anaesthesia", "anesthesia", "sedation", "passport",
)  # fmt: skip


def other_topic(text: str) -> bool:
    """Opening hours, address, guarantees and the like: something only the desk can answer."""
    return _has(_padded(text), _OTHER_TOPICS)


def is_question(text: str) -> bool:
    """A real question: a question mark and at least three words."""
    return "?" in text and len(normalise(text).split()) >= 3


# ---------------------------------------------------------------------------------------------
# Alarm words

_CLAUSE_BREAK = re.compile(
    r"[.,;:!?()\n]+|\b(?:ma|pero|però|tuttavia|mais|but|however|sauf)\b", re.IGNORECASE
)
_NEGATIONS = {
    "non", "senza", "nessun", "nessuna", "niente", "nulla", "mai", "pas", "sans", "aucun",
    "aucune", "ni", "jamais", "rien", "no", "not", "without", "never", "nor", "don", "dont",
    "doesn", "doesnt", "didn", "haven", "havent", "hasn", "isn", "aren", "wasn", "weren", "cannot",
    "nothing", "nemmeno", "neanche", "neppure",
}  # fmt: skip
# Only these may stand between the "no" and the alarm word. In "will not stop bleeding" or "non
# passa il dolore" something else is denied, so the alarm stays.
_PLAIN_DENIAL = {
    "ho", "ha", "abbiamo", "c", "e", "ci", "sono", "sento", "mi", "piu", "alcun", "alcuna",
    "alcuno", "di", "del", "della", "il", "la", "lo", "le", "o", "ne", "un", "una", "ai", "a",
    "avons", "y", "de", "d", "du", "des", "les", "l", "plus", "ou", "et", "une", "j", "je",
    "t", "have", "has", "had", "do", "does", "any", "more", "longer", "feel", "feeling", "in",
    "is", "there", "or", "and", "an", "the", "it", "me", "i", "am", "are", "was",
}  # fmt: skip
# Always an alarm, also after a "non": they say the pain is strong.
_ALARM_ALWAYS = (
    "non sopporto", "non ne posso piu", "non riesco a dormire", "non dormo", "insopportabile",
    "intollerabile", "atroce", "lancinante", "pronto soccorso", "j en peux plus",
    "insupportable", "horrible douleur", "unbearable", "excruciating", "can t sleep", "cant sleep",
    "emergency", "ambulance", "ambulanza", "urgence", "emergenza", "emergencia",
    "rage de dents", "rage de dent", "killing me", "arrete pas", "arretent pas",
    "cesse pas", "cessent pas",
)  # fmt: skip
_ALARM_EXACT = {
    "pus", "sang", "blood", "pain", "pains", "painful", "ache", "aches", "aching", "hurt",
    "hurts", "hurting", "fell", "fallen", "broke", "broken", "chipped", "cracked", "botta",
    "colpo", "rotto", "rotta", "casse", "cassee", "chute", "choc", "abces", "douleur",
    "douleurs", "urgent", "urgente", "urgenza", "urgentemente", "hospital", "ospedale",
    "hopital", "pronto", "toothache", "toothaches", "headache", "earache", "agony", "agonia",
    "agonie", "malissimo", "impazzire",
}  # fmt: skip
_ALARM_STEMS = (
    "dolor", "sangu", "emorragi", "saign", "bleed", "gonfi", "gonfl", "enfl", "swell", "swol",
    "ascess", "absces", "febbre", "febbri", "fievr", "fever", "infez", "infett", "infect", "traum",
    "injur", "accident", "incident", "cadut", "caduto", "scheggi", "fractur", "frattur",
    "incint", "gravidan", "enceinte", "grossesse", "pregnan", "respir", "breath", "soffoc",
    "etouff", "choke", "chok", "svenu", "svenim", "evanou", "faint", "ospedal", "hospital",
)  # fmt: skip
_ALARM_PHRASES = (
    "fa male", "mi fa male", "mal di denti", "mal di dente", "male al dente", "male ai denti",
    "j ai mal", "tres mal", "mal aux dents", "mal de dents", "mal a la", "fait mal", "ca fait mal",
    "high temperature", "temperature", "mal de dent", "mal a une dent", "mal a ma dent",
)  # fmt: skip


def _clauses(text: str) -> list[str]:
    return [part for part in _CLAUSE_BREAK.split(text[:4000]) if part and part.strip()]


# "I can't breathe" is the emergency itself, so a "no" never quiets these.
_NEVER_DENIED = ("respir", "breath", "soffoc", "etouff", "chok", "svenu", "svenim", "evanou")


def _denied(tokens: list[str], index: int, hits: set[int]) -> bool:
    """A "no" shortly before the word, with nothing but small words or other alarm words between
    them: "non ho dolore", "no pain or swelling"."""
    if tokens[index].startswith(_NEVER_DENIED):
        return False
    for place in range(index - 1, max(-1, index - 7), -1):
        if tokens[place] in _NEGATIONS:
            return True
        if tokens[place] not in _PLAIN_DENIAL and place not in hits:
            return False
    return False


def alarm(text: str) -> bool:
    """Strong pain, bleeding, swelling, fever, pus, an injury, pregnancy and the like. A word
    that is clearly denied in its own clause ("non ho dolore", "pas de fièvre") does not count;
    when unsure, it counts."""
    for clause in _clauses(text):
        norm = normalise(clause)
        if not norm:
            continue
        padded = f" {norm} "
        if _has(padded, _ALARM_ALWAYS):
            return True
        tokens = norm.split()
        hits = [
            index
            for index, token in enumerate(tokens)
            if token in _ALARM_EXACT or token.startswith(_ALARM_STEMS)
        ]
        for phrase in _ALARM_PHRASES:
            wanted = phrase.split()
            for index in range(len(tokens) - len(wanted) + 1):
                if tokens[index : index + len(wanted)] == wanted:
                    hits.append(index)
        for index in hits:
            if not _denied(tokens, index, set(hits)):
                return True
    return False


# ---------------------------------------------------------------------------------------------
# Yes and no to the consent question

_NO_PHRASES = (
    "non acconsento", "non accetto", "non consento", "non autorizzo", "non do il consenso",
    "non voglio", "non sono d accordo", "non sono daccordo", "non sono favorevole", "rifiuto",
    "no grazie", "non grazie", "non merci", "je refuse", "je n accepte pas", "je ne consens pas",
    "je ne suis pas d accord", "je ne veux pas", "pas d accord", "refuse", "i do not agree",
    "i don t agree", "i do not consent", "i don t consent", "i refuse", "i decline", "no thanks",
    "no thank you", "i do not accept", "i don t accept", "i don t want", "i do not want",
    "don t agree", "not agree", "disagree", "non lo voglio", "non lo accetto",
)  # fmt: skip
_NOT_A_NO = ("no problem", "no problema", "no worries", "nessun problema", "pas de probleme")
_YES_PHRASES = (
    "si", "sii", "dacord", "ok", "okok", "okay",
    "yes", "yep", "yeah", "oui", "ouais", "certo", "certamente", "va bene",
    "d accordo", "d accord", "daccord", "bien sur", "volontiers", "sure", "of course", "agreed",
    "perfetto", "perfect", "volentieri", "con piacere", "accetto", "acconsento", "consento",
    "j accepte", "je consens", "je suis d accord", "sono d accordo", "i agree", "i consent",
    "i accept", "autorizzo", "do il consenso", "avec plaisir", "no problem", "no problema",
    "nessun problema", "pas de probleme", "ci mancherebbe", "assolutamente", "absolument",
    "absolutely", "tout a fait", "yes please", "oui merci", "si grazie", "ok grazie", "ok merci",
    "ok thanks", "si certo", "si pure", "si va bene", "oui bien sur", "oui d accord",
    "si d accordo",
    "ok va bene", "ok d accord", "ok daccord", "ok perfetto", "d accord merci",
)  # fmt: skip


def says_no(text: str) -> bool:
    padded = _padded(text)
    tokens = padded.split()
    if not tokens:
        return False
    if _has(padded, _NO_PHRASES):
        return True
    if _has(padded, _NOT_A_NO):
        return False
    return tokens[0] in {"no", "nope", "non", "nein"} and len(tokens) <= 2


# Consent for health data. A list of conditions always misses one, so this is a list of what is
# understood instead: every part of the answer has to be a plain yes, a thank you, or one of the
# few harmless additions below. Anything else is no yes, and the question is asked again.
_GREETINGS = {
    "buongiorno", "buonasera", "buon", "giorno", "ciao", "salve", "grazie", "mille", "bonjour",
    "bonsoir", "salut", "merci", "beaucoup", "hello", "hi", "hey", "good", "morning", "evening",
    "thanks", "thank", "you", "dottore", "docteur", "doctor", "a", "tutti", "per", "favore",
    "s", "il", "vous", "plait", "please",
}  # fmt: skip
_YES_WORDS = _GREETINGS | {
    "si", "ok", "okay", "certo", "certamente", "va", "bene", "benissimo", "d", "accordo",
    "daccordo", "volontieri", "volentieri", "perfetto", "ottimo", "assolutamente", "acconsento",
    "accetto", "autorizzo", "consento", "confermo", "sono", "mi", "me", "tutto", "chiaro", "pure",
    "procedete", "proceda", "sii", "dacord", "do", "consenso", "mio",
    "oui", "ouais", "accord", "daccord", "bien", "sur", "tres", "super", "parfait", "j",
    "accepte", "je", "consens", "suis", "c", "est", "bon", "pour", "moi", "avec", "plaisir",
    "tout", "fait", "absolument", "certainement", "volontiers", "allez", "y",
    "okok", "finalement",
    "yes", "yep", "yeah", "sure", "of", "course", "agreed", "perfect", "great", "fine", "i",
    "agree", "consent", "accept", "absolutely", "go", "ahead", "for", "that", "it", "all",
}  # fmt: skip
# Phrases with a word that would not be clear on its own. Longer ones first.
_PLAIN_PHRASES = sorted(
    (
        *_NOT_A_NO, "certo che si", "aucun souci", "aucun probleme",
        "buona giornata", "buona serata",
        "bonne journee", "bonne soiree", "a presto", "a bientot", "have a nice day",
        "direi di si", "ci mancherebbe", "con piacere",
        "perche no", "pourquoi pas", "why not",
        "senza problemi", "senza problema", "senza dubbio", "senz altro", "sans probleme",
        "sans aucun probleme", "sans aucun doute", "sans souci", "pas de souci",
        "without a doubt", "without any problem",
        "ho letto", "l informativa", "j ai lu", "i have read it",
        "al trattamento dei miei dati", "al trattamento dei dati", "potete usare i miei dati",
        "compresi quelli sulla salute", "anche quelli sulla salute", "per il preventivo",
        "le traitement de mes donnees", "au traitement de mes donnees",
        "que vous utilisiez mes donnees", "vous pouvez utiliser mes donnees", "de sante",
        "pour le devis", "pour mon devis",
        "to the use of my data", "you can use my data", "you may use my data", "for the quote",
    ),
    key=len,
    reverse=True,
)  # fmt: skip
_PRICE = re.compile(r"\b(?:quanto|combien|how much)\b")
_JOINING = {"e", "ed", "et", "and", "ma", "pero", "mais", "but", "allora", "alors", "so"}
_OPEN_END = {"ma", "pero", "mais", "but"}
_SMALL = set(
    "il lo la i gli le l un uno una di da del della dei delle al alla per in con mio mia miei mie "
    "anche ancora ad les une des du de d au aux pour en mon ma mes aussi encore the a an of for my "
    "also too yet e et and due tre quattro cinque sei sette otto nove dieci deux trois quatre cinq "
    "six sept huit neuf dix one two three four five seven eight nine ten".split()
)
_MONTH_WORDS = set(
    "gennaio febbraio marzo aprile maggio giugno luglio agosto settembre ottobre novembre dicembre "
    "janvier fevrier mars avril mai juin juillet aout septembre octobre decembre january february "
    "march april may june july august september october november december".split()
)
_DAYS = _MONTH_WORDS | set(
    "domani demain tomorrow settimana semaine week mese mois month prossimo prossima prochain "
    "prochaine next inizio fine meta debut fin beginning end mid dal alla from to".split()
)
_PICTURES = set(
    "radiografia radiografie radio radios radiographie radiographies xray xrays x ray rays foto "
    "photo photos picture pictures panoramica panoramique panoramic lastra lastre image "
    "immagine".split()
)
_TREATMENTS = set(
    "impianto impianti implant implants corona corone couronne couronnes crown crowns faccetta "
    "faccette facette facettes veneer veneers sbiancamento blanchiment whitening dente denti dent "
    "dents tooth teeth preventivo devis quote titanio titane titanium zirconio zircone zirconia "
    "ceramica ceramique ceramic capsula capsule pulizia nettoyage detartrage cleaning".split()
)
_COSTS = set(
    "quanto combien how much prezzo prix price costa costano costerebbe viene vengono coute "
    "coutent ca cela cost costs is are does do it est".split()
)
# How an addition starts, the words it may go on with, and the words of which it needs one.
# Every word has to be known: "vorrei un impianto lasciatemi in pace" is not understood.
_ADDITIONS = tuple(
    (tuple(tuple(start.split()) for start in starts.split("|")), needed, needed | more | _SMALL)
    for starts, needed, more in (
        (
            "quanto|combien|how much|c est combien|qual e il prezzo|quel est le prix"
            "|vorrei sapere|je voudrais savoir|i would like to know|i d like to know",
            _COSTS,
            _TREATMENTS,
        ),
        (
            "non ho|non abbiamo|je n ai pas|on n a pas|nous n avons pas|i don t have|i dont have"
            "|i do not have|i haven t",
            _PICTURES,
            {"got", "qui", "ici", "here"},
        ),
        (
            "ecco|mando|vi mando|le mando|ti mando|invio|vi invio|le invio|allego|j envoie"
            "|je vous envoie|voici|i send|i ll send|i will send|here is|here s",
            _PICTURES,
            _DAYS
            | set(
                "subito you qui ici here fatta fatto scorso scorsa anno an annee year last dernier "
                "derniere passe recente vecchia ancienne old".split()
            ),
        ),
        (
            "vorrei|voglio|mi serve|mi servono|ho bisogno|je voudrais|je veux|j aimerais"
            "|j ai besoin|i want|i need|i would like|i d like",
            _TREATMENTS,
            _DAYS,
        ),
        (
            "vengo|arrivo|vorrei venire|posso venire|je viens|j arrive|je voudrais venir"
            "|je peux venir|je viendrai|i will come|i ll come|i can come|i d like to come"
            "|i would like to come|dal|du|from",
            _DAYS,
            set(),
        ),
    )
)
_NAME_STARTS = tuple(
    tuple(start.split())
    for start in ("mi chiamo|il mio nome e|je m appelle|mon nom est|my name is").split("|")
)
_I_AM = (("sono",), ("je", "suis"), ("i", "am"), ("i", "m"))
# After a first name, these are the start of a sentence and no family name.
_NO_NAME = re.compile(
    r"(?:lascia|laiss|smett|arret|cancel|annul|rifiut|refus|richiam|rappel|contatt|contact"
    r"|telefon|scriv|ecriv|donnee|priva|decid)\w*"
    r"|(?:basta|stop|leave|call|chiamat\w*|write|dat[aio]|solo|only|seulement|non|no|not|pas|ne"
    r"|se|if|si|che|que|who|chi|qui|poi|dopo|after|prima|before|avant|senza|sans|without|per)"
)


def _is_addition(tokens: list[str], capitals: list[bool]) -> bool:
    for start in _NAME_STARTS:
        if tuple(tokens[: len(start)]) == start:
            name, big = tokens[len(start) :], capitals[len(start) :]
            if any(_NO_NAME.fullmatch(word) or word in _JOINING for word in name):
                return False
            return 1 <= len(name) <= 2 or (len(name) in (3, 4) and all(big))
    for start in _I_AM:  # "sono Francesca", with a capital, and not "sono preoccupata"
        if tuple(tokens[: len(start)]) == start:
            name, big = tokens[len(start) :], capitals[len(start) :]
            free = not any(_NO_NAME.fullmatch(word) or word in _JOINING for word in name)
            if free and 1 <= len(name) <= 4 and all(big):
                return True
    for starts, needed, allowed in _ADDITIONS:
        for start in starts:
            if tuple(tokens[: len(start)]) == start:
                rest = tokens[len(start) :]
                known = all(word in allowed or word.isdigit() for word in rest)
                about = any(word in needed for word in (rest if needed is not _COSTS else tokens))
                if known and (about or (needed is _DAYS and any(w.isdigit() for w in rest))):
                    return True
    return False


def _meaning(tokens: list[str], capitals: list[bool]) -> bool | None:
    """True for a plain yes, False for something harmless that is no yes, None when a word is
    not understood. Looks for a way to cut the words into known pieces, from left to right."""
    best: list[bool | None] = [False] + [None] * len(tokens)
    for end in range(1, len(tokens) + 1):
        for start in range(end):
            if best[start] is None or best[end]:
                continue
            piece = tokens[start:end]
            if len(piece) == 1 and piece[0] in _JOINING:
                found = False
            elif _is_addition(piece, capitals[start:end]):
                found = False
            else:
                part = f" {' '.join(piece)} "
                plain = part
                for phrase in _PLAIN_PHRASES:
                    plain = plain.replace(f" {phrase} ", "  ")
                if not set(plain.split()) <= _YES_WORDS:
                    continue
                found = _has(part, _YES_PHRASES)
            best[end] = bool(best[start] or found or best[end])
    return best[-1]


def says_yes(text: str) -> bool:
    """A clear yes, and no word in the message that is not understood: "Sì, ma quanto costa?"
    counts, "Sì, ma prima voglio sapere…" does not."""
    if len(text) > 400 or len(text.split()) > 40 or says_no(text):
        return False
    text = re.sub(r"(\w)\1{2,}", r"\1", text)  # "sììììì"
    yes = asked = False
    for part, end in re.findall(r"([^.,;:!?\n()]+)([.,;:!?\n()]*)", text):
        words = [(token, raw[:1].isupper()) for raw in part.split() for token in _tokens(raw)]
        meaning = _meaning([token for token, _ in words], [big for _, big in words])
        if meaning is None or (words and words[-1][0] in _OPEN_END):
            return False  # "sì, però..." is a hesitation
        question = "?" in end
        if meaning and (asked or (question and not _PRICE.search(normalise(part)))):
            return False  # "ok?" asks, and "quanto costa? perfetto" is about the price
        yes, asked = yes or meaning, asked or question
    return yes


def _tokens(raw: str) -> list[str]:
    return normalise(raw).split()


# Taking the consent back: what is asked, and what it is about. "Cancellate l'appuntamento" or
# "ho cambiato idea, due corone" is about something else and leaves the consent as it is.
_CONSENT = (
    r"(?:consenso|consentement|consent|autorizzazione|autorisation|permission"
    r"|(?<!d )accordo?)"
)
_DATA = (
    r"(?:(?:miei|mie|vostri|tutti i|personali|i) dati|dati (?:personali|miei)"
    r"|(?:mes|vos|les|ces) donnees|donnees personnelles"
    r"|(?:my|the|personal|all) (?:personal )?data)"
)
_PICTURE_OF_MINE = (
    r"(?:(?:la mia|le mie|mia|ma|mes|my) "
    r"(?:radio\w*|x rays?|xrays?|foto|photos?|pictures?|lastr[ae]))"
)
_GAP = r"(?: \w+){0,3}? "
_WITHDRAW = (
    r"(?:ritir\w+|revoc\w+|retire[rz]?|revoqu\w+|withdraw\w*|revoke|annull\w+|annule[rz]?"
    r"|cancel\w*|tak\w+ back|togli\w*|tolga|enlev\w+|remov\w+)"
)
_DELETE = (
    r"(?:cancell\w+|elimin\w+|rimuov\w+|supprim\w+|suppression|effac\w+|retire[rz]?|delet\w+"
    r"|eras\w+|remov\w+|forget|distrugg\w+|detrui\w+)"
)
_HANDLE = (
    r"(?:us(?:ate|are|iate|i|ing|e)|utilizz\w+|utilis(?:ez|iez|er)|tene(?:te|re)|teniate"
    r"|conserv(?:ate|iate|are|ez|iez|er)|condivid\w+|trasmett\w+|vend(?:ete|iate|ere|ez|iez|re)"
    r"|gard(?:ez|iez|er)|partag(?:ez|iez|er)|transmett\w+|donne[rz]|keep(?:ing)?|stor(?:e|ing)"
    r"|shar(?:e|ing)|sell(?:ing)?|give|pass)"
)
_HANDLED = (
    r"(?:condivis\w+|partag\w+|gard\w+|conservat\w+|conserve\w*|transmis\w*|trasmess\w+|shared"
    r"|stored|kept|sold|used|usat\w+|utilis\w+|utilizzat\w+|vendut\w+|vendu\w*|diffus\w+)"
)
_REFUSE = (
    r"(?:non|ne|pas|(?<!did )not|don t|dont|never|jamais|stop|smett\w+|arrete\w*|basta"
    r"|senza|sans|without)"
)
_LIMIT = (
    r"(?:solo|soltanto|seulement|uniquement|only|unless|purche|pourvu|a patto|a condi\w+"
    r"|on condition)"
)
_NOT_ANY_MORE = (
    "non acconsento", "non do il consenso", "non do piu il consenso", "non sono piu d accordo",
    "je ne consens pas", "je ne consens plus", "je ne suis plus d accord", "plus d accord du tout",
    "ritiro tutto", "annullate tutto", "annulla tutto", "je retire tout", "annulez tout",
    "i withdraw", "non autorizzo piu", "je n autorise plus", "je ne vous autorise plus",
    "i do not consent", "i don t consent", "i no longer agree", "i no longer consent",
    "i don t agree anymore", "i do not agree anymore", "cancellami", "cancellatemi",
    "dimenticatemi", "oubliez moi", "supprimez moi", "effacez moi", "forget me", "delete me",
    "remove me", "cancellate tutto", "cancella tutto", "effacez tout", "supprimez tout",
    "delete everything", "erase everything",
)  # fmt: skip
_BACK = re.compile(
    rf"\b(?:{_WITHDRAW}{_GAP}{_CONSENT}"
    rf"|{_DELETE}(?: \w+){{0,2}}? (?:{_DATA}|{_PICTURE_OF_MINE})"
    rf"|{_REFUSE}(?: \w+){{0,5}}? {_HANDLE}{_GAP}(?:{_DATA}|{_PICTURE_OF_MINE})"
    rf"|{_HANDLE}{_GAP}{_DATA}{_GAP}{_LIMIT}"
    rf"|{_REFUSE}(?: \w+){{0,5}}? {_DATA}{_GAP}{_HANDLED}"
    rf"|{_REFUSE}{_GAP}(?:trattamento|traitement|processing){_GAP}{_DATA}"
    rf"|{_DATA} (?:(?:vengano|siano|essere|soient|etre|be|to be) {_DELETE}|deleted|erased|removed)"
    rf"|(?:{_LIMIT}|nessuno|personne|nobody|no one)(?: \w+){{0,4}}? "
    rf"(?:vedere|voir|see){_GAP}{_DATA}"
    rf"|{_DELETE} (?:il mio account|mon compte|my account)"
    rf"|(?<!i ){_REFUSE}{_GAP}{_HANDLE} (?:rien|niente|nulla|nothing|anything)"
    rf"|{_LIMIT}{_GAP}(?:{_HANDLE}|{_DELETE})"
    r"|(?:niente|no|non|pas de|pas sur) meta"
    rf"|{_LIMIT}{_GAP}{_DATA}{_GAP}(?:rest\w+|stay\w*|remain\w*))\b"
)


def takes_consent_back(text: str) -> bool:
    """After a yes: the patient takes it back, wants the data gone, or sets a limit on its use.
    Then the consent is cleared and a person reads the message."""
    plain = normalise(text[:4000])
    return _has(f" {plain} ", _NOT_ANY_MORE) or bool(_BACK.search(plain))


_SECOND_THOUGHTS = (
    "ho cambiato idea", "ci ho ripensato", "non voglio piu", "ho sbagliato", "mi sono sbagliato",
    "mi sono sbagliata", "j ai change d avis", "je ne veux plus", "je me suis trompe",
    "je me suis trompee", "i changed my mind", "changed my mind", "i don t want to anymore",
    "my mistake", "no", "non", "nope", "anzi", "finalement", "actually", "en fait",
)  # fmt: skip
_AROUND_A_NO = _GREETINGS | {
    "scusi", "scusa", "scusate", "pardon", "desole", "desolee", "sorry", "aspetti", "aspetta",
    "attendez", "wait", "ma", "mais", "but", "e", "et", "and", "ah", "oh", "eh", "euh",
}  # fmt: skip


def says_only_no(text: str) -> bool:
    """A bare "no", "no grazie" or "scusi, ho cambiato idea", with nothing else in it."""
    plain = f" {normalise(text[:400])} "
    rest = plain
    for phrase in _SECOND_THOUGHTS:
        rest = rest.replace(f" {phrase} ", "  ").replace(f" {phrase} ", "  ")
    return rest != plain and set(rest.split()) <= _AROUND_A_NO


_COPY = re.compile(
    rf"\b(?:(?:copi[ae]|copy|access\w*|acces){_GAP}{_DATA}"
    r"|(?:vedere|voir|see|consulter|consultare)(?: \w+){0,2}? (?:miei dati|mes donnees|my data)"
    r"|(?:quali|quelles|what|which) (?:dati|donnees|data)(?: \w+)? (?:avete|avez|do you|vous)"
    r"|(?:quali|quelles) (?:sont|sono) (?:mes donnees|i miei dati) que)\b"
)


def asks_for_their_data(text: str) -> bool:
    """The patient wants a copy of their data, or to know what the clinic holds."""
    return bool(_COPY.search(normalise(text[:4000])))


_STOP = (
    "smettetela di scriver", "smettete di scriver", "smettetela di scrivermi",
    "non voglio piu messaggi", "je ne veux plus de messages", "no more messages",
    "non mandatemi altri messaggi", "non mandatemi piu messaggi", "basta messaggi",
    "don t send me more messages", "don t send me messages", "do not send me more messages",
    "m envoyez plus de messages",
    "non voglio piu essere contattato", "non voglio piu essere contattata",
    "don t want messages", "don t want any more messages", "don t write me",
    "unsubscribe", "leave me alone", "stop writing", "stop messaging", "stop contacting",
    "don t write to me", "do not write to me", "don t contact me", "do not contact me",
    "non scrivetemi", "non scrivermi", "non contattatemi", "smettete di scrivermi",
    "lasciatemi in pace", "lasciatemi stare", "ne m ecrivez plus", "ne me contactez plus",
    "arretez de m ecrire", "laissez moi tranquille", "ne plus etre contacte",
    "non voglio essere contattato", "non voglio essere contattata",
)  # fmt: skip


def asks_to_stop(text: str) -> bool:
    """The patient wants no more messages. A person has to see that before anything else goes."""
    plain = normalise(text[:4000])
    return plain in {"stop", "basta"} or _has(f" {plain} ", _STOP)


# ---------------------------------------------------------------------------------------------
# Language

_LANGUAGE_WORDS = {
    "it": {
        "ciao": 2, "buongiorno": 2, "buonasera": 2, "salve": 2, "vorrei": 1, "voglio": 1,
        "quanto": 1, "costa": 1, "costano": 1, "impianto": 1, "impianti": 1, "dente": 1,
        "denti": 1, "sono": 1, "ho": 1, "per": 1, "che": 1, "mi": 1, "non": 1, "grazie": 1,
        "prego": 1, "anche": 1, "devo": 1, "posso": 1, "potete": 1, "potrei": 1, "vengo": 1,
        "gli": 1, "della": 1, "dei": 1, "nel": 1, "con": 1, "radiografia": 2,
        "dentista": 1, "prezzo": 1, "prezzi": 1, "preventivo": 1, "corona": 1, "corone": 1,
        "una": 1, "uno": 1, "vorremmo": 1, "settimana": 1, "febbraio": 1, "marzo": 1,
        "aprile": 1, "maggio": 1, "giugno": 1, "luglio": 1, "agosto": 1, "settembre": 1,
        "ottobre": 1, "novembre": 1, "dicembre": 1, "gennaio": 1, "dolore": 1, "buon": 1,
    },
    "fr": {
        "bonjour": 2, "bonsoir": 2, "salut": 2, "je": 1, "suis": 1, "voudrais": 1, "veux": 1,
        "combien": 1, "coute": 1, "couronne": 1, "couronnes": 1, "dent": 1, "dents": 1,
        "merci": 1, "vous": 1, "votre": 1, "nous": 1, "pour": 1, "avec": 1, "des": 1,
        "les": 1, "est": 1, "pas": 1, "mon": 1, "oui": 1, "besoin": 1, "prix": 1,
        "devis": 1, "radiographie": 2, "dentiste": 1, "janvier": 1, "fevrier": 1, "mars": 1,
        "avril": 1, "juin": 1, "juillet": 1, "aout": 1, "septembre": 1, "octobre": 1,
        "novembre": 1, "decembre": 1, "semaine": 1, "j": 1, "aimerais": 1,
        "pourriez": 1, "pouvez": 1, "etes": 1, "vais": 1, "peux": 1, "douleur": 1, "une": 1,
        "bien": 1, "tres": 1, "svp": 1, "plait": 1, "cherche": 1,
    },
    "en": {
        "hello": 2, "hi": 1, "hey": 1, "i": 1, "my": 1, "the": 1, "how": 1, "much": 1,
        "does": 1, "cost": 1, "costs": 1, "would": 1, "like": 1, "want": 1, "please": 1,
        "thanks": 1, "thank": 1, "you": 1, "tooth": 1, "teeth": 1, "crown": 1, "crowns": 1,
        "is": 1, "are": 1, "and": 1, "for": 1, "with": 1, "need": 1, "price": 1, "prices": 1,
        "appointment": 1, "quote": 1, "travel": 1, "january": 1, "february": 1,
        "april": 1, "june": 1, "july": 1, "august": 1, "september": 1, "october": 1,
        "november": 1, "december": 1, "week": 1, "dentist": 1, "xray": 2, "good": 1,
        "morning": 1, "evening": 1, "can": 1, "do": 1, "am": 1,
    },
}  # fmt: skip


def guess_language(text: str) -> str | None:
    """'it', 'fr' or 'en' when the text is clear about it, otherwise None ("ok", "2 impianti")."""
    tokens = normalise(text[:4000]).split()
    scores = {
        language: sum(words.get(token, 0) for token in tokens)
        for language, words in _LANGUAGE_WORDS.items()
    }
    ranked = sorted(scores.items(), key=lambda item: -item[1])
    (best, top), (_, second) = ranked[0], ranked[1]
    if top >= 2 and top > second:
        return best
    return None


# ---------------------------------------------------------------------------------------------
# When they want to come

_MONTHS = (
    "gennaio febbraio marzo aprile maggio giugno luglio agosto settembre ottobre novembre "
    "dicembre janvier fevrier mars avril mai juin juillet aout octobre decembre january "
    "february march april may june july august september october november december"
).split()
_SEASONS = "estate inverno autunno primavera".split()
_EN_PREPOSITIONS = {
    "in", "on", "by", "for", "of", "early", "late", "mid", "next", "this", "during", "until",
    "till", "from", "end", "around", "before", "after",
}  # fmt: skip
_FR_BEFORE_MAI = {"en", "fin", "debut", "mi", "de", "d", "pour", "avant", "apres", "vers", "au"}
_NUMBERS = (
    r"(?:\d+|un|una|uno|due|tre|quattro|cinque|sei|otto|dieci|deux|trois|quatre|cinq|huit|dix|"
    r"one|two|three|four|five|six|eight|ten|a|an)"
)
_TRAVEL = [
    re.compile(pattern)
    for pattern in (
        r"\b(?:prossim[ao]|scors[ao])\s+(?:settimana|mese|anno|estate|inverno|autunno|primavera)\b",
        r"\b(?:settimana|mese|anno)\s+prossim[ao]\b",
        r"\b(?:semaine|mois|annee|hiver|automne|printemps)\s+prochaine?\b",
        r"\bprochaine?\s+(?:semaine|mois|annee)\b",
        r"\b(?:l|cet|en|d)\s+ete\b|\bete\s+prochain\b",
        r"\bnext\s+(?:week|month|year|summer|winter|spring|autumn|fall)\b",
        r"\bthis\s+(?:summer|winter|spring|autumn|month|week)\b",
        r"\bin\s+(?:the\s+)?(?:summer|winter|spring|autumn)\b",
        r"\b(?:summer|winter|spring|autumn)\b",
        r"\bquest[ao]\s+(?:mese|estate|settimana)\b",
        r"\bce\s+mois\b|\bcette\s+semaine\b",
        rf"\b(?:fra|tra|dans|in)\s+{_NUMBERS}\s+(?:giorni|giorno|settimane|settimana|mesi|mese)\b",
        rf"\b(?:dans|in)\s+{_NUMBERS}\s+(?:semaines?|jours?|mois|weeks?|days?|months?)\b",
        r"\b(?:natale|noel|christmas|pasqua|paques|easter|capodanno|ferragosto)\b",
        r"\b(?:domani|demain|tomorrow)\b",
    )
]


def _month_in(words: list[str]) -> bool:
    for index, word in enumerate(words):
        if word in _SEASONS:
            return True
        if word not in _MONTHS:
            continue
        previous = words[index - 1] if index else ""
        following = words[index + 1] if index + 1 < len(words) else ""
        if word == "may" and previous not in _EN_PREPOSITIONS and not following.isdecimal():
            continue
        if word == "mai" and previous not in _FR_BEFORE_MAI:
            continue
        if word == "march" and previous not in _EN_PREPOSITIONS and not following.isdecimal():
            continue
        return True
    return False


def travel(text: str) -> str | None:
    """The patient's own words about when they want to come, or None."""
    for sentence in re.split(r"(?<=[.!?;])\s+|\n+", text[:4000]):
        norm = normalise(sentence)
        if not norm:
            continue
        if _month_in(norm.split()) or any(pattern.search(norm) for pattern in _TRAVEL):
            return sentence.strip()[:160]
    return None
