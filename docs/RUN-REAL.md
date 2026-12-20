# Running against REAL providers (you run these; the assistant never did)

Real calls cost quota and need your keys. Put keys in `.env` (never commit it) or export them.
Nothing in this repo was run against a real provider; every saved result so far is
"simulated, mock providers, local machine".

## 1. Start a gateway with real providers enabled
```bash
export GROQ_API_KEY=...        # your key
export GEMINI_API_KEY=...      # your key
export GATEWAY_API_KEY=pick-a-long-random-string
export DEMO_USE_REAL_PROVIDERS=true
export RATE_LIMIT_PER_MIN=100000 DAILY_CAP=1000000 MAX_INPUT_CHARS=10000
.venv/bin/uvicorn main:create_app --factory --port 8000
```

## 2. Run the golden evals through it (small first!)
```bash
export GATEWAY_API_KEY=pick-a-long-random-string
.venv/bin/python -m evals.run --url http://localhost:8000 --api-key-env GATEWAY_API_KEY \
  --label "real providers, local machine" --concurrency 2 --max-rpm 20 --limit 20 \
  --out docs/results/real-first-20
```
Then drop `--limit` for the full 161 items.

## 3. Judge with a DIFFERENT provider
Start a second gateway on port 8001 whose `PROVIDER_ORDER` starts with a different provider
than the one under test, and pass it as the judge (see `docs/EVALS.md`).

## 4. Record a real cassette (so CI can replay it)
`--record` is not implemented; copy the replies from the saved JSON `results[].response`
into a cassette with `providers.replay.request_key(messages)` as the key. Review for sensitive text first.

## Before quoting any number
Check `label_status` (all drafts until you review them), confirm the date and git SHA in the report,
and verify prices in `core/cost.py` against the provider's pricing page.
