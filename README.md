# Autonomous Body Machine (2026 Production Repo)

24/7 autonomous multi-agent system with a **Brain** (Gemini, OpenRouter free models, or built-in offline rules + SQLite + Hops & Learn), **Heart** (async 24/7 pacemaker + `ntfy.sh` iPhone alerts + self-keepalive), **Workers** (Playwright 3-Hop Navigator, Playwright Scout, API/Webhook, Memory Synthesizer), **Lil Bots** (self-optimizing skill patchers), and **Dual Bridge** (FastAPI REST + FastMCP `/mcp`).

## Live setup (already running)
- **Body (Render Free):** https://autonomous-body-machine.onrender.com — open https://autonomous-body-machine.onrender.com/health and look for `"status":"alive"`.
- **Hourly worker (this repo):** `.github/workflows/playwright_hops_cron.yml` — **24x7 Playwright Hops & Learn Worker**. Every hour at minute 7 UTC it runs a 3-hop Playwright burst from `HOP_SEED_URL`, wakes the Body, and posts the learning to `POST /bridge/peer-sync`. Manual run: **Actions → 24x7 Playwright Hops & Learn Worker → Run workflow**.
- **Login:** GitHub OIDC (`id-token: write`). No bridge key is stored in GitHub.

## Repository secrets (this repo)
- `DUAL_BRIDGE_URL` = `https://autonomous-body-machine.onrender.com` (no trailing slash)
- `HOP_SEED_URL` = starting page for the 3 hops (for example `https://news.ycombinator.com`)
- `DUAL_BRIDGE_API_KEY` — optional. Add it only when you deploy a separate Render service from this repo; when present it replaces GitHub OIDC.

## Optional: deploy this repo as its own Render Free service
Render Free gives 750 instance hours per month per workspace. The live Body already uses almost all of them, so two always-on free services would run out of hours. If you want a separate `autonomous-body-dual-bridge` service instead:

1. Suspend the old `autonomous-body-machine` service in Render first.
2. Open https://render.com/deploy?repo=https://github.com/prettyboii23/autonomous-body-machine2 and tap **Apply**.
3. Enter `DUAL_BRIDGE_API_KEY` (32+ letters and numbers) and `NTFY_TOPIC`, then wait for **Live** at https://autonomous-body-dual-bridge.onrender.com/health.
4. In this repo: set `DUAL_BRIDGE_URL` to the new URL and add `DUAL_BRIDGE_API_KEY` with the same key.
5. Optional AI brain: add `OPENROUTER_API_KEY` (free at https://openrouter.ai/settings/keys, no card, uses `openrouter/free`) or `GEMINI_API_KEY` in Render → Environment. No key = built-in offline rules (`"brain_online":false`).

## Files Included
- `autonomous_body_machine.py` — Full Brain, Heart, Workers, Lil Bots & Dual Bridge server
- `requirements.txt` — Python 3.11+ dependencies
- `Dockerfile` — Slim Python 3.12 + `libatomic1` + Playwright Chromium image
- `render.yaml` — One-tap Render Free (`plan: free`) Blueprint
- `.github/workflows/playwright_hops_cron.yml` — Free hourly GitHub Actions Playwright 3-Hop worker
- `cloudflare_keepalive_worker.js` — Optional free Cloudflare Worker cron pinging `/health` every 10 minutes
- `smoke_test.py` — End-to-end verification suite
- `other_ai_dual_bridge_prompt.md` — Copy-paste handoff prompt for a Peer AI co-builder
- `.env.example` — Environment variable reference

## Quick test locally
```bash
python3 smoke_test.py
```
