#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
claudeAiUmzug.py

Zieht claude.ai-Projekte (Web-App) von einem Login zu einem anderen um.

Übertragen werden: Projektname, Beschreibung, Projekt-Anweisungen und die
Textdateien aus dem Projektwissen. Chat-Verläufe lassen sich technisch nicht
in einen anderen Account schreiben – sie werden als Markdown-Archiv
exportiert und können mit dem Befehl "uebergaben" zu Übergabedateien
zusammengefasst werden, die man im neuen Account in einen neuen Chat gibt
(standardmäßig lädt "import" sie zusätzlich ins Projektwissen hoch).

Verwendung:
  src/claudeAiUmzug.py export     [-o ORDNER] [--mit-archivierten]
  src/claudeAiUmzug.py uebergaben [EXPORTORDNER]
  src/claudeAiUmzug.py import     EXPORTORDNER [--ohne-uebergaben] [--nur NAME]
                                  [--force] [--ja]
  src/claudeAiUmzug.py liste      EXPORTORDNER

Session-Keys:
  "export" nutzt die Umgebungsvariable CLAUDE_SESSION_ALT, "import"
  CLAUDE_SESSION_NEU. Ist die Variable nicht gesetzt, fragt das Skript
  verdeckt nach. Der Key ist der Wert des Cookies "sessionKey" auf
  https://claude.ai (DevTools → Application/Storage → Cookies → claude.ai).
  Keys werden nie auf die Platte geschrieben.

Hinweis: Das Skript nutzt die interne claude.ai-API (inoffiziell, derselbe
Weg wie z. B. ClaudeSync) und arbeitet ausschließlich mit den eigenen
Accounts und Daten des Nutzers. Details: docs/entscheidungen/.
"""

import argparse
import getpass
import gzip
import json
import logging
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

# --------------------------------------------------------------- Konfiguration ---

API_BASIS = os.environ.get("CLAUDE_API_BASIS", "https://claude.ai/api")
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:129.0) "
    "Gecko/20100101 Firefox/129.0"
)
PAUSE_SEKUNDEN = float(os.environ.get("CLAUDE_UMZUG_PAUSE", "0.4"))
CHAT_SEITENGROESSE = 100
UEBERGABE_SUFFIX = ".ÜBERGABE.md"
LOG_LEVEL = os.environ.get("CLAUDE_UMZUG_LOGLEVEL", "WARNING")

logging.basicConfig(
    level=getattr(logging, LOG_LEVEL.upper(), logging.WARNING),
    format="%(asctime)s | %(levelname)s | %(funcName)s | %(message)s",
)
logger = logging.getLogger("claudeAiUmzug")

UEBERGABE_PROMPT = """Du bekommst über die Standardeingabe das vollständige \
Transkript eines claude.ai-Chats aus dem Projekt "{projekt}". Der Chat heißt \
"{chat}". Erstelle daraus eine Übergabedatei, mit der ein neuer Chat in einem \
anderen Account nahtlos weiterarbeiten kann.

Antworte NUR mit Markdown in genau dieser Struktur:

# Übergabe – {chat}

## Zweck des Chats
## Entscheidungen & Ergebnisse
## Offener Stand & nächste Schritte
## Wichtige Fakten & Bezüge
## Einstiegs-Prompt
(Ein wörtlich verwendbarer Prompt, mit dem der neue Chat die Arbeit fortsetzt.)

Fasse präzise zusammen, erfinde nichts hinzu, übernimm konkrete Namen, Zahlen \
und Formulierungen aus dem Transkript."""


def fehlerBeenden(text, code=1):
    """Gibt eine Fehlermeldung aus und beendet das Programm.

    Parameter:
        text: Menschenlesbare Fehlermeldung.
        code: Exit-Code des Prozesses (Standard: 1).
    """
    logger.error(text)
    print(f"FEHLER: {text}", file=sys.stderr)
    sys.exit(code)


def info(text):
    """Gibt eine eingerückte Statuszeile auf der Konsole aus."""
    print(f"  {text}")


class ApiFehler(Exception):
    """Fehler bei der Kommunikation mit der claude.ai-API."""


# ------------------------------------------------------------------ API-Client ---

class ClaudeAiClient:
    """Minimaler Client für die interne claude.ai-API (Cookie-Authentifizierung).

    Der Client kennt nur die für den Umzug nötigen Endpunkte und legt nach
    jeder Anfrage eine kurze Pause ein, um die API nicht zu belasten.
    """

    def __init__(self, sessionKey):
        """Parameter: sessionKey – Wert des sessionKey-Cookies (sk-ant-…)."""
        self.sessionKey = sessionKey

    def anfrage(self, methode, pfad, daten=None):
        """Führt eine HTTP-Anfrage gegen die API aus.

        Parameter:
            methode: HTTP-Methode (GET, POST, PUT, …).
            pfad: API-Pfad relativ zur Basis (z. B. "/organizations").
            daten: Optionales Dict, wird als JSON-Body gesendet.
        Rückgabe: Deserialisierte JSON-Antwort oder None bei leerem Body.
        Wirft: ApiFehler bei HTTP-, Netzwerk- oder Formatproblemen.
        """
        url = f"{API_BASIS}{pfad}"
        anfrageObjekt = urllib.request.Request(url, method=methode)
        anfrageObjekt.add_header("User-Agent", USER_AGENT)
        anfrageObjekt.add_header("Content-Type", "application/json")
        anfrageObjekt.add_header("Accept-Encoding", "gzip")
        anfrageObjekt.add_header("Cookie", f"sessionKey={self.sessionKey}")
        if daten is not None:
            anfrageObjekt.data = json.dumps(daten).encode("utf-8")
        try:
            logger.debug("%s %s", methode, url)
            with urllib.request.urlopen(anfrageObjekt, timeout=60) as antwort:
                inhalt = antwort.read()
                if antwort.headers.get("Content-Encoding") == "gzip":
                    inhalt = gzip.decompress(inhalt)
                if not inhalt:
                    return None
                return json.loads(inhalt.decode("utf-8"))
        except urllib.error.HTTPError as httpFehler:
            self._httpFehlerBehandeln(httpFehler)
        except urllib.error.URLError as urlFehler:
            logger.error("Verbindung zu %s fehlgeschlagen: %s", url, urlFehler)
            raise ApiFehler(f"Verbindung fehlgeschlagen ({url}): {urlFehler}") from urlFehler
        except json.JSONDecodeError as jsonFehler:
            logger.error("Ungültiges JSON von %s: %s", url, jsonFehler)
            raise ApiFehler(
                "Antwort war kein gültiges JSON – vermutlich hat Cloudflare die "
                f"Anfrage abgefangen (Session-Key korrekt?): {jsonFehler}"
            ) from jsonFehler
        finally:
            time.sleep(PAUSE_SEKUNDEN)

    def _httpFehlerBehandeln(self, httpFehler):
        """Übersetzt einen HTTPError in einen menschenlesbaren ApiFehler.

        Parameter: httpFehler – der abgefangene urllib.error.HTTPError.
        Wirft: ApiFehler mit Kontext und eingebetteter Originalmeldung.
        """
        try:
            inhalt = httpFehler.read()
            if httpFehler.headers.get("Content-Encoding") == "gzip":
                inhalt = gzip.decompress(inhalt)
            text = inhalt.decode("utf-8", errors="replace")
        except Exception:
            text = ""
        logger.error("HTTP %s: %s", httpFehler.code, text[:300])
        if httpFehler.code in (401, 403):
            raise ApiFehler(
                f"HTTP {httpFehler.code} – Zugriff verweigert. Meist ist der "
                "Session-Key abgelaufen/falsch, oder Cloudflare blockiert das "
                "Skript. Bitte frisch eingeloggt einen neuen sessionKey-Cookie "
                "kopieren."
            ) from httpFehler
        if httpFehler.code == 429:
            hinweis = ""
            try:
                # claude.ai liefert den Zeitpunkt der Freigabe im Fehlertext mit
                antwortDaten = json.loads(text)
                resetsAt = json.loads(antwortDaten["error"]["message"])["resetsAt"]
                lokal = datetime.fromtimestamp(resetsAt, tz=timezone.utc).astimezone()
                hinweis = f" Weiter geht es ab {lokal.strftime('%d.%m.%Y %H:%M %Z')}."
            except Exception:
                pass
            raise ApiFehler(f"HTTP 429 – Zu viele Anfragen.{hinweis}") from httpFehler
        raise ApiFehler(f"HTTP {httpFehler.code}: {text[:300]}") from httpFehler

    def organisationen(self):
        """Listet die Organisationen des Accounts mit Chat-Zugriff.

        Rückgabe: Liste von Dicts mit uuid, name und roh (Original-Antwort).
        """
        antwort = self.anfrage("GET", "/organizations") or []
        return [
            {"uuid": org["uuid"], "name": org.get("name", "?"), "roh": org}
            for org in antwort
            if "chat" in set(org.get("capabilities", []))
        ]

    def projekte(self, orgId):
        """Listet alle Projekte einer Organisation (Roh-Dicts der API)."""
        return self.anfrage("GET", f"/organizations/{orgId}/projects") or []

    def projektAnlegen(self, orgId, name, beschreibung=""):
        """Legt ein privates Projekt an und gibt das neue Projekt-Dict zurück."""
        return self.anfrage(
            "POST",
            f"/organizations/{orgId}/projects",
            {"name": name, "description": beschreibung, "is_private": True},
        )

    def projektAktualisieren(self, orgId, projektId, daten):
        """Aktualisiert Felder eines Projekts (z. B. prompt_template)."""
        return self.anfrage("PUT", f"/organizations/{orgId}/projects/{projektId}", daten)

    def wissensDokumente(self, orgId, projektId):
        """Listet die Projektwissen-Dokumente eines Projekts."""
        return self.anfrage(
            "GET", f"/organizations/{orgId}/projects/{projektId}/docs"
        ) or []

    def wissensDokumentAnlegen(self, orgId, projektId, dateiName, inhalt):
        """Lädt ein Textdokument ins Projektwissen hoch."""
        return self.anfrage(
            "POST",
            f"/organizations/{orgId}/projects/{projektId}/docs",
            {"file_name": dateiName, "content": inhalt},
        )

    def chatUebersicht(self, orgId):
        """Listet alle Chats der Organisation (ohne Nachrichteninhalte).

        Die API liefert die Liste seitenweise – ohne Blätterung fehlen Chats
        (beim Erstexport kamen so nur 12 von 30 an, siehe KI-44). Es wird so
        lange geblättert, bis eine Seite weniger als CHAT_SEITENGROESSE
        Einträge enthält.
        Rückgabe: Liste aller Chat-Dicts.
        """
        alleChats = []
        offset = 0
        while True:
            antwort = self.anfrage(
                "GET",
                f"/organizations/{orgId}/chat_conversations"
                f"?limit={CHAT_SEITENGROESSE}&offset={offset}",
            )
            if isinstance(antwort, dict):
                antwort = antwort.get("data") or antwort.get("conversations") or []
            seite = antwort or []
            alleChats.extend(seite)
            if len(seite) < CHAT_SEITENGROESSE:
                return alleChats
            offset += CHAT_SEITENGROESSE

    def chatLaden(self, orgId, chatId):
        """Lädt einen Chat samt vollständigem Nachrichtenverlauf."""
        return self.anfrage(
            "GET",
            f"/organizations/{orgId}/chat_conversations/{chatId}?rendering_mode=raw",
        )


# ---------------------------------------------------------------------- Helfer ---

class DateiHelfer:
    """Zustandslose Hilfsfunktionen für Dateinamen und Dateizugriffe."""

    @staticmethod
    def dateinameSaeubern(name, standard="Unbenannt"):
        """Macht einen Namen als Dateiname nutzbar.

        Parameter:
            name: Roher Name (darf leer oder None sein).
            standard: Ersatzname, falls nichts Brauchbares übrig bleibt.
        Rückgabe: Bereinigter Name (max. 80 Zeichen, ohne / \\ : Steuerzeichen).
        """
        name = (name or "").strip() or standard
        name = re.sub(r"[/\\:\x00-\x1f]", "-", name)
        name = re.sub(r"\s+", " ", name).strip(". ")
        return name[:80] or standard

    @staticmethod
    def eindeutigerPfad(ordner, name, endung=""):
        """Liefert einen noch nicht existierenden Pfad, nummeriert bei Kollision.

        Rückgabe: Pfad wie "<ordner>/<name><endung>" bzw. "… (2)<endung>".
        """
        kandidat = os.path.join(ordner, name + endung)
        zaehler = 2
        while os.path.exists(kandidat):
            kandidat = os.path.join(ordner, f"{name} ({zaehler}){endung}")
            zaehler += 1
        return kandidat

    @staticmethod
    def schreiben(pfad, inhalt):
        """Schreibt Text UTF-8-kodiert und legt fehlende Ordner an."""
        os.makedirs(os.path.dirname(pfad), exist_ok=True)
        with open(pfad, "w", encoding="utf-8") as datei:
            datei.write(inhalt)

    @staticmethod
    def jsonSchreiben(pfad, daten):
        """Schreibt ein Objekt als lesbares JSON (UTF-8, eingerückt)."""
        DateiHelfer.schreiben(pfad, json.dumps(daten, indent=2, ensure_ascii=False))


class ChatFormatierer:
    """Wandelt Chat-Rohdaten der API in lesbares Markdown um."""

    @staticmethod
    def nachrichtText(nachricht):
        """Extrahiert den Text einer Chat-Nachricht.

        Die API liefert Text entweder direkt im Feld "text" oder als Liste von
        Inhaltsblöcken im Feld "content".
        Rückgabe: Zusammengefügter Text (leerer String, wenn nichts da ist).
        """
        if nachricht.get("text"):
            return nachricht["text"]
        teile = []
        for teil in nachricht.get("content") or []:
            if isinstance(teil, dict):
                if teil.get("text"):
                    teile.append(teil["text"])
                elif teil.get("type") and teil.get("type") != "text":
                    teile.append(f"*[{teil['type']}]*")
        return "\n\n".join(teile)

    @staticmethod
    def alsMarkdown(chat, projektName):
        """Rendert einen kompletten Chat als Markdown-Transkript.

        Parameter:
            chat: Chat-Dict der API inkl. "chat_messages".
            projektName: Name des zugehörigen Projekts (für die Kopfzeile).
        Rückgabe: Markdown-Text.
        """
        zeilen = [f"# {chat.get('name') or 'Unbenannter Chat'}", ""]
        zeilen.append(f"- Projekt: {projektName}")
        for feld, titel in (("created_at", "Erstellt"), ("updated_at", "Zuletzt aktiv")):
            if chat.get(feld):
                zeilen.append(f"- {titel}: {chat[feld]}")
        zeilen.append("")
        for nachricht in chat.get("chat_messages") or []:
            wer = "🧑 Mensch" if nachricht.get("sender") == "human" else "🤖 Claude"
            stempel = nachricht.get("created_at", "")
            zeilen.append(f"## {wer} {f'({stempel})' if stempel else ''}".rstrip())
            zeilen.append("")
            zeilen.append(ChatFormatierer.nachrichtText(nachricht) or "*[leer]*")
            zeilen.append("")
            for anhang in nachricht.get("attachments") or []:
                zeilen.append(f"> 📎 Anhang: {anhang.get('file_name', 'Anhang')}")
                if anhang.get("extracted_content"):
                    zeilen.extend(["", "```", anhang["extracted_content"], "```"])
                zeilen.append("")
            for datei in nachricht.get("files") or []:
                name = datei.get("file_name") or datei.get("file_uuid", "Datei")
                zeilen.append(f"> 📎 Datei (nicht exportierbar): {name}")
                zeilen.append("")
        return "\n".join(zeilen)


class ExportOrdner:
    """Zugriff auf die Ordnerstruktur eines Exports auf der Platte.

    Struktur: <pfad>/<Projektname>/{projekt.json, ANWEISUNGEN.md, Wissen/, Chats/}
    """

    def __init__(self, pfad):
        """Parameter: pfad – Wurzelordner des Exports."""
        self.pfad = os.path.abspath(pfad)

    def projektOrdner(self):
        """Listet alle Projektordner (erkennbar an projekt.json), sortiert.

        Rückgabe: Liste absoluter Ordnerpfade.
        """
        if not os.path.isdir(self.pfad):
            fehlerBeenden(f"Exportordner nicht gefunden: {self.pfad}")
        ordnerListe = []
        for eintrag in sorted(os.listdir(self.pfad)):
            kandidat = os.path.join(self.pfad, eintrag)
            if os.path.isdir(kandidat) and os.path.isfile(
                os.path.join(kandidat, "projekt.json")
            ):
                ordnerListe.append(kandidat)
        return ordnerListe

    def projektDatenLaden(self, projektOrdner):
        """Lädt alle exportierten Daten eines Projektordners.

        Parameter: projektOrdner – absoluter Pfad eines Projektordners.
        Rückgabe: Tupel (projektDict, anweisungenText,
                  wissen als Liste (dateiName, inhalt),
                  uebergaben als Liste (dateiName, inhalt)).
        """
        with open(os.path.join(projektOrdner, "projekt.json"), encoding="utf-8") as f:
            projekt = json.load(f)

        wissen = []
        wissenOrdner = os.path.join(projektOrdner, "Wissen")
        if os.path.isdir(wissenOrdner):
            for datei in sorted(os.listdir(wissenOrdner)):
                dateiPfad = os.path.join(wissenOrdner, datei)
                if os.path.isfile(dateiPfad):
                    with open(dateiPfad, encoding="utf-8", errors="replace") as f:
                        wissen.append((datei, f.read()))

        uebergaben = []
        chatsOrdner = os.path.join(projektOrdner, "Chats")
        if os.path.isdir(chatsOrdner):
            for datei in sorted(os.listdir(chatsOrdner)):
                if datei.endswith(UEBERGABE_SUFFIX):
                    with open(os.path.join(chatsOrdner, datei), encoding="utf-8") as f:
                        chatName = datei[: -len(UEBERGABE_SUFFIX)]
                        uebergaben.append((f"Übergabe – {chatName}.md", f.read()))

        anweisungen = ""
        anweisungenPfad = os.path.join(projektOrdner, "ANWEISUNGEN.md")
        if os.path.isfile(anweisungenPfad):
            with open(anweisungenPfad, encoding="utf-8") as f:
                anweisungen = f.read()
        return projekt, anweisungen, wissen, uebergaben

    def chatDateien(self, projektOrdner):
        """Listet die Chat-Transkripte (.md, ohne Übergaben) eines Projekts."""
        chatsOrdner = os.path.join(projektOrdner, "Chats")
        if not os.path.isdir(chatsOrdner):
            return []
        return [
            os.path.join(chatsOrdner, datei)
            for datei in sorted(os.listdir(chatsOrdner))
            if datei.endswith(".md") and not datei.endswith(UEBERGABE_SUFFIX)
        ]


class KontoZugang:
    """Beschafft Session-Key und Organisation für einen Login."""

    @staticmethod
    def sessionKeyHolen(umgebungsVariable, beschreibung):
        """Liest den Session-Key aus der Umgebung oder fragt verdeckt nach.

        Parameter:
            umgebungsVariable: Name der Variable (z. B. CLAUDE_SESSION_ALT).
            beschreibung: Anzeigename des Logins für die Rückfrage.
        Rückgabe: Validierter Session-Key (beginnt mit sk-ant).
        """
        sessionKey = os.environ.get(umgebungsVariable, "").strip()
        if not sessionKey:
            print(f"Session-Key für den {beschreibung} benötigt.")
            print(
                "(Cookie 'sessionKey' auf https://claude.ai – DevTools → "
                "Application/Storage → Cookies. Alternativ vorab als "
                f"Umgebungsvariable {umgebungsVariable} setzen.)"
            )
            sessionKey = getpass.getpass(f"sessionKey ({beschreibung}): ").strip()
        if not sessionKey.startswith("sk-ant"):
            fehlerBeenden("Der Session-Key muss mit 'sk-ant' beginnen.")
        if urllib.parse.unquote(sessionKey) != sessionKey:
            fehlerBeenden(
                "Der Session-Key ist URL-kodiert (enthält %-Zeichen). "
                "Bitte den unkodierten Wert kopieren."
            )
        return sessionKey

    @staticmethod
    def orgWaehlen(client, beschreibung):
        """Wählt die Organisation des Logins (bei mehreren per Rückfrage).

        Rückgabe: Organisations-Dict mit uuid, name, roh.
        Wirft: ApiFehler, wenn keine Organisation gefunden wird.
        """
        organisationen = client.organisationen()
        if not organisationen:
            raise ApiFehler(
                "Keine Organisation mit Chat-Zugriff gefunden – "
                "ist der Session-Key gültig?"
            )
        if len(organisationen) == 1:
            info(f"Organisation ({beschreibung}): {organisationen[0]['name']}")
            return organisationen[0]
        print(f"Mehrere Organisationen im {beschreibung} gefunden:")
        for nummer, org in enumerate(organisationen, 1):
            print(f"  {nummer}) {org['name']}")
        while True:
            wahl = input(f"Nummer wählen [1-{len(organisationen)}]: ").strip()
            if wahl.isdigit() and 1 <= int(wahl) <= len(organisationen):
                return organisationen[int(wahl) - 1]


# ------------------------------------------------------------------- Exporteur ---

class Exporteur:
    """Exportiert alle Projekte eines Logins in einen Ordner auf der Platte."""

    def __init__(self, client, org, zielPfad):
        """Parameter:
            client: ClaudeAiClient des alten Logins.
            org: Organisations-Dict (aus KontoZugang.orgWaehlen).
            zielPfad: Zielordner des Exports.
        """
        self.client = client
        self.org = org
        self.ziel = os.path.abspath(zielPfad)

    def ausfuehren(self, mitArchivierten=False):
        """Führt den kompletten Export aus (nur lesende API-Zugriffe).

        Parameter: mitArchivierten – auch archivierte Projekte exportieren.
        """
        os.makedirs(self.ziel, exist_ok=True)
        print(f"Exportiere nach: {self.ziel}")

        projekte = self.client.projekte(self.org["uuid"])
        alleChats = self.client.chatUebersicht(self.org["uuid"])
        DateiHelfer.jsonSchreiben(
            os.path.join(self.ziel, "export.json"),
            {
                "erstellt": datetime.now().astimezone().isoformat(),
                "organisation": self.org["roh"],
                "projekte": projekte,
                "chatsUebersicht": alleChats,
            },
        )

        aktive = [p for p in projekte if mitArchivierten or not p.get("archived_at")]
        uebersprungen = len(projekte) - len(aktive)
        print(
            f"{len(aktive)} Projekt(e) gefunden"
            + (
                f" ({uebersprungen} archivierte übersprungen, "
                "--mit-archivierten nimmt sie mit)"
                if uebersprungen
                else ""
            )
            + "."
        )
        for projekt in aktive:
            self._projektExportieren(projekt, alleChats)

        print(f"\nFertig. Export liegt in: {self.ziel}")
        print(
            "Nächste Schritte: 'uebergaben' für die Chat-Übergabedateien, "
            "dann 'import' in den neuen Login."
        )

    def _projektExportieren(self, projekt, alleChats):
        """Exportiert ein einzelnes Projekt (Anweisungen, Wissen, Chats)."""
        name = projekt.get("name") or "Unbenanntes Projekt"
        print(f"\nProjekt: {name}")
        ordner = DateiHelfer.eindeutigerPfad(
            self.ziel, DateiHelfer.dateinameSaeubern(name)
        )
        os.makedirs(ordner, exist_ok=True)
        DateiHelfer.jsonSchreiben(os.path.join(ordner, "projekt.json"), projekt)

        anweisungen = projekt.get("prompt_template") or ""
        if anweisungen:
            DateiHelfer.schreiben(os.path.join(ordner, "ANWEISUNGEN.md"), anweisungen)
            info("Anweisungen gesichert.")

        self._wissenExportieren(projekt, ordner)
        self._chatsExportieren(projekt, ordner, name, alleChats)

    def _wissenExportieren(self, projekt, ordner):
        """Sichert die Projektwissen-Textdokumente; listet Binärdateien auf."""
        dokumente = self.client.wissensDokumente(self.org["uuid"], projekt["uuid"])
        manuell = []
        for dokument in dokumente:
            dokumentName = DateiHelfer.dateinameSaeubern(
                dokument.get("file_name"), "Dokument"
            )
            if dokument.get("content"):
                pfad = DateiHelfer.eindeutigerPfad(
                    os.path.join(ordner, "Wissen"), dokumentName
                )
                DateiHelfer.schreiben(pfad, dokument["content"])
            else:
                manuell.append(dokument.get("file_name") or "?")
        info(f"Projektwissen: {len(dokumente) - len(manuell)} Textdokument(e).")
        if manuell:
            DateiHelfer.schreiben(
                os.path.join(ordner, "MANUELL-NACHLADEN.md"),
                "# Manuell in den neuen Account hochladen\n\n"
                "Diese Wissensdateien sind keine Textdokumente und können "
                "nicht automatisch übertragen werden:\n\n"
                + "".join(f"- {name}\n" for name in manuell),
            )
            info(
                f"ACHTUNG: {len(manuell)} Datei(en) müssen manuell nachgeladen "
                "werden (siehe MANUELL-NACHLADEN.md)."
            )

    def _chatsExportieren(self, projekt, ordner, projektName, alleChats):
        """Sichert alle Chats eines Projekts als Markdown und Roh-JSON."""
        projektChats = [
            chat
            for chat in alleChats
            if (chat.get("project_uuid") or (chat.get("project") or {}).get("uuid"))
            == projekt["uuid"]
        ]
        for chatKurz in projektChats:
            try:
                chatVoll = self.client.chatLaden(self.org["uuid"], chatKurz["uuid"])
                chatVoll = chatVoll or chatKurz
            except ApiFehler as apiFehler:
                logger.error("Chat '%s' nicht ladbar: %s", chatKurz.get("name"), apiFehler)
                info(f"WARNUNG: Chat '{chatKurz.get('name')}' nicht ladbar: {apiFehler}")
                continue
            chatName = DateiHelfer.dateinameSaeubern(
                chatVoll.get("name") or chatKurz.get("name"), "Unbenannter Chat"
            )
            markdownPfad = DateiHelfer.eindeutigerPfad(
                os.path.join(ordner, "Chats"), chatName, ".md"
            )
            DateiHelfer.schreiben(
                markdownPfad, ChatFormatierer.alsMarkdown(chatVoll, projektName)
            )
            DateiHelfer.jsonSchreiben(markdownPfad[:-3] + ".json", chatVoll)
        info(f"Chats: {len(projektChats)} gesichert.")


# ---------------------------------------------------------- UebergabenErsteller ---

class UebergabenErsteller:
    """Erzeugt pro Chat-Transkript eine Übergabedatei über 'claude -p'.

    Bereits vorhandene Übergabedateien werden übersprungen, sodass der Lauf
    jederzeit abgebrochen und wieder aufgenommen werden kann.
    """

    def __init__(self, exportOrdner):
        """Parameter: exportOrdner – ExportOrdner-Instanz des Exports."""
        self.exportOrdner = exportOrdner

    def ausfuehren(self):
        """Erzeugt fehlende Übergabedateien und meldet eine Bilanz."""
        ordnerListe = self.exportOrdner.projektOrdner()
        if not ordnerListe:
            fehlerBeenden(
                f"Keine Projektordner in {self.exportOrdner.pfad} gefunden "
                "(zuerst 'export' ausführen)."
            )
        erledigt = uebersprungen = fehlgeschlagen = 0
        for projektOrdner in ordnerListe:
            projektName = os.path.basename(projektOrdner)
            for transkriptPfad in self.exportOrdner.chatDateien(projektOrdner):
                chatName = os.path.basename(transkriptPfad)[:-3]
                zielPfad = os.path.join(
                    os.path.dirname(transkriptPfad), chatName + UEBERGABE_SUFFIX
                )
                if os.path.exists(zielPfad) and os.path.getsize(zielPfad) > 0:
                    uebersprungen += 1
                    continue
                if self._uebergabeErzeugen(projektName, chatName, transkriptPfad, zielPfad):
                    erledigt += 1
                else:
                    fehlgeschlagen += 1

        print(
            f"\nFertig: {erledigt} Übergabedatei(en) erstellt, "
            f"{uebersprungen} schon vorhanden, {fehlgeschlagen} fehlgeschlagen."
        )
        if fehlgeschlagen:
            print("Einfach erneut ausführen – vorhandene Übergaben werden übersprungen.")

    def _uebergabeErzeugen(self, projektName, chatName, transkriptPfad, zielPfad):
        """Erzeugt eine einzelne Übergabedatei.

        Rückgabe: True bei Erfolg, False bei Fehlschlag (wird geloggt).
        """
        print(f"Übergabe: {projektName} / {chatName} …")
        with open(transkriptPfad, encoding="utf-8") as datei:
            transkript = datei.read()
        prompt = UEBERGABE_PROMPT.format(projekt=projektName, chat=chatName)
        try:
            ergebnis = subprocess.run(
                ["claude", "-p", prompt],
                input=transkript,
                capture_output=True,
                text=True,
                timeout=600,
            )
        except FileNotFoundError:
            fehlerBeenden(
                "Der Befehl 'claude' wurde nicht gefunden – bitte Claude Code "
                "installieren bzw. in den PATH aufnehmen."
            )
        except subprocess.TimeoutExpired:
            logger.error("Zeitüberschreitung bei Chat '%s'", chatName)
            info("WARNUNG: Zeitüberschreitung – Chat wird übersprungen.")
            return False
        if ergebnis.returncode != 0 or not ergebnis.stdout.strip():
            logger.error("claude -p fehlgeschlagen: %s", ergebnis.stderr.strip()[:300])
            info(f"WARNUNG: fehlgeschlagen: {ergebnis.stderr.strip()[:200]}")
            return False
        DateiHelfer.schreiben(zielPfad, ergebnis.stdout.strip() + "\n")
        return True


# -------------------------------------------------------------------- Importeur ---

class Importeur:
    """Spielt einen Export in den neuen Login ein (idempotent).

    Vorhandene Projekte gleichen Namens werden übersprungen; mit force=True
    werden stattdessen nur fehlende Dokumente ergänzt (keine Duplikate).
    """

    def __init__(self, client, org, exportOrdner, ohneUebergaben=False, force=False):
        """Parameter:
            client: ClaudeAiClient des neuen Logins.
            org: Ziel-Organisation (aus KontoZugang.orgWaehlen).
            exportOrdner: ExportOrdner-Instanz des Exports.
            ohneUebergaben: Übergabedateien nicht ins Projektwissen laden.
            force: Bei vorhandenen Projekten fehlende Inhalte ergänzen.
        """
        self.client = client
        self.org = org
        self.exportOrdner = exportOrdner
        self.ohneUebergaben = ohneUebergaben
        self.force = force

    def planErstellen(self, nurFilter=None):
        """Stellt zusammen, was importiert würde (ohne API-Zugriff).

        Parameter: nurFilter – Teilstring, auf den Projektordner gefiltert werden.
        Rückgabe: Liste von Tupeln (ordner, projekt, anweisungen, wissen, uebergaben).
        """
        ordnerListe = self.exportOrdner.projektOrdner()
        if nurFilter:
            ordnerListe = [
                ordner
                for ordner in ordnerListe
                if nurFilter.lower() in os.path.basename(ordner).lower()
            ]
            if not ordnerListe:
                fehlerBeenden(f"Kein Projektordner passt auf '--nur {nurFilter}'.")
        plan = []
        for ordner in ordnerListe:
            projekt, anweisungen, wissen, uebergaben = (
                self.exportOrdner.projektDatenLaden(ordner)
            )
            if self.ohneUebergaben:
                uebergaben = []
            plan.append((ordner, projekt, anweisungen, wissen, uebergaben))
        return plan

    def ausfuehren(self, plan):
        """Importiert alle Projekte des Plans und schreibt BERICHT.md.

        Parameter: plan – Rückgabe von planErstellen().
        """
        vorhandene = {
            projekt.get("name"): projekt
            for projekt in self.client.projekte(self.org["uuid"])
            if not projekt.get("archived_at")
        }
        bericht = [
            f"# Umzugsbericht {datetime.now().strftime('%d.%m.%Y %H:%M')}",
            f"\nZiel-Organisation: {self.org['name']}\n",
        ]
        for ordner, projekt, anweisungen, wissen, uebergaben in plan:
            bericht.append(
                self._projektImportieren(
                    ordner, projekt, anweisungen, wissen, uebergaben, vorhandene
                )
            )
        bericht.append(
            "\n*Chat-Verläufe können technisch nicht übertragen werden – sie "
            "liegen als Markdown-Archiv im Exportordner, die Übergabedateien "
            "wurden (sofern nicht abgewählt) ins Projektwissen hochgeladen.*\n"
        )
        berichtPfad = os.path.join(self.exportOrdner.pfad, "BERICHT.md")
        with open(berichtPfad, "a", encoding="utf-8") as datei:
            datei.write("\n".join(bericht) + "\n")
        print(f"\nFertig. Bericht: {berichtPfad}")

    def _projektImportieren(
        self, ordner, projekt, anweisungen, wissen, uebergaben, vorhandene
    ):
        """Importiert ein Projekt und liefert den Berichtsabschnitt als Text."""
        name = projekt.get("name") or os.path.basename(ordner)
        print(f"\nProjekt: {name}")
        vorhanden = vorhandene.get(name)
        if vorhanden and not self.force:
            info(
                "Existiert bereits im Ziel-Account – übersprungen "
                "(--force ergänzt fehlende Dateien)."
            )
            return f"## {name}\n- ÜBERSPRUNGEN (existiert bereits)\n"

        try:
            if vorhanden:
                neuesProjekt = vorhanden
                info("Existiert bereits – fehlende Inhalte werden ergänzt (--force).")
            else:
                neuesProjekt = self.client.projektAnlegen(
                    self.org["uuid"], name, projekt.get("description") or ""
                )
                info("Projekt angelegt.")

            if anweisungen:
                self._anweisungenSetzen(neuesProjekt, name, projekt, anweisungen)

            hochgeladen = self._dokumenteHochladen(
                neuesProjekt, wissen + uebergaben, bool(vorhanden)
            )
            info(
                f"{hochgeladen} Dokument(e) hochgeladen "
                f"({len(wissen)} Wissen, {len(uebergaben)} Übergaben)."
            )

            manuellHinweis = os.path.isfile(os.path.join(ordner, "MANUELL-NACHLADEN.md"))
            if manuellHinweis:
                info("ACHTUNG: MANUELL-NACHLADEN.md beachten (Binärdateien).")
            return (
                f"## {name}\n"
                f"- Projekt {'ergänzt' if vorhanden else 'neu angelegt'}\n"
                f"- Anweisungen: {'übertragen' if anweisungen else 'keine'}\n"
                f"- Dokumente hochgeladen: {hochgeladen}\n"
                + (
                    "- OFFEN: Dateien aus MANUELL-NACHLADEN.md von Hand hochladen\n"
                    if manuellHinweis
                    else ""
                )
            )
        except ApiFehler as apiFehler:
            logger.error("Import von '%s' fehlgeschlagen: %s", name, apiFehler)
            info(f"FEHLER bei diesem Projekt: {apiFehler}")
            return f"## {name}\n- FEHLGESCHLAGEN: {apiFehler}\n"

    def _anweisungenSetzen(self, neuesProjekt, name, projekt, anweisungen):
        """Setzt die Projekt-Anweisungen (mit Fallback auf das volle Objekt)."""
        try:
            self.client.projektAktualisieren(
                self.org["uuid"], neuesProjekt["uuid"], {"prompt_template": anweisungen}
            )
        except ApiFehler as apiFehler:
            # Manche API-Stände verlangen beim PUT das komplette Objekt
            logger.error("PUT prompt_template fehlgeschlagen, Fallback: %s", apiFehler)
            self.client.projektAktualisieren(
                self.org["uuid"],
                neuesProjekt["uuid"],
                {
                    "name": name,
                    "description": projekt.get("description") or "",
                    "prompt_template": anweisungen,
                },
            )
        info("Anweisungen gesetzt.")

    def _dokumenteHochladen(self, neuesProjekt, dokumente, projektExistierte):
        """Lädt Dokumente hoch, überspringt bereits vorhandene Dateinamen.

        Rückgabe: Anzahl tatsächlich hochgeladener Dokumente.
        """
        bereitsVorhanden = set()
        if projektExistierte:
            bereitsVorhanden = {
                dokument.get("file_name")
                for dokument in self.client.wissensDokumente(
                    self.org["uuid"], neuesProjekt["uuid"]
                )
            }
        hochgeladen = 0
        for dateiName, inhalt in dokumente:
            if dateiName in bereitsVorhanden:
                continue
            self.client.wissensDokumentAnlegen(
                self.org["uuid"], neuesProjekt["uuid"], dateiName, inhalt
            )
            hochgeladen += 1
        return hochgeladen


# ------------------------------------------------------------------------ CLI ---

def jaNeinFrage(frage):
    """Stellt eine Ja/Nein-Frage auf der Konsole. Rückgabe: True bei Ja."""
    return input(f"{frage} [j/N] ").strip().lower() in ("j", "ja", "y", "yes")


def kommandoExport(argumente):
    """CLI-Befehl 'export': Projekte des alten Logins auf die Platte sichern."""
    sessionKey = KontoZugang.sessionKeyHolen("CLAUDE_SESSION_ALT", "ALTEN Login (Quelle)")
    client = ClaudeAiClient(sessionKey)
    org = KontoZugang.orgWaehlen(client, "alten Login")
    ziel = argumente.ordner or (
        f"ClaudeAIExport-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    )
    Exporteur(client, org, ziel).ausfuehren(argumente.mit_archivierten)


def kommandoUebergaben(argumente):
    """CLI-Befehl 'uebergaben': Übergabedateien für alle Chats erzeugen."""
    exportOrdner = ExportOrdner(argumente.exportordner or ".")
    UebergabenErsteller(exportOrdner).ausfuehren()


def kommandoImport(argumente):
    """CLI-Befehl 'import': Export in den neuen Login einspielen."""
    exportOrdner = ExportOrdner(argumente.exportordner)
    importeur = Importeur(
        client=None,  # Client erst nach der Bestätigung anlegen
        org=None,
        exportOrdner=exportOrdner,
        ohneUebergaben=argumente.ohne_uebergaben,
        force=argumente.force,
    )
    plan = importeur.planErstellen(argumente.nur)
    print(f"Zu importieren in den NEUEN Login: {len(plan)} Projekt(e)")
    for _, projekt, anweisungen, wissen, uebergaben in plan:
        info(
            f"{projekt.get('name')}: "
            f"{'Anweisungen, ' if anweisungen else ''}"
            f"{len(wissen)} Wissensdatei(en), {len(uebergaben)} Übergabe(n)"
        )
    if not argumente.ja and not jaNeinFrage("Fortfahren?"):
        print("Abgebrochen – es wurde nichts geändert.")
        return
    sessionKey = KontoZugang.sessionKeyHolen("CLAUDE_SESSION_NEU", "NEUEN Login (Ziel)")
    importeur.client = ClaudeAiClient(sessionKey)
    importeur.org = KontoZugang.orgWaehlen(importeur.client, "neuen Login")
    importeur.ausfuehren(plan)


def kommandoListe(argumente):
    """CLI-Befehl 'liste': Inhalt eines Exportordners anzeigen."""
    exportOrdner = ExportOrdner(argumente.exportordner or ".")
    ordnerListe = exportOrdner.projektOrdner()
    if not ordnerListe:
        print(f"Keine Projekte in {exportOrdner.pfad} gefunden.")
        return
    print(f"Export in {exportOrdner.pfad}:")
    for ordner in ordnerListe:
        projekt, anweisungen, wissen, uebergaben = exportOrdner.projektDatenLaden(ordner)
        chats = len(exportOrdner.chatDateien(ordner))
        print(
            f"  {projekt.get('name')}: "
            f"{'Anweisungen ✓' if anweisungen else 'keine Anweisungen'}, "
            f"{len(wissen)} Wissensdatei(en), {chats} Chat(s), "
            f"{len(uebergaben)} Übergabe(n)"
        )


def argumenteParsen(argv=None):
    """Baut den Argument-Parser auf und parst die Kommandozeile.

    Parameter: argv – Argumentliste (Standard: sys.argv[1:]).
    Rückgabe: Namespace mit befehl und befehlsspezifischen Optionen.
    """
    parser = argparse.ArgumentParser(
        description="Umzug von claude.ai-Projekten zwischen zwei Logins.",
        epilog="Details: Kopf dieser Datei bzw. README.md.",
    )
    unterParser = parser.add_subparsers(dest="befehl")

    p = unterParser.add_parser("export", help="Projekte aus dem ALTEN Login sichern")
    p.add_argument("-o", "--ordner", help="Zielordner (Standard: ./ClaudeAIExport-<Zeit>)")
    p.add_argument(
        "--mit-archivierten", action="store_true",
        help="auch archivierte Projekte exportieren",
    )

    p = unterParser.add_parser(
        "uebergaben",
        help="Übergabedateien für alle Chats erzeugen (nutzt 'claude -p')",
    )
    p.add_argument("exportordner", nargs="?", help="Exportordner (Standard: .)")

    p = unterParser.add_parser("import", help="Export in den NEUEN Login einspielen")
    p.add_argument("exportordner")
    p.add_argument(
        "--ohne-uebergaben", action="store_true",
        help="Übergabedateien nicht ins Projektwissen hochladen",
    )
    p.add_argument("--nur", metavar="NAME", help="nur Projekte, deren Name NAME enthält")
    p.add_argument(
        "--force", action="store_true",
        help="bei vorhandenen Projekten fehlende Inhalte ergänzen",
    )
    p.add_argument("--ja", action="store_true", help="Rückfrage überspringen")

    p = unterParser.add_parser("liste", help="Inhalt eines Exportordners anzeigen")
    p.add_argument("exportordner", nargs="?", help="Exportordner (Standard: .)")

    return parser, parser.parse_args(argv)


def main(argv=None):
    """Einstiegspunkt: parst Argumente und führt den gewählten Befehl aus."""
    parser, argumente = argumenteParsen(argv)
    befehle = {
        "export": kommandoExport,
        "uebergaben": kommandoUebergaben,
        "import": kommandoImport,
        "liste": kommandoListe,
    }
    if not argumente.befehl:
        parser.print_help()
        sys.exit(0)
    try:
        befehle[argumente.befehl](argumente)
    except ApiFehler as apiFehler:
        fehlerBeenden(str(apiFehler))
    except KeyboardInterrupt:
        print("\nAbgebrochen.")
        sys.exit(130)


if __name__ == "__main__":
    main()
