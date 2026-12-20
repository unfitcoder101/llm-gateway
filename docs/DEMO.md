# Demo kit

Everything in the demo is **simulated**: mock providers (labelled `mock`), one local process, no network, no
Docker, no `.env`, no keys. Say so out loud and on screen.

## Run it
```bash
cd ~/dev/llm-gateway
scripts/demo.sh            # paced for recording: 3 s between acts (DEMO_PAUSE=5 for slower)
scripts/demo.sh --fast     # no pauses
```
It writes only into a temp directory that it deletes at the end (nothing is added to the repo). Shown paths use
`$WORK` instead of your real temp path.

## 90-second video script (about 150 spoken words, five acts)
Record the terminal only (font size large, window about 100 columns). Times are targets.

| Time | On screen | Say |
|---|---|---|
| 0:00-0:10 | Title banner: "SIMULATED DEMO: mock providers" | "This is a gateway that keeps LLM agents working when a provider fails. Everything you'll see is simulated: mock providers on my laptop, failures injected on purpose." |
| 0:10-0:25 | Act 1: `RESULT protections OFF: FAILED` | "First, with protections off. One provider, and I've made it fail. The agent gets HTTP 503 and gives up." |
| 0:25-0:40 | Act 2: `RESULT protections ON: PASSED` | "Same task, same fault, protections on. The gateway retries, fails over to the second mock, and the agent finishes." |
| 0:40-0:55 | Act 3: the two timelines | "Here's the trace. In the failed run every step is a 503. In the recovered run each step shows provider A failing, then provider B answering. That's the recovery, visible per request." |
| 0:55-1:15 | Act 4: `FIRST OBSERVED FAILURE` / `INFERRED` | "The diagnosis separates what we observed, step 1 returned 503, from what we infer. The cause is marked inferred, never confirmed, because the trace can't prove why." |
| 1:15-1:30 | Act 5: export, `needs_human_label` | "Finally the failure becomes a regression candidate. It has no expected answer yet: a human has to label it before it can become a test. Simulated results, local machine, mock providers." |

Do NOT claim: real provider uptime, latency, failover time, or cost. The demo prints none of those, on purpose.
The numbers you may quote are the ones in `docs/CLAIMS.md` with status RESULT (for example the bench table in the README,
"simulated, mock providers, local machine").

## Screenshot checklist
Take these (all safe: mock data only, no secrets exist in them):
- [ ] Act 1 and Act 2 results together (FAILED vs PASSED)
- [ ] Act 3 timelines (shows `mock-agent-a:server_error -> mock-agent-b:ok`)
- [ ] Act 4 diagnosis (observed vs inferred, `confidence=high`, "not confirmed")
- [ ] Act 5 candidate JSON (`status: needs_human_label`, `expected: null`)
- [ ] `docs/CLAIMS.md` table (shows the project marks UNVERIFIED items honestly)
- [ ] Local UI (`uvicorn` + `npm run dev`): the Platform tab and a demo run page. NOTE: I never viewed the UI in a browser
      (the browser tool timed out); check each screen yourself before publishing it.

**Never put on screen or in a screenshot:**
- [ ] your `.env`, `printenv`/`env` output, or an editor tab with `.env` open (it holds provider keys)
- [ ] any `Authorization` header, `GATEWAY_API_KEY`, `CHAOS_TOKEN`, `ADMIN_TOKEN`, `TENANT_KEYS`, `REDIS_URL` (Upstash `rediss://...` contains a password)
- [ ] the Render / Vercel / Upstash dashboards' environment-variable pages, or deploy logs
- [ ] `git remote -v` if a token is embedded, or your browser's saved-password/autofill popups
- [ ] your home path and email in the terminal prompt (use a clean prompt, `PS1='$ '`)
- [ ] the real-provider run output (`docs/results/real/`) unless you checked it has no keys and say "real providers" clearly
- [ ] the label-review tool showing items you did not write yourself

Before publishing, run `.venv/bin/python scripts/secret_scan.py` and look at the video once with sound off.
