# Claude AI Projekt Migration

Backlog: [KI-42](https://linear.app/ki-projects/issue/KI-42/umzugswerkzeug-fur-claudeai-projekte)

Zieht **claude.ai-Projekte** (Web-App: Projekte mit Anweisungen und Projektwissen) von einem
Login zu einem anderen um. Anthropic bietet dafür keinen Import an – dieses Werkzeug nutzt die
interne claude.ai-API (derselbe inoffizielle Weg wie z. B. ClaudeSync), ausschließlich mit den
eigenen Accounts und Daten (siehe [docs/entscheidungen/](docs/entscheidungen/)).

**Was umzieht:** Projektname, Beschreibung, Projekt-Anweisungen, Textdateien aus dem Projektwissen.
**Was nicht umzieht:** Chat-Verläufe (technisch unmöglich – sie werden aber als Markdown-Archiv
exportiert und pro Chat zu einer **Übergabedatei** zusammengefasst, mit der ein neuer Chat nahtlos
weitermachen kann) sowie PDFs/Bilder im Projektwissen (werden pro Projekt in
`MANUELL-NACHLADEN.md` aufgelistet).

## Ablauf in drei Schritten

```bash
# 1. Alles aus dem ALTEN Login auf die Platte exportieren (nur lesend)
./src/claudeAiUmzug.py export

# 2. Übergabedateien für alle Chats erzeugen (lokal, nutzt 'claude -p')
./src/claudeAiUmzug.py uebergaben ClaudeAIExport-<Zeitstempel>

# 3. In den NEUEN Login einspielen (fragt vor dem Schreiben einmal nach)
./src/claudeAiUmzug.py import ClaudeAIExport-<Zeitstempel>
```

Empfehlung: erst mit einem einzelnen Projekt testen (`import … --nur Projektname`), im Browser
prüfen, dann den Rest importieren.

## Session-Key besorgen

Das Skript fragt je Lauf verdeckt nach dem Session-Key (alternativ Umgebungsvariablen
`CLAUDE_SESSION_ALT` bzw. `CLAUDE_SESSION_NEU`):

1. Im Browser bei https://claude.ai mit dem jeweiligen Login anmelden.
2. Entwicklertools öffnen (Cmd+Option+I) → Tab „Application" (Chrome) bzw. „Storage"
   (Firefox/Safari).
3. Links **Cookies → https://claude.ai** aufklappen und den Wert des Cookies **`sessionKey`**
   kopieren (beginnt mit `sk-ant`, nicht URL-kodiert).

Die Keys werden **nie auf die Platte geschrieben**. Nach dem Umzug im alten Login einmal
**abmelden**, damit der kopierte Key ungültig wird.

## Weitere Optionen

```bash
./src/claudeAiUmzug.py liste EXPORTORDNER              # Zeigt, was im Export steckt
./src/claudeAiUmzug.py export --mit-archivierten       # auch archivierte Projekte
./src/claudeAiUmzug.py import ORDNER --nur NAME        # nur ein bestimmtes Projekt
./src/claudeAiUmzug.py import ORDNER --force           # Vorhandenes ergänzen (keine Duplikate)
./src/claudeAiUmzug.py import ORDNER --ohne-uebergaben # Übergaben nicht ins Projektwissen laden
./src/claudeAiUmzug.py import ORDNER --ja              # Rückfrage überspringen
```

`import` ist wiederaufnahmefähig: bereits vorhandene Projekte werden übersprungen, `uebergaben`
überspringt schon erzeugte Dateien. Am Ende jedes Imports entsteht `BERICHT.md` im Exportordner
mit allem, was übertragen wurde und was manuell zu tun bleibt.

## Projektstruktur

```
/
├── src/
│   └── claudeAiUmzug.py        ← das Umzugswerkzeug (Python 3, nur Standardbibliothek)
├── tests/
│   └── test_claudeAiUmzug.py   ← Unit-Tests (Netzwerk und 'claude'-CLI gemockt)
├── docs/
│   └── entscheidungen/         ← Architektur-Entscheidungen (ADRs)
├── ARCHITEKTUR.md              ← Aufbau und Datenfluss
└── README.md                   ← diese Datei
```

## Tests ausführen

```bash
python3 -m unittest discover -s tests
```

## Konfiguration (Umgebungsvariablen)

| Variable               | Bedeutung                                            | Standard              |
|------------------------|------------------------------------------------------|-----------------------|
| `CLAUDE_SESSION_ALT`   | Session-Key des alten Logins (für `export`)          | wird abgefragt        |
| `CLAUDE_SESSION_NEU`   | Session-Key des neuen Logins (für `import`)          | wird abgefragt        |
| `CLAUDE_API_BASIS`     | API-Basis-URL (für Tests/Mocks)                      | `https://claude.ai/api` |
| `CLAUDE_UMZUG_PAUSE`   | Pause zwischen API-Anfragen in Sekunden              | `0.4`                 |
| `CLAUDE_UMZUG_LOGLEVEL`| Log-Level (`DEBUG` … `CRITICAL`)                     | `WARNING`             |

## Hinweise & Grenzen

- **Inoffizielle API / ToS-Grauzone:** Es gibt keine offizielle Schnittstelle; Anthropic kann die
  Endpunkte jederzeit ändern. Das Skript arbeitet bewusst langsam (Pause zwischen Anfragen) und
  nur lesend, bis Du dem Import zustimmst.
- **403-Fehler:** Meist ist der Session-Key abgelaufen (frisch kopieren). Blockiert Cloudflare
  dauerhaft, bleibt als Fallback die Übertragung per Browser.
  **Praxiserfahrung (07/2026):** Cloudflare blockierte die direkte API trotz Browser-User-Agent
  (TLS-Fingerprint). Der Umzug lief erfolgreich über den Browser-Fallback: Claude Code liest und
  schreibt die API-Endpunkte per `fetch` aus einer eingeloggten claude.ai-Browsersitzung heraus;
  Export-Ordnerstruktur, `uebergaben` und `BERICHT.md` bleiben dabei identisch.
- **429-Fehler:** Zu viele Anfragen – das Skript zeigt an, ab wann es weitergeht; einfach später
  erneut starten.
