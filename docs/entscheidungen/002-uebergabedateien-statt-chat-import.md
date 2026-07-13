# 002 – Übergabedateien statt Chat-Import

Datum: 13.07.2026 · Status: akzeptiert

## Kontext

Chat-Verläufe lassen sich in keinen anderen claude.ai-Account übertragen – es gibt keinen
Endpunkt, der bestehende Konversationen samt Verlauf anlegt. Der Kontext aus den Projekt-Chats
soll aber im neuen Login nicht verloren gehen.

## Entscheidung

1. Jeder Chat wird beim Export vollständig als **Markdown-Transkript + Roh-JSON** archiviert.
2. Der Befehl `uebergaben` erzeugt pro Chat eine **Übergabedatei** (`<Chatname>.ÜBERGABE.md`)
   mit festem Aufbau: Zweck, Entscheidungen & Ergebnisse, offener Stand & nächste Schritte,
   wichtige Fakten, Einstiegs-Prompt.
3. Die Zusammenfassung erstellt **`claude -p`** (Claude Code im Headless-Modus) lokal – das
   nutzt das bestehende Claude-Code-Login des Nutzers, es braucht keinen API-Key und keine
   weiteren Abhängigkeiten.
4. Beim Import werden die Übergabedateien standardmäßig als Wissensdokumente
   („Übergabe – <Chatname>.md") ins jeweilige Projekt hochgeladen, damit jeder neue Chat den
   Kontext sofort hat (abwählbar mit `--ohne-uebergaben`).

Einsatz von KI ist hier gerechtfertigt (vgl. Konventionen): Die Aufgabe – lange, unstrukturierte
Gesprächsverläufe sinnvoll verdichten – ist klassisch nicht lösbar.

## Konsequenzen

- Übergabe-Erzeugung ist wiederaufnahmefähig (vorhandene Dateien werden übersprungen) und
  tokenintensiv – sie läuft deshalb als eigener, optionaler Schritt zwischen Export und Import.
- Die Qualität der Übergaben hängt vom Modell ab; das Original-Transkript bleibt als Referenz
  immer im Exportordner erhalten.
