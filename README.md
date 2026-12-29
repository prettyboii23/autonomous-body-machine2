# Autonomous Body Machine (2026 Production Repo)

24/7 autonomous multi-agent system with a **Brain** (Gemini, OpenRouter free models, or built-in offline rules + SQLite + Hops & Learn), **Heart** (async 24/7 pacemaker + `ntfy.sh` iPhone alerts + self-keepalive), **Workers** (Playwright 3-Hop Navigator, Playwright Scout, API/Webhook, Memory Synthesizer), **Lil Bots** (self-optimizing skill patchers), and **Dual Bridge** (FastAPI REST + FastMCP `/mcp`).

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

## Keys you need (2 + optional AI)

| Name | Where it goes | How to get it |
| --- | --- | --- |
| `DUAL_BRIDGE_API_KEY` | Render (asked at Blueprint creation) and GitHub secret | Your own long key (letters and numbers, 32+ characters). |
| `NTFY_TOPIC` | Render (asked at Blueprint creation) and the ntfy app | A private topic name. In the free ntfy app: tap `+`, enter the topic, tap **Subscribe**. |
| AI key (optional) | Render → Environment, after the first deploy | No key? The Body runs on built-in offline rules. Free workaround when Google asks for billing verification: `OPENROUTER_API_KEY` from https://openrouter.ai/settings/keys (no card, uses `openrouter/free`). `GEMINI_API_KEY` from https://aistudio.google.com/apikey also works. |

## 1. Deploy on Render Free (1-tap Blueprint)
1. Open https://render.com/deploy?repo=https://github.com/prettyboii23/autonomous-body-machine2 in Safari and sign in with GitHub.
2. Tap **Apply** when Render shows the `autonomous-body-dual-bridge` service (`plan: free`).
3. Paste `DUAL_BRIDGE_API_KEY` and `NTFY_TOPIC` when Render asks, then tap **Apply**.
4. Wait ~3–5 minutes for the Docker build to show **Live**. Open `https://autonomous-body-dual-bridge.onrender.com/health` in Safari and look for `"status":"alive"`. `"brain_online"` is `false` until you add an AI key. `"self_keepalive"` is `true` on Render, and `"self_keepalive_pings"` grows every 10 minutes.
5. Optional: add `OPENROUTER_API_KEY` (or `GEMINI_API_KEY`) in Render → your service → **Environment** → **Save Changes** to turn the Brain online. `"brain_online"` becomes `true`.

## 2. Turn on the hourly Playwright worker
1. Open https://github.com/prettyboii23/autonomous-body-machine2/settings/secrets/actions and add 3 repository secrets:
   - `DUAL_BRIDGE_URL` = `https://autonomous-body-dual-bridge.onrender.com` (no trailing slash)
   - `DUAL_BRIDGE_API_KEY` = the exact same key you entered in Render
   - `HOP_SEED_URL` = any starting webpage URL (for example `https://news.ycombinator.com`)
2. Open the **Actions** tab → **24x7 Playwright Hops & Learn Worker** → **Run workflow** to test a live 3-hop run immediately.
3. The worker runs every hour at minute 7 UTC. It wakes Render Free first (cold start can take ~60 seconds), then posts the learning to `/bridge/peer-sync`.

## 3. Quick test locally
```bash
python3 smoke_test.py
```
