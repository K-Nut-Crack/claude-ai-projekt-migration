# 001 – Interne claude.ai-API statt offizieller Schnittstellen

Datum: 13.07.2026 · Status: akzeptiert

## Kontext

claude.ai-Projekte sollen von einem Login auf einen anderen umziehen. Anthropic bietet dafür
nichts an: Der offizielle Datenexport (Settings → Privacy) lässt sich nicht importieren, die
offizielle Anthropic-API kennt keine claude.ai-Projekte, und die Compliance-API steht nur
Enterprise-Organisationen offen.

## Entscheidung

Wir nutzen die **interne claude.ai-API** mit Cookie-Authentifizierung (`sessionKey`), denselben
Weg wie das etablierte Open-Source-Werkzeug ClaudeSync/ctxsync (`jahwag/ctxsync`), an dessen
Quellcode die Endpunkte verifiziert wurden:

- `GET  /api/organizations` – Organisationen (Filter auf capability `chat`)
- `GET/POST /api/organizations/{org}/projects` – Projekte lesen/anlegen
- `PUT  /api/organizations/{org}/projects/{id}` – Anweisungen (`prompt_template`) setzen
- `GET/POST /api/organizations/{org}/projects/{id}/docs` – Projektwissen (Textdokumente)
- `GET  /api/organizations/{org}/chat_conversations[/{id}?rendering_mode=raw]` – Chats

Header: Browser-User-Agent, `Accept-Encoding: gzip`, Cookie `sessionKey=sk-ant-…`.

## Alternativen

- **Browser-Automation:** robuster gegen API-Sperren, aber langsam und fragil (UI-Änderungen);
  bleibt als dokumentierter Fallback, falls Cloudflare den API-Weg blockiert.
- **Nur Export + Handarbeit:** kein Grauzonen-Schreibzugriff, aber bei 6–20 Projekten
  unverhältnismäßig viel Copy-Paste.

## Konsequenzen

- ToS-Grauzone: inoffizielle API, kann jederzeit brechen. Gegenmaßnahmen: Pausen zwischen
  Anfragen, Roh-JSON-Sicherung beim Export, verständliche 403/429-Fehlermeldungen.
- Session-Keys beschafft der Nutzer selbst aus dem Browser; sie werden nie gespeichert und
  sollen nach dem Umzug per Logout invalidiert werden.
- Die API-Basis ist per `CLAUDE_API_BASIS` umlenkbar, damit Tests gegen einen lokalen Mock
  laufen können statt gegen echte Accounts.
