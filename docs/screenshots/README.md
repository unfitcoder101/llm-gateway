# Screenshots

Taken with headless Chromium (Playwright, installed outside this repo) against a local backend with MOCK providers only
(provider keys blanked, so none could load) and the Vite dev frontend. Every failure shown is simulated chaos.
`desktop-*` are 1440x900, `mobile-*` are 390x844 at 2x. `*-console-log.json` holds the browser console, uncaught page errors
and failed requests of that run: the only console entries are the browser logging the deliberate 413, 429 and
connection-refused (gateway down) responses; there were 0 uncaught page errors and no horizontal overflow at either width.
Numbers on the Platform screens come from `docs/results/` (see `docs/CLAIMS.md`).
