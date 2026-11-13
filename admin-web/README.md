# admin-web/ — the STrading admin web (P10)

The separate, protected Super Admin panel (D-013, D-087). It talks only to `admin-api` and is
served by admin-api from the same origin, so the HttpOnly session cookie never crosses origins.
It is never part of the consumer Android app.

* React + TypeScript (strict) + Vite + React Router; Firebase JS SDK for the phone OTP and
  Google sign-in steps (D-082). The server decides everything; the panel only shows and asks.
* Security: strict CSP (no inline code or styles, no `eval`), CSRF token on every write,
  `Idempotency-Key` on money actions, step-up dialog with a single retry, user content always
  rendered as text, no token in browser storage (lint rules and tests enforce these).

Local development (with `docker compose up --build -d`, which starts `admin-api` on port 8001):

    npm ci
    npm run dev          # http://127.0.0.1:5173, /v1 proxied to admin-api
    npm run lint && npm run typecheck && npm test && npm run build

First Super Admin: `docker compose exec admin-api python -m strading.tools.admin_bootstrap_token`,
then open `/bootstrap`. To serve a build from admin-api, set `STRADING_ADMIN_WEB_DIST_DIR` to
`admin-web/dist`.
