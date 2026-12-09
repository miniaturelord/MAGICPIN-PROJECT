# Vera Merchant Assistant

A deterministic WhatsApp conversation engine for the magicpin AI Challenge. The replay studio at `/` lets you inspect the facts behind a draft, compare a context injection, and try a merchant reply. All conversations use the supplied synthetic data.

## Run and verify

Use Python 3.12 and run these commands from the project root.

```sh
python -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
python -m uvicorn server:api --host 0.0.0.0 --port 3000
```

Open `http://localhost:3000` to use the Replay Studio. With the server running, execute `python verify.py` from a second terminal with the same virtual environment activated. This clears the local instance’s judge state and checks all 100 triggers, the 30 canonical rows, the 255-context warmup, context updates, consent, session windows, opt-outs, and replay. Run `python run_judge.py` with `LLM_PROVIDER` and `LLM_API_KEY` to use the supplied LLM judge. The wrapper starts the simulated clock on 26 April 2026.

## Submission and hosting

- `bot.py` exports `compose(category, merchant, trigger, customer=None)` and returns the five challenge fields. `submission.jsonl` follows the supplied `test_pairs.json` order. `conversation_handlers.py` handles the optional replay interface.
- Reproduce the dataset with `python dataset/generate_dataset.py --seed-dir dataset --out dataset/expanded`. Regenerate the 30 rows with `python dataset_tools.py`.
- `server:api` exposes the five `/v1/*` judge endpoints plus `/v1/teardown`. `/docs` describes requests. Deploy the Dockerfile to a public HTTPS host, or import `render.yaml` into Render. Set `VERA_TEAM_NAME`, comma-separated `VERA_TEAM_MEMBERS`, `VERA_CONTACT_EMAIL` and `VERA_SUBMITTED_AT` for judge metadata. Run a single worker and instance throughout judging because state lives in memory.

## Approach and tradeoffs

Routes select a concrete fact for each trigger, then compose in the vertical’s voice. The scheduler checks event timing, recipient consent, deduplication, and the 24-hour window before sending. Missing appointment information, unrelated refill events, or missing consent produce held drafts for canonical coverage. A merchant’s commitment produces a draft or checklist immediately. Canned replies close the thread in one turn. Booking requests and approvals stay in the simulation.

The rules-based composer is fast, reproducible, and needs zero model calls. Open-ended follow-ups have less flexibility than a general-purpose model. Verified event sources, merchant-approved offer terms, booking inventory, and richer consent records would improve the most consequential decisions.
