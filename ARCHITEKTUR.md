# Architektur

Ein einzelnes Python-Skript ([src/claudeAiUmzug.py](src/claudeAiUmzug.py)) ohne externe
Abhängigkeiten (nur Standardbibliothek), aufgeteilt in klar getrennte Klassen.

## Bausteine

| Klasse                | Verantwortung                                                        |
|-----------------------|----------------------------------------------------------------------|
| `ClaudeAiClient`      | HTTP-Zugriff auf die interne claude.ai-API (Cookie-Auth, gzip, Fehlerübersetzung, Pause zwischen Anfragen) |
| `KontoZugang`         | Session-Key beschaffen/validieren, Organisation wählen               |
| `Exporteur`           | Alter Login → Platte: Projekte, Anweisungen, Wissen, Chats           |
| `UebergabenErsteller` | Chat-Transkripte → Übergabedateien via `claude -p` (lokal)           |
| `Importeur`           | Platte → neuer Login: Projekte anlegen, Anweisungen setzen, Dokumente hochladen; idempotent |
| `ExportOrdner`        | Lesender Zugriff auf die Export-Ordnerstruktur                       |
| `ChatFormatierer`     | Chat-Rohdaten → Markdown-Transkript                                  |
| `DateiHelfer`         | Dateinamen säubern, Kollisionen nummerieren, UTF-8-Schreibzugriffe   |

CLI-Einstieg: `main()` → `kommandoExport/…Uebergaben/…Import/…Liste` (dünne Funktionen, die die
Klassen verdrahten). Der Import legt den API-Client erst **nach** der Bestätigung des Nutzers an.

## Datenfluss

```
ALTER LOGIN                    PLATTE (Exportordner)                    NEUER LOGIN
claude.ai ──export──▶  <Projekt>/projekt.json                ──import──▶ Projekt anlegen
                       <Projekt>/ANWEISUNGEN.md              ──import──▶ prompt_template setzen
                       <Projekt>/Wissen/*                    ──import──▶ Wissensdokumente
                       <Projekt>/Chats/*.md + *.json   (Archiv, bleibt lokal)
                            │ uebergaben (claude -p)
                            ▼
                       <Projekt>/Chats/*.ÜBERGABE.md         ──import──▶ Wissensdokument
                                                                          "Übergabe – <Chat>.md"
```

Der Exportordner ist zugleich dauerhaftes Backup; `BERICHT.md` protokolliert jeden Importlauf.

## Zentrale Eigenschaften

- **Nur lesend bis zur Zustimmung:** `export` schreibt nichts in Accounts; `import` fragt vor dem
  ersten Schreibzugriff nach.
- **Idempotent/wiederaufnahmefähig:** Vorhandene Projekte werden übersprungen (`--force` ergänzt
  nur Fehlendes), vorhandene Übergabedateien werden nicht neu erzeugt.
- **Roh-JSON immer dabei:** `export.json`, `projekt.json` und `Chats/*.json` sichern die
  Original-Antworten – falls sich Feldnamen der API ändern, ist nichts verloren.
- **Session-Keys** existieren nur im Speicher bzw. in Umgebungsvariablen.

## Externe Schnittstellen

- Interne claude.ai-API (`https://claude.ai/api`, per `CLAUDE_API_BASIS` umlenkbar – so testen
  die Unit-Tests bzw. ein lokaler Mock-Server ohne echte Accounts). Endpunkte und Begründung:
  [docs/entscheidungen/001-interne-claude-ai-api.md](docs/entscheidungen/001-interne-claude-ai-api.md)
- `claude`-CLI (Claude Code) im Headless-Modus für die Übergabedateien:
  [docs/entscheidungen/002-uebergabedateien-statt-chat-import.md](docs/entscheidungen/002-uebergabedateien-statt-chat-import.md)
