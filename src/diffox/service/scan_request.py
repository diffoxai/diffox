"""Whether a question typed into the console's question box is only the COMMAND to scan the repository.

A person who writes "kodu tara" or "scan this repository" has asked for the code scan the "Scan with AI" button starts, so the box
starts it (`console._ask`, trigger `ask`) and takes them to the report instead of putting the words to the model. Nothing else
draws their credit: the scan is theirs, asked for in their own words, as a press of the button is.

PRECISION OVER RECALL, ON PURPOSE. A scan draws the customer's credit, and a question that merely mentions scanning — "what did the
scan find?", "does it scan for SQL injection?", "scan this repository for hard-coded secrets and tell me where" — is a question for
the model, which can answer it and spends nothing the customer did not choose. So a question is a command only when the WHOLE of it
is one of the phrases below, after case, accents and punctuation are set aside; one word more and it is not. Missing a phrase costs
a model answer; a wrong match costs a scan nobody asked for, and the first is the cheaper mistake.

The phrases are built from small parts per language (the verb, what it is done to, "with AI") and not typed out, so a test can list
every one and the button's own labels are held to be among them (`test_asking_for_a_scan.py`). The six languages are the
console's; a language the console does not speak sends its words to the model, as before.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Iterable

#: Longer than this is a question, whatever it says: no command is a paragraph. A guard before the phrase test, not a measurement.
LONGEST = 120


def normal(text: str) -> str:
    """`text` as the phrases are written: lower case, accents and the dotless i set aside, anything that is not a letter, a digit or an
    apostrophe a space, and the spaces single. "Yapay zekâyla tara!" is "yapay zekayla tara"; "Analyser avec l’IA ?" is
    "analyser avec l'ia"."""
    folded = unicodedata.normalize("NFKD", text.casefold())
    bare = "".join(ch for ch in folded if not unicodedata.combining(ch)).replace("ı", "i")
    bare = bare.replace("’", "'").replace("‘", "'")
    return " ".join(re.sub(r"[^a-z0-9' ]+", " ", bare).split())


def _cross(*parts: Iterable[str]) -> set:
    """Every way of taking one alternative from each part in turn, joined by single spaces ("" is no word at all)."""
    made = {""}
    for alternatives in parts:
        made = {" ".join(f"{head} {tail}".split()) for head in made for tail in alternatives}
    return made


def _build() -> frozenset:
    phrases: set = set()
    # ENGLISH. "scan" alone, "scan this repository", "scan the code with AI", and the nouns one runs or starts.
    en_what = ("", "this repo", "this repository", "the repo", "the repository", "my repo", "my repository", "this code",
               "the code", "my code", "this codebase", "the codebase", "my codebase")
    phrases |= _cross(("scan",), en_what, ("", "with ai", "now"))
    phrases |= _cross(("run", "start", "do"), ("a scan", "an ai scan", "a code scan", "an ai code scan"),
                      ("", "of this repo", "of this repository", "of the repo", "of the repository", "of my code", "of the code"))
    phrases |= {"scan again", "rescan"}
    # TURKISH puts the verb last: "bu depoyu yapay zekâyla tara". The noun-and-verb forms take "yap", "başlat" and "çalıştır".
    tr_what = ("", "kodu", "depoyu", "bu depoyu", "bu kodu", "reposunu", "bu reposunu", "kod tabanini", "bu kod tabanini")
    phrases |= _cross(tr_what, ("", "yapay zekayla", "yapay zeka ile"), ("tara",))
    phrases |= _cross(("tarama", "kod taramasi", "yapay zeka taramasi"), ("yap", "baslat", "calistir"))
    phrases |= _cross(("taramayi", "kod taramasini", "yapay zeka taramasini"), ("baslat", "calistir", "yap"))
    phrases |= {"yeniden tara", "tekrar tara"}
    # GERMAN: "scanne den Code", "Code scannen", "mit KI scannen", "Scan starten", "starte einen Scan".
    de_what = ("", "den code", "diesen code", "meinen code", "das repository", "dieses repository", "mein repository", "das repo",
               "dieses repo", "die codebasis")
    phrases |= _cross(("scanne", "scan"), de_what, ("", "mit ki"))
    # The infinitive is a command with an object or "mit KI"; "scannen" alone is also the noun ("das Scannen"), so it is a question.
    phrases |= _cross(("code", "den code", "das repository", "dieses repository", "das repo", "repository", "repo"),
                      ("", "mit ki"), ("scannen",))
    phrases |= {"mit ki scannen"}
    phrases |= _cross(("starte",), ("einen", ""), ("scan", "ki scan", "code scan"))
    phrases |= _cross(("scan", "ki scan", "code scan"), ("starten", "durchfuhren"))
    phrases |= _cross(("fuhre",), ("einen",), ("scan", "ki scan", "code scan"), ("durch",))
    phrases |= {"erneut scannen"}
    # SPANISH: "escanea el código", "escanear con IA", "inicia un escaneo", "haz un escaneo".
    es_what = ("", "el repositorio", "este repositorio", "mi repositorio", "el repo", "este repo", "el codigo", "este codigo",
               "mi codigo")
    phrases |= _cross(("escanea", "escanear"), es_what, ("", "con ia"))
    phrases |= _cross(("inicia", "iniciar", "lanza", "lanzar", "ejecuta", "ejecutar", "haz", "hacer"),
                      ("un escaneo", "el escaneo", "un escaneo con ia", "un escaneo de codigo"))
    phrases |= {"volver a escanear", "escanea de nuevo", "escanear de nuevo"}
    # FRENCH names the action "analyse", which is also a noun and a question word's neighbour, so it is a command only with an
    # object or "avec l'IA"; "scanne" and the noun-and-verb forms stand on their own.
    fr_what = ("le depot", "ce depot", "mon depot", "le code", "ce code", "mon code", "le repo", "ce repo")
    phrases |= _cross(("scanne", "scanner", "analyse", "analyser"), fr_what, ("", "avec l'ia"))
    phrases |= _cross(("scanne", "scanner", "analyse", "analyser"), ("avec l'ia",))
    phrases |= _cross(("lance", "lancer", "demarre", "demarrer", "fais", "faire"),
                      ("une analyse", "une analyse par ia", "une analyse de code", "un scan", "un scan par ia", "un scan de code"))
    phrases |= {"analyser de nouveau", "analyse de nouveau"}
    # ITALIAN: "scansiona il codice", "scansiona con l'IA", "avvia una scansione", "fai una scansione".
    it_what = ("", "il repository", "questo repository", "il mio repository", "il repo", "questo repo", "il codice",
               "questo codice", "il mio codice")
    phrases |= _cross(("scansiona", "scansionare"), it_what, ("", "con ia", "con l'ia"))
    phrases |= _cross(("avvia", "avviare", "lancia", "lanciare", "esegui", "eseguire", "fai", "fare"),
                      ("una scansione", "la scansione", "scansione", "una scansione con ia", "una scansione del codice"))
    phrases |= {"scansiona di nuovo", "scansionare di nuovo"}
    phrases.discard("")
    return frozenset(normal(p) for p in phrases)


#: Every command, in the form `normal` gives a question.
COMMANDS = _build()

#: Words a person adds to be polite to a box; they are no part of the command and are set aside before the test.
_POLITE = ("please", "lutfen", "bitte", "por favor", "s'il te plait", "s'il vous plait", "per favore", "pls", "plz")


def _without_politeness(words: str) -> str:
    for polite in _POLITE:
        if words.startswith(polite + " "):
            words = words[len(polite) + 1:]
        if words.endswith(" " + polite):
            words = words[:-len(polite) - 1]
    return words


def asks_for_a_scan(question: str) -> bool:
    """True when the WHOLE of `question` is one command of `COMMANDS` (see the module's note on why only the whole)."""
    if not question or len(question) > LONGEST:
        return False
    return _without_politeness(normal(question)) in COMMANDS
