"""Whether a question in the console's question box is only the command to scan (`scan_request`; build plan part 3b, step 8).

What is held here is the two-sided promise of a gate that draws the customer's credit: every command a person would write starts the
scan, and nothing that is a question does. The second half is the one that costs money when it is wrong, so it has the larger set and
each of its sentences is a near miss of a command: the command's own words with one more around them.
"""
from __future__ import annotations


import pytest

from diffox.service import scan_request
from diffox.service.scan_request import COMMANDS, asks_for_a_scan, normal


class TestNormal:
    def test_case_accents_the_dotless_i_and_punctuation_are_set_aside(self):
        assert normal("Yapay zekâyla tara!") == "yapay zekayla tara"
        assert normal("TARAMAYI BAŞLAT") == "taramayi baslat"
        assert normal("taramayı başlat") == "taramayi baslat", "the lower-case dotless i, which no accent mark takes away"
        assert normal("Analyser avec l’IA ?") == "analyser avec l'ia"
        assert normal("  Scan,   the   CODE...  ") == "scan the code"
        assert normal("Code-Scan starten") == "code scan starten"
        assert normal("¡Escanea el código!") == "escanea el codigo"

    def test_a_script_the_phrases_do_not_use_leaves_nothing_to_match(self):
        assert normal("сканировать") == ""
        assert not asks_for_a_scan("сканировать")


class TestTheCommands:
    def test_there_are_many_and_they_are_in_the_form_a_question_is_reduced_to(self):
        assert len(COMMANDS) > 300, "floor: six languages' verbs and objects are crossed, not a handful"
        assert all(c == normal(c) and c for c in COMMANDS), "every phrase is already what `normal` makes of it"

    @pytest.mark.parametrize("dress", [
        lambda c: c, lambda c: c.upper(), lambda c: c.title(), lambda c: f"  {c}  ", lambda c: f"{c}?", lambda c: f"{c}!",
        lambda c: f"{c}.", lambda c: f'"{c}"', lambda c: f"please {c}", lambda c: f"{c} please",
    ], ids=["plain", "upper", "title", "padded", "question-mark", "bang", "full-stop", "quoted", "please-first", "please-last"])
    def test_every_command_starts_a_scan_however_it_is_dressed(self, dress):
        missed = [c for c in sorted(COMMANDS) if not asks_for_a_scan(dress(c))]
        assert missed == [], missed[:5]


    def test_a_command_and_the_same_command_with_more_around_it(self):
        assert asks_for_a_scan("scan this repository")
        assert not asks_for_a_scan("scan this repository and tell me what you find")
        assert not asks_for_a_scan("could you scan this repository for secrets")
        assert asks_for_a_scan("kodu tara") and not asks_for_a_scan("kodu tara ve bana sonucu yaz")


class TestWhatIsNotACommand:
    #: Each is a question or a request that is not THE command: it names scanning, a scan's result, or a part of the repository.
    QUESTIONS = (
        "What did the scan find?", "How does the AI scan work?", "How long does a scan take?", "Does it scan for SQL injection?",
        "Can the scan be run on a schedule?", "Why was my code scanned?", "scan results", "scanning", "scanner", "analyse", "analysis",
        "scan this repository for hard-coded secrets and tell me where", "scan src/app.py", "scan the code in the payments folder",
        "run the tests", "start the server", "do you scan pull requests?", "what is a scan?", "scan or review?",
        "Kod taraması ne kadar sürer?", "Tarama neden başarısız oldu?", "taramanın sonucu ne", "tara bakalım ne var", "kodu tara ve yaz",
        "Wie lange dauert der Scan?", "Was hat der Scan gefunden?", "Scan die Datei auth.py", "scannen",
        "¿Cuánto tarda el escaneo?", "¿Qué encontró el escaneo?", "escanea el archivo auth.py", "escaneo",
        "Combien de temps dure l'analyse ?", "Qu'est-ce que l'analyse a trouvé ?", "analyse", "analyse ce fichier",
        "Quanto dura la scansione?", "Cosa ha trovato la scansione?", "scansiona il file auth.py", "scansione",
        "How is the authentication done in this repository?", "`APP_BASIC_AUTH` tanımlı değilse ne olur?", "", " ", "?!", "...",
    )

    @pytest.mark.parametrize("question", QUESTIONS)
    def test_a_question_that_only_mentions_scanning_goes_to_the_model(self, question):
        assert not asks_for_a_scan(question), question

    def test_the_set_is_not_trivially_empty_and_each_one_is_near_a_command(self):
        """A POSITIVE CONTROL FOR THE NEGATIVE SET: the same function says yes to a command next door."""
        assert len(self.QUESTIONS) > 40
        assert asks_for_a_scan("scan this repository") and asks_for_a_scan("kodu tara")

    def test_a_polite_word_is_set_aside_only_at_the_ends(self):
        assert asks_for_a_scan("scan please") and asks_for_a_scan("please scan") and asks_for_a_scan("lütfen kodu tara")
        assert not asks_for_a_scan("scan please the code"), "in the middle it is no politeness, it is another phrase"

    def test_a_paragraph_is_never_a_command_whatever_it_ends_with(self, monkeypatch):
        """THE LENGTH GUARD, asked with a ceiling low enough for a real command to cross it: above it nothing is a command."""
        assert asks_for_a_scan("scan this repository")
        monkeypatch.setattr(scan_request, "LONGEST", 10)
        assert not asks_for_a_scan("scan this repository"), "longer than the ceiling"
        assert asks_for_a_scan("scan"), "positive control: under it, still a command"
