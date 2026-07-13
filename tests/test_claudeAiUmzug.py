# -*- coding: utf-8 -*-
"""Unit-Tests für src/claudeAiUmzug.py.

Alle externen Abhängigkeiten (Netzwerk, 'claude'-CLI) werden gemockt;
Dateisystemzugriffe laufen in temporären Ordnern.
"""

import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")
)

import claudeAiUmzug  # noqa: E402
from claudeAiUmzug import (  # noqa: E402
    ApiFehler,
    ChatFormatierer,
    ClaudeAiClient,
    DateiHelfer,
    ExportOrdner,
    Exporteur,
    Importeur,
)

# Pausen zwischen API-Anfragen würden die Tests nur verlangsamen
claudeAiUmzug.PAUSE_SEKUNDEN = 0


class GefaelschteAntwort:
    """Nachbildung der urllib-Antwort für gemockte HTTP-Aufrufe."""

    def __init__(self, daten):
        self._daten = json.dumps(daten).encode("utf-8")
        self.headers = {}

    def read(self):
        return self._daten

    def __enter__(self):
        return self

    def __exit__(self, *argumente):
        return False


class TestDateiHelfer(unittest.TestCase):
    """Tests für Dateinamen-Säuberung und Kollisionsbehandlung."""

    def test_dateinameSaeubernEntferntGefaehrlicheZeichen(self):
        self.assertEqual(
            DateiHelfer.dateinameSaeubern("Aquarium/Fische: Doku"),
            "Aquarium-Fische- Doku",
        )

    def test_dateinameSaeubernLeererNameErgibtStandard(self):
        self.assertEqual(DateiHelfer.dateinameSaeubern("   "), "Unbenannt")
        self.assertEqual(DateiHelfer.dateinameSaeubern(None, "Chat"), "Chat")

    def test_dateinameSaeubernBegrenztLaenge(self):
        self.assertEqual(len(DateiHelfer.dateinameSaeubern("x" * 200)), 80)

    def test_eindeutigerPfadNummeriertBeiKollision(self):
        with tempfile.TemporaryDirectory() as ordner:
            erster = DateiHelfer.eindeutigerPfad(ordner, "chat", ".md")
            DateiHelfer.schreiben(erster, "a")
            zweiter = DateiHelfer.eindeutigerPfad(ordner, "chat", ".md")
            self.assertEqual(os.path.basename(zweiter), "chat (2).md")


class TestChatFormatierer(unittest.TestCase):
    """Tests für die Umwandlung von Chat-Rohdaten in Markdown."""

    def test_nachrichtTextBevorzugtTextFeld(self):
        self.assertEqual(ChatFormatierer.nachrichtText({"text": "Hallo"}), "Hallo")

    def test_nachrichtTextLiestContentBloecke(self):
        nachricht = {
            "content": [
                {"type": "text", "text": "Teil 1"},
                {"type": "tool_use"},
                {"type": "text", "text": "Teil 2"},
            ]
        }
        self.assertEqual(
            ChatFormatierer.nachrichtText(nachricht), "Teil 1\n\n*[tool_use]*\n\nTeil 2"
        )

    def test_alsMarkdownEnthaeltSprecherUndAnhang(self):
        chat = {
            "name": "Testchat",
            "created_at": "2026-01-01",
            "chat_messages": [
                {
                    "sender": "human",
                    "text": "Frage?",
                    "attachments": [
                        {"file_name": "notiz.txt", "extracted_content": "Inhalt"}
                    ],
                },
                {"sender": "assistant", "text": "Antwort."},
            ],
        }
        markdown = ChatFormatierer.alsMarkdown(chat, "Projekt X")
        self.assertIn("# Testchat", markdown)
        self.assertIn("Projekt: Projekt X", markdown)
        self.assertIn("🧑 Mensch", markdown)
        self.assertIn("🤖 Claude", markdown)
        self.assertIn("📎 Anhang: notiz.txt", markdown)
        self.assertIn("Inhalt", markdown)


class TestClaudeAiClient(unittest.TestCase):
    """Tests für den API-Client mit gemocktem urllib."""

    def setUp(self):
        self.client = ClaudeAiClient("sk-ant-test")

    @mock.patch("claudeAiUmzug.urllib.request.urlopen")
    def test_anfrageSendetCookieUndParsedJson(self, urlopenMock):
        urlopenMock.return_value = GefaelschteAntwort([{"uuid": "1"}])
        ergebnis = self.client.anfrage("GET", "/organizations")
        self.assertEqual(ergebnis, [{"uuid": "1"}])
        anfrageObjekt = urlopenMock.call_args[0][0]
        self.assertEqual(
            anfrageObjekt.get_header("Cookie"), "sessionKey=sk-ant-test"
        )

    @mock.patch("claudeAiUmzug.CHAT_SEITENGROESSE", 2)
    def test_chatUebersichtBlaettertUeberAlleSeiten(self):
        # Zwei volle Seiten und eine Restseite – erst die dritte beendet die Schleife
        seiten = [[{"uuid": "c1"}, {"uuid": "c2"}],
                  [{"uuid": "c3"}, {"uuid": "c4"}],
                  [{"uuid": "c5"}]]
        self.client.anfrage = mock.Mock(side_effect=seiten)
        chats = self.client.chatUebersicht("org-1")
        self.assertEqual([c["uuid"] for c in chats], ["c1", "c2", "c3", "c4", "c5"])
        aufgerufenePfade = [aufruf.args[1] for aufruf in self.client.anfrage.call_args_list]
        self.assertEqual(aufgerufenePfade, [
            "/organizations/org-1/chat_conversations?limit=2&offset=0",
            "/organizations/org-1/chat_conversations?limit=2&offset=2",
            "/organizations/org-1/chat_conversations?limit=2&offset=4",
        ])

    @mock.patch("claudeAiUmzug.CHAT_SEITENGROESSE", 2)
    def test_chatUebersichtEinzelneUnvolleSeiteBeendetSofort(self):
        self.client.anfrage = mock.Mock(return_value=[{"uuid": "c1"}])
        chats = self.client.chatUebersicht("org-1")
        self.assertEqual(len(chats), 1)
        self.client.anfrage.assert_called_once()

    @mock.patch("claudeAiUmzug.urllib.request.urlopen")
    def test_anfrage403WirdVerstaendlicherApiFehler(self, urlopenMock):
        import urllib.error

        urlopenMock.side_effect = urllib.error.HTTPError(
            "url", 403, "Forbidden", {}, None
        )
        with self.assertRaises(ApiFehler) as kontext:
            self.client.anfrage("GET", "/organizations")
        self.assertIn("403", str(kontext.exception))
        self.assertIn("Session-Key", str(kontext.exception))

    @mock.patch("claudeAiUmzug.urllib.request.urlopen")
    def test_organisationenFiltertAufChatFaehigkeit(self, urlopenMock):
        urlopenMock.return_value = GefaelschteAntwort(
            [
                {"uuid": "a", "name": "MitChat", "capabilities": ["chat", "claude_max"]},
                {"uuid": "b", "name": "OhneChat", "capabilities": ["api"]},
            ]
        )
        organisationen = self.client.organisationen()
        self.assertEqual([org["name"] for org in organisationen], ["MitChat"])


class ExportOrdnerTestBasis(unittest.TestCase):
    """Basisklasse: legt einen exportierten Beispiel-Projektordner an."""

    def setUp(self):
        self.tempOrdner = tempfile.TemporaryDirectory()
        self.exportPfad = self.tempOrdner.name
        projektOrdner = os.path.join(self.exportPfad, "Testprojekt")
        DateiHelfer.jsonSchreiben(
            os.path.join(projektOrdner, "projekt.json"),
            {"uuid": "p-1", "name": "Testprojekt", "description": "Beschreibung"},
        )
        DateiHelfer.schreiben(
            os.path.join(projektOrdner, "ANWEISUNGEN.md"), "Sei hilfreich."
        )
        DateiHelfer.schreiben(
            os.path.join(projektOrdner, "Wissen", "fakten.md"), "Fakt 1"
        )
        DateiHelfer.schreiben(
            os.path.join(projektOrdner, "Chats", "Planung.md"), "# Planung"
        )
        DateiHelfer.schreiben(
            os.path.join(projektOrdner, "Chats", "Planung.ÜBERGABE.md"),
            "# Übergabe – Planung",
        )

    def tearDown(self):
        self.tempOrdner.cleanup()


class TestExportOrdner(ExportOrdnerTestBasis):
    """Tests für das Einlesen der Export-Ordnerstruktur."""

    def test_projektOrdnerFindetNurOrdnerMitProjektJson(self):
        os.makedirs(os.path.join(self.exportPfad, "KeinProjekt"))
        exportOrdner = ExportOrdner(self.exportPfad)
        gefunden = [os.path.basename(o) for o in exportOrdner.projektOrdner()]
        self.assertEqual(gefunden, ["Testprojekt"])

    def test_projektDatenLadenLiefertAlleBestandteile(self):
        exportOrdner = ExportOrdner(self.exportPfad)
        projektOrdner = exportOrdner.projektOrdner()[0]
        projekt, anweisungen, wissen, uebergaben = exportOrdner.projektDatenLaden(
            projektOrdner
        )
        self.assertEqual(projekt["name"], "Testprojekt")
        self.assertEqual(anweisungen, "Sei hilfreich.")
        self.assertEqual(wissen, [("fakten.md", "Fakt 1")])
        self.assertEqual(uebergaben, [("Übergabe – Planung.md", "# Übergabe – Planung")])

    def test_chatDateienIgnoriertUebergaben(self):
        exportOrdner = ExportOrdner(self.exportPfad)
        projektOrdner = exportOrdner.projektOrdner()[0]
        chatDateien = [os.path.basename(p) for p in exportOrdner.chatDateien(projektOrdner)]
        self.assertEqual(chatDateien, ["Planung.md"])


class TestExporteur(unittest.TestCase):
    """Tests für den Export mit gefälschtem API-Client."""

    def test_ausfuehrenSchreibtVollstaendigeStruktur(self):
        client = mock.Mock()
        client.projekte.return_value = [
            {
                "uuid": "p-1",
                "name": "Projekt A",
                "prompt_template": "Anweisung",
                "archived_at": None,
            },
            {"uuid": "p-2", "name": "Archiviert", "archived_at": "2025-01-01"},
        ]
        client.chatUebersicht.return_value = [
            {"uuid": "c-1", "name": "Chat 1", "project_uuid": "p-1"}
        ]
        client.wissensDokumente.return_value = [
            {"file_name": "doc.md", "content": "Inhalt"},
            {"file_name": "scan.pdf", "content": ""},
        ]
        client.chatLaden.return_value = {
            "uuid": "c-1",
            "name": "Chat 1",
            "chat_messages": [{"sender": "human", "text": "Hi"}],
        }
        org = {"uuid": "org-1", "name": "Org", "roh": {}}
        with tempfile.TemporaryDirectory() as ziel:
            Exporteur(client, org, ziel).ausfuehren(mitArchivierten=False)
            projektOrdner = os.path.join(ziel, "Projekt A")
            self.assertTrue(os.path.isfile(os.path.join(ziel, "export.json")))
            self.assertTrue(os.path.isfile(os.path.join(projektOrdner, "projekt.json")))
            with open(os.path.join(projektOrdner, "ANWEISUNGEN.md")) as f:
                self.assertEqual(f.read(), "Anweisung")
            self.assertTrue(
                os.path.isfile(os.path.join(projektOrdner, "Wissen", "doc.md"))
            )
            self.assertTrue(
                os.path.isfile(os.path.join(projektOrdner, "MANUELL-NACHLADEN.md"))
            )
            self.assertTrue(
                os.path.isfile(os.path.join(projektOrdner, "Chats", "Chat 1.md"))
            )
            # Archivierte Projekte werden ohne --mit-archivierten ausgelassen
            self.assertFalse(os.path.isdir(os.path.join(ziel, "Archiviert")))


class TestImporteur(ExportOrdnerTestBasis):
    """Tests für den Import mit gefälschtem API-Client."""

    def _importeur(self, client, force=False, ohneUebergaben=False):
        org = {"uuid": "org-2", "name": "Ziel-Org", "roh": {}}
        return Importeur(
            client, org, ExportOrdner(self.exportPfad),
            ohneUebergaben=ohneUebergaben, force=force,
        )

    def test_neuesProjektWirdVollstaendigAngelegt(self):
        client = mock.Mock()
        client.projekte.return_value = []
        client.projektAnlegen.return_value = {"uuid": "neu-1"}
        importeur = self._importeur(client)
        importeur.ausfuehren(importeur.planErstellen())
        client.projektAnlegen.assert_called_once_with(
            "org-2", "Testprojekt", "Beschreibung"
        )
        client.projektAktualisieren.assert_called_once_with(
            "org-2", "neu-1", {"prompt_template": "Sei hilfreich."}
        )
        hochgeladeneNamen = [
            aufruf.args[2] for aufruf in client.wissensDokumentAnlegen.call_args_list
        ]
        self.assertEqual(hochgeladeneNamen, ["fakten.md", "Übergabe – Planung.md"])
        self.assertTrue(os.path.isfile(os.path.join(self.exportPfad, "BERICHT.md")))

    def test_vorhandenesProjektWirdOhneForceUebersprungen(self):
        client = mock.Mock()
        client.projekte.return_value = [{"uuid": "alt-1", "name": "Testprojekt"}]
        importeur = self._importeur(client)
        importeur.ausfuehren(importeur.planErstellen())
        client.projektAnlegen.assert_not_called()
        client.wissensDokumentAnlegen.assert_not_called()

    def test_forceErgaenztNurFehlendeDokumente(self):
        client = mock.Mock()
        client.projekte.return_value = [{"uuid": "alt-1", "name": "Testprojekt"}]
        client.wissensDokumente.return_value = [{"file_name": "fakten.md"}]
        importeur = self._importeur(client, force=True)
        importeur.ausfuehren(importeur.planErstellen())
        hochgeladeneNamen = [
            aufruf.args[2] for aufruf in client.wissensDokumentAnlegen.call_args_list
        ]
        self.assertEqual(hochgeladeneNamen, ["Übergabe – Planung.md"])

    def test_ohneUebergabenLaedtKeineUebergabenHoch(self):
        client = mock.Mock()
        client.projekte.return_value = []
        client.projektAnlegen.return_value = {"uuid": "neu-1"}
        importeur = self._importeur(client, ohneUebergaben=True)
        importeur.ausfuehren(importeur.planErstellen())
        hochgeladeneNamen = [
            aufruf.args[2] for aufruf in client.wissensDokumentAnlegen.call_args_list
        ]
        self.assertEqual(hochgeladeneNamen, ["fakten.md"])

    def test_planFilterNurFindetPassendeProjekte(self):
        importeur = self._importeur(mock.Mock())
        plan = importeur.planErstellen(nurFilter="testpro")
        self.assertEqual(len(plan), 1)


class TestUebergabenErsteller(ExportOrdnerTestBasis):
    """Tests für die Übergabe-Erzeugung mit gemocktem 'claude'-Aufruf."""

    @mock.patch("claudeAiUmzug.subprocess.run")
    def test_erzeugtUebergabeNurFuerChatsOhneVorhandene(self, runMock):
        # Zweiten Chat ohne Übergabe anlegen; "Planung" hat schon eine
        DateiHelfer.schreiben(
            os.path.join(self.exportPfad, "Testprojekt", "Chats", "Neu.md"), "# Neu"
        )
        runMock.return_value = mock.Mock(returncode=0, stdout="# Übergabe – Neu", stderr="")
        claudeAiUmzug.UebergabenErsteller(ExportOrdner(self.exportPfad)).ausfuehren()
        runMock.assert_called_once()
        self.assertIn("claude", runMock.call_args.args[0][0])
        uebergabePfad = os.path.join(
            self.exportPfad, "Testprojekt", "Chats", "Neu.ÜBERGABE.md"
        )
        with open(uebergabePfad, encoding="utf-8") as f:
            self.assertEqual(f.read(), "# Übergabe – Neu\n")


if __name__ == "__main__":
    unittest.main()
