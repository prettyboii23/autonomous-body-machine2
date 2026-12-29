# Autonomous Body Machine (2026 Production Repo)

24/7 autonomous multi-agent system with a **Brain** (`google-genai>=3.12.0` on `v1beta` + SQLite + Hops & Learn), **Heart** (async 24/7 pacemaker + `ntfy.sh` iPhone 16 alerts), **Workers** (Playwright `1.66.1`, 3-Hop Navigator, API/Webhook, Memory Synthesizer), **Lil Bots** (self-optimizing skill patchers), and **Dual Bridge** (FastAPI REST + FastMCP `4.2.11` `/mcp`).

## Files Included
- `autonomous_body_machine.py` — Full Brain, Heart, Workers, Lil Bots & Dual Bridge server
- `requirements.txt` — Late-2026 verified Python 3.11+ dependencies
- `Dockerfile` — Slim Python 3.12 + `libatomic1` + Playwright Chromium 160 image
- `render.yaml` — One-tap Render Free (`plan: free`) Blueprint
- `.github/workflows/playwright_hops_cron.yml` — Free hourly GitHub Actions Playwright 3-Hop worker
- `cloudflare_keepalive_worker.js` — Free Cloudflare Worker cron pinging `/health` every 10 minutes
- `smoke_test.py` — Automated end-to-end verification suite
- `other_ai_dual_bridge_prompt.md` — Copy-paste handoff prompt for a Peer AI co-builder
- `.env.example` — Required environment variables

## Quick Start (iPhone 16 / $0 Free Tier)
1. Upload this repo to GitHub (Public repo = unlimited free GitHub Actions minutes).
2. Connect the repo as a **Render Blueprint** (`plan: free`) and add `GEMINI_API_KEY`, `DUAL_BRIDGE_API_KEY`, and `NTFY_TOPIC`.
3. Add GitHub Actions Secrets: `DUAL_BRIDGE_URL`, `DUAL_BRIDGE_API_KEY`, and `HOP_SEED_URL`.
4. (Optional) Paste `cloudflare_keepalive_worker.js` into a free Cloudflare Worker with a `*/10 * * * *` cron trigger.
5. Run `python3 smoke_test.py` locally or trigger `GET /health` in Safari to verify the Heart is beating.
