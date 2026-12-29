"""
Autonomous Body Machine (2026.12 Production Startup)
====================================================
Architecture:
  - BRAIN (BrainCortex): Gemini v1beta (google-genai>=3.12.0, AI Studio Free Tier)
    + Persistent SQLite Memory + Hops & Learn Engine embedded into the whole Body.
  - HEART (HeartPulse): 24/7 concurrent async pacemaker, job dispatcher,
    circuit breaker, and iPhone 16 ntfy.sh push telemetry.
  - WORKERS (WorkerPool): Concurrent Playwright 1.66.1 Chromium Scout,
    3-Hop Graph Navigator, Async API/Webhook Worker, and Memory Synthesizer.
  - LIL BOTS (MicroOptimizerBots): Background micro-agents that audit worker
    telemetry, heal failing Playwright selectors, and upgrade worker skillsets.
  - DUAL BRIDGE (DualBridgeServer):
      Bridge A: FastAPI REST + iPhone 16 Apple Shortcut / Webhook interface.
      Bridge B: FastMCP 4.2.11 (/mcp) + Peer-AI Sync endpoints so another AI
                can connect, inspect skills, dispatch workers, and co-build.

Free-Tier 2026 Deployment (100% manageable from iPhone 16 Safari / GitHub App):
  1. Brain + Heart + Dual Bridge -> Render Free (750 hrs/mo, no card) or Railway Free
     or Oracle Cloud Always Free ARM VM (2 OCPU / 12 GB RAM).
  2. Heavy Playwright Worker Bursts -> GitHub Actions scheduled cron (free public repo)
     or Google Colab Free.
  3. Always-On Keepalive -> Cloudflare Worker Cron (100k req/day free) pinging /health.
  4. iPhone 16 Control -> Apple Shortcuts (POST /dispatch) + ntfy.sh app (push alerts).

Install (Python 3.11+):
  pip install "google-genai>=3.12.0" "fastmcp>=4.2.11" "playwright>=1.66.1" \
              fastapi uvicorn aiosqlite "pydantic>=2.10.0" httpx2
  playwright install chromium
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import os
import secrets
import time

import httpx2
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

import aiosqlite
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, ConfigDict, Field

# Late-2026 Google GenAI SDK (v3.12.0+, Free AI Studio mode, explicit v1beta)
os.environ.setdefault("GOOGLE_GENAI_USE_VERTEXAI", "FALSE")
from google import genai
from google.genai import types as genai_types

# FastMCP 4.2.x (MCP 2026-07-28 + Skills-over-MCP)
from fastmcp import FastMCP

# Playwright 1.66.x Async API
from playwright.async_api import async_playwright

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger("autonomous_body")

BRAIN_OFFLINE_PREFIX = "[BRAIN-OFFLINE-HEURISTIC]"

# Values an operator may type into a dashboard field to leave an optional key empty.
_PLACEHOLDER_KEYS = frozenset({"", "none", "offline", "unset", "skip", "disabled"})


# =============================================================================
# 1. STRICT PYDANTIC V2 CONTRACTS (SHARED ACROSS BRAIN, WORKERS & DUAL BRIDGE)
# =============================================================================

class StrictModel(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class WorkerSkill(StrictModel):
    skill_id: str
    worker_type: Literal["playwright_scout", "hop_navigator", "api_webhook", "synthesizer"]
    version: int = 1
    instructions: str
    selectors: list[str] = Field(default_factory=list)
    success_rate: float = 1.0
    total_runs: int = 0
    reward_multiplier: int = 1
    updated_at: str


class MissionRequest(StrictModel):
    mission_id: str = Field(default_factory=lambda: f"msn_{secrets.token_hex(6)}")
    worker_type: Literal["playwright_scout", "hop_navigator", "api_webhook", "synthesizer"]
    target: str
    objective: str
    max_hops: int = Field(default=3, ge=1, le=5)
    metadata: dict[str, Any] = Field(default_factory=dict)


class HopNode(StrictModel):
    hop_depth: int
    source: str
    discovered_target: str
    signal_score: float = Field(ge=0.0, le=1.0)
    extracted_insight: str


class WorkerResult(StrictModel):
    mission_id: str
    worker_type: str
    skill_id: str
    success: bool
    latency_ms: int
    summary: str
    hops: list[HopNode] = Field(default_factory=list)
    raw_signals: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None


class PeerAISyncPayload(StrictModel):
    peer_ai_name: str
    action: Literal["register_skill", "patch_skill", "enqueue_mission", "inject_learning"]
    payload: dict[str, Any]


# =============================================================================
# 2. SECRET RESOLUTION & ZERO-RAM-LEAK API KEY GUARD
# =============================================================================

def resolve_secret(key_name: str, default: str = "") -> str:
    """Resolve secrets cleanly from env vars or Google Colab userdata."""
    val = os.getenv(key_name)
    if val:
        return val.strip()
    try:
        from google.colab import userdata  # type: ignore
        colab_val = userdata.get(key_name)
        if colab_val:
            return str(colab_val).strip()
    except Exception:
        pass
    return default


class BridgeAuthGuard:
    """Stores only SHA-256 hash of bridge keys in memory; verifies in constant time."""

    def __init__(self) -> None:
        raw_key = resolve_secret("DUAL_BRIDGE_API_KEY")
        if not raw_key:
            buf = bytearray(secrets.token_urlsafe(32).encode("utf-8"))
            self._key_hash = hashlib.sha256(buf).hexdigest()
            logger.warning(
                "DUAL_BRIDGE_API_KEY not set. Generated ephemeral session key: %s",
                buf.decode("utf-8"),
            )
            for i in range(len(buf)):
                buf[i] = 0
        else:
            self._key_hash = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()

    def verify(self, provided_key: str | None) -> bool:
        if not provided_key:
            return False
        candidate_hash = hashlib.sha256(provided_key.encode("utf-8")).hexdigest()
        return hmac.compare_digest(self._key_hash, candidate_hash)


# =============================================================================
# 3. PERSISTENT BODY MEMORY (SQLITE / AIOSQLITE)
# =============================================================================

class BodyMemoryStore:
    """Unified SQLite nervous system storing skills, hop learnings, and telemetry."""

    def __init__(self, db_path: str = "body_memory.db") -> None:
        self.db_path = db_path
        self._db: aiosqlite.Connection | None = None

    async def init(self) -> None:
        self._db = await aiosqlite.connect(self.db_path)
        self._db.row_factory = aiosqlite.Row
        await self._db.executescript(
            """
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS skills (
                skill_id TEXT PRIMARY KEY,
                worker_type TEXT NOT NULL,
                version INTEGER NOT NULL,
                instructions TEXT NOT NULL,
                selectors_json TEXT NOT NULL,
                success_rate REAL NOT NULL,
                total_runs INTEGER NOT NULL,
                reward_multiplier INTEGER NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS hop_learnings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                mission_id TEXT NOT NULL,
                hop_depth INTEGER NOT NULL,
                source TEXT NOT NULL,
                discovered_target TEXT NOT NULL,
                signal_score REAL NOT NULL,
                extracted_insight TEXT NOT NULL,
                embedded_into_brain INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS run_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                mission_id TEXT NOT NULL,
                worker_type TEXT NOT NULL,
                skill_id TEXT NOT NULL,
                success INTEGER NOT NULL,
                latency_ms INTEGER NOT NULL,
                summary TEXT NOT NULL,
                error TEXT,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS brain_directives (
                directive_key TEXT PRIMARY KEY,
                directive_text TEXT NOT NULL,
                confidence REAL NOT NULL,
                updated_at TEXT NOT NULL
            );
            """
        )
        await self._db.commit()
        await self._seed_default_skills()

    async def close(self) -> None:
        if self._db:
            await self._db.close()

    async def _seed_default_skills(self) -> None:
        now = datetime.now(timezone.utc).isoformat()
        defaults = [
            WorkerSkill(
                skill_id="playwright_scout_core",
                worker_type="playwright_scout",
                instructions=(
                    "Load target URL in headless Chromium, wait for networkidle or DOM "
                    "ready, capture ARIA accessibility snapshot and visible links, and "
                    "return structured high-signal text without triggering aggressive loops."
                ),
                selectors=["main", "article", "h1, h2", "a[href]"],
                updated_at=now,
            ),
            WorkerSkill(
                skill_id="hop_navigator_3hop",
                worker_type="hop_navigator",
                instructions=(
                    "Perform multi-hop discovery (up to 3 hops) starting from a seed URL "
                    "or topic, ranking outbound links by topical relevance and novelty."
                ),
                selectors=["a[href]", "nav a[href]", "main a[href]"],
                updated_at=now,
            ),
            WorkerSkill(
                skill_id="api_webhook_fetcher",
                worker_type="api_webhook",
                instructions=(
                    "Fetch structured JSON, RSS, or webhook endpoints asynchronously "
                    "with strict timeouts and clean error handling."
                ),
                selectors=[],
                updated_at=now,
            ),
            WorkerSkill(
                skill_id="memory_synthesizer_core",
                worker_type="synthesizer",
                instructions=(
                    "Compress recent Hop learnings and Worker outputs into concise "
                    "system-wide Brain directives that boost future worker precision."
                ),
                selectors=[],
                updated_at=now,
            ),
        ]
        assert self._db is not None
        for sk in defaults:
            await self._db.execute(
                """
                INSERT OR IGNORE INTO skills
                (skill_id, worker_type, version, instructions, selectors_json,
                 success_rate, total_runs, reward_multiplier, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sk.skill_id,
                    sk.worker_type,
                    sk.version,
                    sk.instructions,
                    json.dumps(sk.selectors),
                    sk.success_rate,
                    sk.total_runs,
                    sk.reward_multiplier,
                    sk.updated_at,
                ),
            )
        await self._db.commit()

    async def get_skill(self, worker_type: str) -> WorkerSkill:
        assert self._db is not None
        async with self._db.execute(
            "SELECT * FROM skills WHERE worker_type = ? ORDER BY version DESC LIMIT 1",
            (worker_type,),
        ) as cur:
            row = await cur.fetchone()
        if not row:
            raise KeyError(f"No skill registered for worker_type={worker_type}")
        return WorkerSkill(
            skill_id=row["skill_id"],
            worker_type=row["worker_type"],
            version=row["version"],
            instructions=row["instructions"],
            selectors=json.loads(row["selectors_json"]),
            success_rate=row["success_rate"],
            total_runs=row["total_runs"],
            reward_multiplier=row["reward_multiplier"],
            updated_at=row["updated_at"],
        )

    async def list_skills(self) -> list[WorkerSkill]:
        assert self._db is not None
        async with self._db.execute("SELECT * FROM skills ORDER BY worker_type") as cur:
            rows = await cur.fetchall()
        return [
            WorkerSkill(
                skill_id=r["skill_id"],
                worker_type=r["worker_type"],
                version=r["version"],
                instructions=r["instructions"],
                selectors=json.loads(r["selectors_json"]),
                success_rate=r["success_rate"],
                total_runs=r["total_runs"],
                reward_multiplier=r["reward_multiplier"],
                updated_at=r["updated_at"],
            )
            for r in rows
        ]

    async def upsert_skill(self, skill: WorkerSkill) -> None:
        assert self._db is not None
        await self._db.execute(
            """
            INSERT INTO skills
            (skill_id, worker_type, version, instructions, selectors_json,
             success_rate, total_runs, reward_multiplier, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(skill_id) DO UPDATE SET
                version=excluded.version,
                instructions=excluded.instructions,
                selectors_json=excluded.selectors_json,
                success_rate=excluded.success_rate,
                total_runs=excluded.total_runs,
                reward_multiplier=excluded.reward_multiplier,
                updated_at=excluded.updated_at
            """,
            (
                skill.skill_id,
                skill.worker_type,
                skill.version,
                skill.instructions,
                json.dumps(skill.selectors),
                skill.success_rate,
                skill.total_runs,
                skill.reward_multiplier,
                skill.updated_at,
            ),
        )
        await self._db.commit()

    async def log_run(self, res: WorkerResult) -> None:
        assert self._db is not None
        now = datetime.now(timezone.utc).isoformat()
        await self._db.execute(
            """
            INSERT INTO run_logs
            (mission_id, worker_type, skill_id, success, latency_ms, summary, error, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                res.mission_id,
                res.worker_type,
                res.skill_id,
                1 if res.success else 0,
                res.latency_ms,
                res.summary,
                res.error,
                now,
            ),
        )
        for hop in res.hops:
            await self._db.execute(
                """
                INSERT INTO hop_learnings
                (mission_id, hop_depth, source, discovered_target, signal_score,
                 extracted_insight, embedded_into_brain, created_at)
                VALUES (?, ?, ?, ?, ?, ?, 1, ?)
                """,
                (
                    res.mission_id,
                    hop.hop_depth,
                    hop.source,
                    hop.discovered_target,
                    hop.signal_score,
                    hop.extracted_insight,
                    now,
                ),
            )
        await self._db.commit()

    async def upsert_directive(self, key: str, text: str, confidence: float) -> None:
        assert self._db is not None
        now = datetime.now(timezone.utc).isoformat()
        await self._db.execute(
            """
            INSERT INTO brain_directives (directive_key, directive_text, confidence, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(directive_key) DO UPDATE SET
                directive_text=excluded.directive_text,
                confidence=excluded.confidence,
                updated_at=excluded.updated_at
            """,
            (key, text, confidence, now),
        )
        await self._db.commit()

    async def get_recent_directives(self, limit: int = 8) -> list[dict[str, Any]]:
        assert self._db is not None
        async with self._db.execute(
            "SELECT * FROM brain_directives ORDER BY updated_at DESC LIMIT ?", (limit,)
        ) as cur:
            rows = await cur.fetchall()
        return [dict(r) for r in rows]

    async def get_recent_runs(self, limit: int = 15) -> list[dict[str, Any]]:
        assert self._db is not None
        async with self._db.execute(
            "SELECT * FROM run_logs ORDER BY id DESC LIMIT ?", (limit,)
        ) as cur:
            rows = await cur.fetchall()
        return [dict(r) for r in rows]


# =============================================================================
# 4. THE BRAIN (GEMINI V1BETA + HOPS & LEARN EMBEDDING ENGINE)
# =============================================================================

class BrainCortex:
    """Central reasoning organ that plans, scores Hops, and embeds learnings body-wide.

    Backends, in order:
      1. Gemini via GEMINI_API_KEY (free AI Studio key, optional).
      2. Any OpenAI-compatible endpoint via OPENROUTER_API_KEY (or LLM_API_KEY) + LLM_MODEL,
         for example OpenRouter free models (no bank card needed). This is the free workaround
         for Google accounts that cannot create a Gemini key.
      3. Offline heuristics: no key at all. The Body still runs.
    """

    def __init__(self, memory: BodyMemoryStore) -> None:
        self.memory = memory
        self._client: genai.Client | None = None
        self._consecutive_failures = 0
        self._circuit_open_until = 0.0
        self._breaker_threshold = 3
        self._breaker_cooldown_sec = 60.0
        self._timeout_sec = float(os.getenv("BRAIN_TIMEOUT_SEC", "30") or 30)

        gemini_key = resolve_secret("GEMINI_API_KEY").strip()
        gemini_model = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
        if gemini_key.lower() not in _PLACEHOLDER_KEYS:
            self._client = genai.Client(
                api_key=gemini_key,
                http_options=genai_types.HttpOptions(api_version="v1beta"),
            )

        llm_key = (resolve_secret("LLM_API_KEY") or resolve_secret("OPENROUTER_API_KEY")).strip()
        self._llm_api_key = "" if llm_key.lower() in _PLACEHOLDER_KEYS else llm_key
        self._llm_base_url = os.getenv("LLM_BASE_URL", "https://openrouter.ai/api/v1").strip().rstrip("/")
        self._llm_model = os.getenv("LLM_MODEL", "openrouter/free").strip()
        self._llm_ready = bool(self._llm_api_key and self._llm_base_url and self._llm_model)

        if self._client is not None:
            self.backend = "gemini"
            self.model_id = gemini_model
        elif self._llm_ready:
            self.backend = "openai_compatible"
            self.model_id = self._llm_model
            logger.info("Brain LLM backend: openai_compatible (model=%s).", self.model_id)
        else:
            self.backend = "offline_heuristic"
            self.model_id = "offline-heuristic"
            logger.warning(
                "No GEMINI_API_KEY or OPENROUTER_API_KEY set; Brain runs in offline heuristic mode."
            )

    @property
    def online(self) -> bool:
        return self._client is not None or self._llm_ready

    @property
    def circuit_open(self) -> bool:
        return time.monotonic() < self._circuit_open_until

    async def compose(self, system_role: str, prompt: str, temperature: float = 0.3) -> str | None:
        """Call the active LLM. Return None when offline, the circuit is open, or the call fails."""
        if not self.online or self.circuit_open:
            return None

        directives = await self.memory.get_recent_directives(limit=8)
        embedded_context = "\n".join(
            f"- ({d['directive_key']}, conf={float(d['confidence']):.2f}): {d['directive_text']}"
            for d in directives
        )
        full_system = (
            f"{system_role}\n\n"
            f"EMBEDDED BODY DIRECTIVES (learned from prior Hops & Workers):\n"
            f"{embedded_context or 'None yet.'}"
        )

        try:
            if self._client is not None:

                def _sync_generate() -> str:
                    resp = self._client.models.generate_content(
                        model=self.model_id,
                        contents=prompt,
                        config=genai_types.GenerateContentConfig(
                            system_instruction=full_system,
                            temperature=temperature,
                        ),
                    )
                    return (resp.text or "").strip()

                text = await asyncio.wait_for(asyncio.to_thread(_sync_generate), timeout=self._timeout_sec)
            else:
                text = await asyncio.wait_for(
                    self._call_openai_compatible(full_system, prompt, temperature),
                    timeout=self._timeout_sec,
                )
            if not text:
                raise RuntimeError("LLM returned an empty response")
            self._consecutive_failures = 0
            self._circuit_open_until = 0.0
            return text
        except Exception as exc:
            self._consecutive_failures += 1
            if self._consecutive_failures >= self._breaker_threshold:
                self._circuit_open_until = time.monotonic() + self._breaker_cooldown_sec
                logger.warning(
                    "Brain circuit opened for %.0fs after %d failures: %s",
                    self._breaker_cooldown_sec,
                    self._consecutive_failures,
                    exc,
                )
            else:
                logger.warning(
                    "Brain call failed (%d/%d): %s",
                    self._consecutive_failures,
                    self._breaker_threshold,
                    exc,
                )
            return None

    async def _call_openai_compatible(
        self, system_instruction: str, prompt: str, temperature: float
    ) -> str:
        """Call any OpenAI-compatible /chat/completions endpoint (OpenRouter free models, Groq, ...)."""
        headers = {
            "Authorization": f"Bearer {self._llm_api_key}",
            "Content-Type": "application/json",
            "X-Title": "Autonomous Body Machine",
        }
        payload = {
            "model": self._llm_model,
            "messages": [
                {"role": "system", "content": system_instruction},
                {"role": "user", "content": prompt},
            ],
            "temperature": temperature,
        }
        async with httpx2.AsyncClient(timeout=self._timeout_sec) as client:
            response = await client.post(
                f"{self._llm_base_url}/chat/completions",
                headers=headers,
                content=json.dumps(payload),
            )
            response.raise_for_status()
            data = response.json()
        choices = data.get("choices") or []
        if not choices:
            raise RuntimeError(f"LLM response had no choices: {str(data)[:200]}")
        content = (choices[0].get("message") or {}).get("content")
        if isinstance(content, list):
            content = "".join(
                str(part.get("text", "")) for part in content if isinstance(part, dict)
            )
        return str(content or "").strip()

    async def think(self, system_role: str, prompt: str) -> str:
        """Compose an answer, or return a clearly marked local heuristic when no LLM is available."""
        text = await self.compose(system_role, prompt)
        if text is not None:
            return text
        compact = " ".join(prompt.split())[:240]
        return f"{BRAIN_OFFLINE_PREFIX} processed objective locally: {compact}"

    @staticmethod
    def _heuristic_directive(result: WorkerResult) -> str:
        best = max(result.hops, key=lambda hop: hop.signal_score)
        rule = (
            f"For {result.worker_type} missions, follow high-signal links such as "
            f"{best.discovered_target} found from {best.source} "
            f"(signal {best.signal_score:.2f}). {best.extracted_insight[:180]}"
        )
        return " ".join(rule.split())[:600]

    async def embed_hops_into_body(self, result: WorkerResult) -> str:
        """Distill Hop discoveries into a permanent Brain directive embedded across workers."""
        if not result.hops:
            return "No hops to embed."
        hop_lines = "\n".join(
            f"Hop {h.hop_depth} ({h.signal_score:.2f}): {h.source} -> {h.discovered_target} | {h.extracted_insight}"
            for h in result.hops
        )
        distilled = await self.compose(
            system_role=(
                "You are the Brain Cortex of an autonomous 24/7 agent body. "
                "Distill multi-hop discoveries into ONE concise, reusable operational rule "
                "(max 2 sentences) that improves future Playwright scouts and workers."
            ),
            prompt=f"Mission {result.mission_id} discoveries:\n{hop_lines}",
        )
        if not distilled:
            distilled = self._heuristic_directive(result)
        avg_score = sum(h.signal_score for h in result.hops) / len(result.hops)
        digest = hashlib.sha1(hop_lines.encode("utf-8")).hexdigest()[:8]
        directive_key = f"hop_rule_{result.worker_type}_{digest}"
        await self.memory.upsert_directive(
            directive_key, " ".join(distilled.split())[:600], round(float(avg_score), 3)
        )
        return distilled


# =============================================================================
# 5. THE WORKERS (CONCURRENT PLAYWRIGHT 1.66.1 + HOPS + API + SYNTHESIZER)
# =============================================================================

class WorkerPool:
    """Executes specialized missions concurrently using live Brain-embedded skills."""

    def __init__(self, memory: BodyMemoryStore, brain: BrainCortex) -> None:
        self.memory = memory
        self.brain = brain
        self._semaphore = asyncio.Semaphore(int(os.getenv("MAX_CONCURRENT_WORKERS", "3")))

    async def execute(self, mission: MissionRequest) -> WorkerResult:
        async with self._semaphore:
            t0 = time.perf_counter()
            skill = await self.memory.get_skill(mission.worker_type)
            try:
                if mission.worker_type == "playwright_scout":
                    res = await self._run_playwright_scout(mission, skill, t0)
                elif mission.worker_type == "hop_navigator":
                    res = await self._run_hop_navigator(mission, skill, t0)
                elif mission.worker_type == "api_webhook":
                    res = await self._run_api_webhook(mission, skill, t0)
                else:
                    res = await self._run_synthesizer(mission, skill, t0)
            except Exception as exc:
                latency = int((time.perf_counter() - t0) * 1000)
                res = WorkerResult(
                    mission_id=mission.mission_id,
                    worker_type=mission.worker_type,
                    skill_id=skill.skill_id,
                    success=False,
                    latency_ms=latency,
                    summary=f"Worker {mission.worker_type} failed on {mission.target}",
                    error=str(exc),
                )

            await self.memory.log_run(res)
            await self._update_skill_stats(skill, res.success)
            if res.hops:
                await self.brain.embed_hops_into_body(res)
            return res

    async def _update_skill_stats(self, skill: WorkerSkill, success: bool) -> None:
        total = skill.total_runs + 1
        prev_ok = skill.success_rate * skill.total_runs
        new_rate = (prev_ok + (1.0 if success else 0.0)) / total
        new_mult = min(skill.reward_multiplier * 2, 1 << 20) if success else max(1, skill.reward_multiplier // 2)
        updated = skill.model_copy(
            update={
                "total_runs": total,
                "success_rate": round(new_rate, 4),
                "reward_multiplier": new_mult,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
        )
        await self.memory.upsert_skill(updated)

    async def _run_playwright_scout(
        self, mission: MissionRequest, skill: WorkerSkill, t0: float
    ) -> WorkerResult:
        async with async_playwright() as p:
            browser = await p.chromium.launch(
                headless=True,
                args=["--no-sandbox", "--disable-dev-shm-usage"],
            )
            context = await browser.new_context(
                viewport={"width": 1280, "height": 800},
                user_agent=(
                    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/160.0.0.0 Safari/537.36"
                ),
            )
            page = await context.new_page()
            await page.goto(mission.target, wait_until="domcontentloaded", timeout=25_000)
            title = await page.title()

            extracted_blocks: list[str] = []
            for sel in skill.selectors:
                try:
                    loc = page.locator(sel).first
                    if await loc.count() > 0:
                        txt = (await loc.inner_text(timeout=3_000)).strip()
                        if txt:
                            extracted_blocks.append(f"[{sel}] {txt[:400]}")
                except Exception:
                    continue

            links = await page.eval_on_selector_all(
                "a[href]",
                "els => els.slice(0, 20).map(e => ({text: (e.innerText||'').trim().slice(0,80), href: e.href}))",
            )
            await browser.close()

        synthesis = await self.brain.think(
            system_role=f"Playwright Scout Skill ({skill.skill_id} v{skill.version}): {skill.instructions}",
            prompt=(
                f"Objective: {mission.objective}\n"
                f"Page Title: {title}\n"
                f"Extracted Content:\n" + "\n".join(extracted_blocks[:5])
            ),
        )
        latency = int((time.perf_counter() - t0) * 1000)
        return WorkerResult(
            mission_id=mission.mission_id,
            worker_type=mission.worker_type,
            skill_id=skill.skill_id,
            success=True,
            latency_ms=latency,
            summary=synthesis,
            raw_signals={"title": title, "links_found": len(links), "sample_links": links[:8]},
        )

    async def _run_hop_navigator(
        self, mission: MissionRequest, skill: WorkerSkill, t0: float
    ) -> WorkerResult:
        """Multi-hop web discovery engine (Hop 1 -> Hop N) that feeds Hops & Learn."""
        hops: list[HopNode] = []
        visited: set[str] = set()
        current_url = mission.target

        async with async_playwright() as p:
            browser = await p.chromium.launch(
                headless=True,
                args=["--no-sandbox", "--disable-dev-shm-usage"],
            )
            page = await browser.new_page()
            for depth in range(1, mission.max_hops + 1):
                if not current_url or current_url in visited:
                    break
                visited.add(current_url)
                await page.goto(current_url, wait_until="domcontentloaded", timeout=20_000)
                title = await page.title()
                links = await page.eval_on_selector_all(
                    "a[href^='http']",
                    "els => els.slice(0, 25).map(e => ({text: (e.innerText||'').trim(), href: e.href}))",
                )
                candidates = [l for l in links if l["href"] not in visited and l["text"]]
                next_hop = candidates[0]["href"] if candidates else current_url
                insight = f"Depth {depth} on '{title[:70]}' yielded {len(candidates)} fresh links."
                hops.append(
                    HopNode(
                        hop_depth=depth,
                        source=current_url,
                        discovered_target=next_hop,
                        signal_score=round(min(1.0, 0.5 + 0.02 * len(candidates)), 3),
                        extracted_insight=insight,
                    )
                )
                current_url = next_hop
            await browser.close()

        summary = await self.brain.think(
            system_role=f"Hop Navigator Skill ({skill.skill_id} v{skill.version}): {skill.instructions}",
            prompt=(
                f"Objective: {mission.objective}\n"
                f"Completed {len(hops)} hops:\n"
                + "\n".join(f"- Hop {h.hop_depth}: {h.source} -> {h.discovered_target} ({h.extracted_insight})" for h in hops)
            ),
        )
        latency = int((time.perf_counter() - t0) * 1000)
        return WorkerResult(
            mission_id=mission.mission_id,
            worker_type=mission.worker_type,
            skill_id=skill.skill_id,
            success=True,
            latency_ms=latency,
            summary=summary,
            hops=hops,
        )

    async def _run_api_webhook(
        self, mission: MissionRequest, skill: WorkerSkill, t0: float
    ) -> WorkerResult:
        import httpx2  # type: ignore

        async with httpx2.AsyncClient(timeout=15.0) as client:
            resp = await client.get(mission.target)
            resp.raise_for_status()
            snippet = resp.text[:1500]

        summary = await self.brain.think(
            system_role=f"API/Webhook Skill ({skill.skill_id} v{skill.version}): {skill.instructions}",
            prompt=f"Objective: {mission.objective}\nHTTP {resp.status_code} body:\n{snippet}",
        )
        latency = int((time.perf_counter() - t0) * 1000)
        return WorkerResult(
            mission_id=mission.mission_id,
            worker_type=mission.worker_type,
            skill_id=skill.skill_id,
            success=True,
            latency_ms=latency,
            summary=summary,
            raw_signals={"status_code": resp.status_code, "bytes": len(resp.content)},
        )

    async def _run_synthesizer(
        self, mission: MissionRequest, skill: WorkerSkill, t0: float
    ) -> WorkerResult:
        recent_runs = await self.memory.get_recent_runs(limit=10)
        summary = await self.brain.think(
            system_role=f"Memory Synthesizer ({skill.skill_id} v{skill.version}): {skill.instructions}",
            prompt=f"Objective: {mission.objective}\nRecent runs:\n{json.dumps(recent_runs, indent=2)}",
        )
        await self.memory.upsert_directive("body_synthesis_latest", summary, 0.92)
        latency = int((time.perf_counter() - t0) * 1000)
        return WorkerResult(
            mission_id=mission.mission_id,
            worker_type=mission.worker_type,
            skill_id=skill.skill_id,
            success=True,
            latency_ms=latency,
            summary=summary,
        )


# =============================================================================
# 6. THE LIL BOTS (MICRO-OPTIMIZERS ENHANCING & TWEAKING WORKER SKILLSETS)
# =============================================================================

class MicroOptimizerBots:
    """
    Lightweight background bots that continuously inspect Worker telemetry,
    patch underperforming prompts/selectors, and push upgraded skills into SQLite.
    """

    def __init__(self, memory: BodyMemoryStore, brain: BrainCortex) -> None:
        self.memory = memory
        self.brain = brain

    async def run_optimization_cycle(self) -> list[str]:
        improvements: list[str] = []
        skills = await self.memory.list_skills()
        recent_runs = await self.memory.get_recent_runs(limit=20)

        for skill in skills:
            skill_runs = [r for r in recent_runs if r["skill_id"] == skill.skill_id]
            failures = [r for r in skill_runs if r["success"] == 0]
            if not failures and skill.success_rate >= 0.85:
                continue

            # Lil Bot: PromptRefinerBot + SelectorHealerBot
            error_context = "\n".join(f"- {f['error']}" for f in failures[:5])
            upgraded_instructions = await self.brain.think(
                system_role=(
                    "You are a Lil Bot (Skill Optimizer). Rewrite the worker skill instructions "
                    "to fix the observed failures while keeping it concise and actionable."
                ),
                prompt=(
                    f"Skill ID: {skill.skill_id} (v{skill.version}, success_rate={skill.success_rate})\n"
                    f"Current Instructions: {skill.instructions}\n"
                    f"Recent Failures:\n{error_context or 'Low success rate observed.'}"
                ),
            )
            patched = skill.model_copy(
                update={
                    "version": skill.version + 1,
                    "instructions": upgraded_instructions[:1200],
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                }
            )
            await self.memory.upsert_skill(patched)
            improvements.append(f"Upgraded {skill.skill_id} -> v{patched.version}")
        return improvements


# =============================================================================
# 7. THE HEART (24/7 PACEMAKER, QUEUE DISPATCHER & IPHONE 16 NTFY ALERTS)
# =============================================================================

@dataclass
class HeartStatus:
    beats: int = 0
    started_at: str = ""
    last_beat_at: str = ""
    queued_missions: int = 0
    last_optimization: list[str] | None = None


class HeartPulse:
    """24/7 async heartbeat that keeps the Body alive, dispatches workers, and alerts iOS."""

    def __init__(
        self,
        memory: BodyMemoryStore,
        workers: WorkerPool,
        lil_bots: MicroOptimizerBots,
    ) -> None:
        self.memory = memory
        self.workers = workers
        self.lil_bots = lil_bots
        self.queue: asyncio.Queue[MissionRequest] = asyncio.Queue()
        self.status = HeartStatus(started_at=datetime.now(timezone.utc).isoformat())
        self._stop_event = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self.interval_sec = int(os.getenv("HEART_INTERVAL_SEC", "60"))
        self.ntfy_topic = resolve_secret("NTFY_TOPIC")

    async def start(self) -> None:
        self._task = asyncio.create_task(self._pacemaker_loop(), name="heart_pacemaker")
        logger.info("HeartPulse started (interval=%ss).", self.interval_sec)

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    async def enqueue(self, mission: MissionRequest) -> None:
        await self.queue.put(mission)
        self.status.queued_missions = self.queue.qsize()

    async def notify_iphone(self, title: str, message: str) -> None:
        """Free zero-config iOS push notification via ntfy.sh."""
        if not self.ntfy_topic:
            return
        try:
            import httpx2  # type: ignore

            async with httpx2.AsyncClient(timeout=8.0) as client:
                await client.post(
                    f"https://ntfy.sh/{self.ntfy_topic}",
                    headers={"Title": title, "Priority": "default"},
                    content=message.encode("utf-8"),
                )
        except Exception as exc:
            logger.warning("ntfy push skipped: %s", exc)

    async def _pacemaker_loop(self) -> None:
        while not self._stop_event.is_set():
            self.status.beats += 1
            self.status.last_beat_at = datetime.now(timezone.utc).isoformat()

            # Drain up to 3 queued missions concurrently per heartbeat
            batch: list[MissionRequest] = []
            while not self.queue.empty() and len(batch) < 3:
                batch.append(self.queue.get_nowait())
            self.status.queued_missions = self.queue.qsize()

            if batch:
                results = await asyncio.gather(
                    *(self.workers.execute(m) for m in batch),
                    return_exceptions=False,
                )
                ok_count = sum(1 for r in results if r.success)
                await self.notify_iphone(
                    title=f"Body Beat #{self.status.beats}",
                    message=f"Completed {ok_count}/{len(results)} missions.",
                )

            # Every 5 beats, let the Lil Bots tune & upgrade worker skills
            if self.status.beats % 5 == 0:
                upgrades = await self.lil_bots.run_optimization_cycle()
                self.status.last_optimization = upgrades
                if upgrades:
                    logger.info("Lil Bots upgraded skills: %s", upgrades)

            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=self.interval_sec)
            except asyncio.TimeoutError:
                continue


# =============================================================================
# 8. THE DUAL BRIDGE (FASTAPI REST + FASTMCP 4.2.11 FOR EXTERNAL AI)
# =============================================================================

memory_store = BodyMemoryStore(db_path=os.getenv("BODY_DB_PATH", "body_memory.db"))
brain_cortex = BrainCortex(memory_store)
worker_pool = WorkerPool(memory_store, brain_cortex)
lil_bots_engine = MicroOptimizerBots(memory_store, brain_cortex)
heart_pulse = HeartPulse(memory_store, worker_pool, lil_bots_engine)
auth_guard = BridgeAuthGuard()

# Bridge B: FastMCP 4.2.11 Server for External AI Agents (Claude, ChatGPT, Gemini, Cursor)
mcp_bridge = FastMCP(name="AutonomousBodyDualBridge")


@mcp_bridge.tool()
async def inspect_body_state() -> dict[str, Any]:
    """Return live Heart status, active Worker skills, and embedded Brain directives."""
    skills = await memory_store.list_skills()
    directives = await memory_store.get_recent_directives(limit=10)
    return {
        "heart": {
            "beats": heart_pulse.status.beats,
            "started_at": heart_pulse.status.started_at,
            "last_beat_at": heart_pulse.status.last_beat_at,
            "queued_missions": heart_pulse.status.queued_missions,
        },
        "skills": [s.model_dump() for s in skills],
        "brain_directives": directives,
    }


@mcp_bridge.tool()
async def dispatch_worker(
    worker_type: Literal["playwright_scout", "hop_navigator", "api_webhook", "synthesizer"],
    target: str,
    objective: str,
    max_hops: int = 3,
) -> dict[str, Any]:
    """Execute a Worker immediately and embed any Hop learnings into the Brain."""
    mission = MissionRequest(
        worker_type=worker_type,
        target=target,
        objective=objective,
        max_hops=max_hops,
    )
    res = await worker_pool.execute(mission)
    return res.model_dump()


@mcp_bridge.tool()
async def upgrade_worker_skill(
    skill_id: str,
    worker_type: Literal["playwright_scout", "hop_navigator", "api_webhook", "synthesizer"],
    new_instructions: str,
    selectors: list[str] | None = None,
) -> dict[str, Any]:
    """Allow a connected Peer AI or Lil Bot to upgrade a Worker's skillset live."""
    existing = await memory_store.get_skill(worker_type)
    upgraded = existing.model_copy(
        update={
            "skill_id": skill_id or existing.skill_id,
            "version": existing.version + 1,
            "instructions": new_instructions,
            "selectors": selectors if selectors is not None else existing.selectors,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
    )
    await memory_store.upsert_skill(upgraded)
    return {"status": "upgraded", "skill": upgraded.model_dump()}


@mcp_bridge.tool()
async def trigger_lil_bots() -> dict[str, Any]:
    """Force an immediate Lil Bot optimization pass across all workers."""
    upgrades = await lil_bots_engine.run_optimization_cycle()
    return {"upgrades": upgrades}


# Build ASGI MCP app and combine lifespans with FastAPI
mcp_http_app = mcp_bridge.http_app(path="/")


keepalive_state: dict[str, Any] = {"enabled": False, "pings": 0}


async def self_keepalive_loop() -> None:
    """Ping our own public /health so Render Free stays awake even if the hourly cron is late."""
    base = (os.getenv("PUBLIC_BASE_URL") or os.getenv("RENDER_EXTERNAL_URL") or "").strip().rstrip("/")
    try:
        interval = float(os.getenv("SELF_KEEPALIVE_SEC", "600") or 600)
    except ValueError:
        interval = 600.0
    if not base or interval <= 0:
        return
    keepalive_state["enabled"] = True
    url = f"{base}/health"
    logger.info("Self keepalive enabled: GET %s every %ss.", url, int(interval))
    async with httpx2.AsyncClient(timeout=15.0, follow_redirects=True) as client:
        while True:
            try:
                await asyncio.sleep(interval)
                response = await client.get(url)
                keepalive_state["pings"] += 1
                if response.status_code != 200:
                    logger.warning("Self keepalive got HTTP %s", response.status_code)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Self keepalive ping skipped: %s", exc)


@asynccontextmanager
async def body_lifespan(app: FastAPI):
    await memory_store.init()
    await heart_pulse.start()
    keepalive_task = asyncio.create_task(self_keepalive_loop(), name="self_keepalive")
    try:
        async with mcp_http_app.lifespan(app):
            yield
    finally:
        keepalive_task.cancel()
        try:
            await keepalive_task
        except asyncio.CancelledError:
            pass
        await heart_pulse.stop()
        await memory_store.close()


app = FastAPI(
    title="Autonomous Body Machine — Dual Bridge (2026)",
    version="2026.12.1",
    lifespan=body_lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def protect_mcp_bridge(request: Request, call_next):
    if request.url.path.startswith("/mcp"):
        api_key = request.headers.get("x-api-key")
        if not auth_guard.verify(api_key):
            raise HTTPException(status_code=401, detail="Invalid or missing x-api-key for /mcp")
    return await call_next(request)


def require_bridge_key(x_api_key: str | None = Header(default=None)) -> None:
    if not auth_guard.verify(x_api_key):
        raise HTTPException(status_code=401, detail="Invalid or missing x-api-key")


# Bridge A: FastAPI REST Endpoints (iPhone 16 Shortcuts, Render, GitHub Actions, Peer AI)
@app.get("/health")
async def health() -> dict[str, Any]:
    return {
        "status": "alive",
        "version": app.version,
        "beats": heart_pulse.status.beats,
        "queued": heart_pulse.status.queued_missions,
        "brain_online": brain_cortex.online,
        "brain_backend": brain_cortex.backend,
        "brain_model": brain_cortex.model_id,
        "ntfy_configured": bool(heart_pulse.ntfy_topic),
        "self_keepalive": bool(keepalive_state["enabled"]),
        "self_keepalive_pings": int(keepalive_state["pings"]),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@app.get("/bridge/handshake", dependencies=[Depends(require_bridge_key)])
async def bridge_handshake() -> dict[str, Any]:
    """External AI discovery endpoint: returns live capabilities, schemas, and MCP path."""
    skills = await memory_store.list_skills()
    return {
        "machine": "Autonomous Body Machine (2026.12)",
        "protocols": {
            "rest_bridge": "/dispatch, /enqueue, /bridge/peer-sync, /skills",
            "mcp_bridge": "/mcp (FastMCP 4.2.11 Streamable HTTP, header: x-api-key)",
        },
        "active_skills": [s.model_dump() for s in skills],
        "brain_directives": await memory_store.get_recent_directives(limit=8),
    }


@app.post("/dispatch", dependencies=[Depends(require_bridge_key)])
async def dispatch_now(mission: MissionRequest) -> WorkerResult:
    """Run a worker immediately (great for iPhone 16 Apple Shortcut triggers)."""
    return await worker_pool.execute(mission)


@app.post("/enqueue", dependencies=[Depends(require_bridge_key)])
async def enqueue_mission(mission: MissionRequest) -> dict[str, Any]:
    """Queue a mission for the 24/7 HeartPulse loop."""
    await heart_pulse.enqueue(mission)
    return {"queued": True, "mission_id": mission.mission_id, "queue_size": heart_pulse.queue.qsize()}


@app.post("/bridge/peer-sync", dependencies=[Depends(require_bridge_key)])
async def peer_ai_sync(sync: PeerAISyncPayload) -> dict[str, Any]:
    """Dual Bridge sync endpoint allowing another AI to upgrade skills or inject learnings."""
    if sync.action == "enqueue_mission":
        mission = MissionRequest(**sync.payload)
        await heart_pulse.enqueue(mission)
        return {"peer": sync.peer_ai_name, "status": "mission_enqueued", "mission_id": mission.mission_id}

    if sync.action == "inject_learning":
        key = str(sync.payload.get("key", f"peer_{sync.peer_ai_name}_{int(time.time())}"))
        text = str(sync.payload["text"])
        conf = float(sync.payload.get("confidence", 0.9))
        await memory_store.upsert_directive(key, text, conf)
        return {"peer": sync.peer_ai_name, "status": "learning_embedded", "directive_key": key}

    if sync.action in ("register_skill", "patch_skill"):
        skill = WorkerSkill(
            **{
                **sync.payload,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
        )
        await memory_store.upsert_skill(skill)
        return {"peer": sync.peer_ai_name, "status": "skill_saved", "skill_id": skill.skill_id}

    raise HTTPException(status_code=400, detail="Unsupported peer sync action")


# Mount Bridge B (/mcp) onto the same FastAPI server
app.mount("/mcp", mcp_http_app)


if __name__ == "__main__":
    import uvicorn

    port = int(os.getenv("PORT", "8000"))
    uvicorn.run(app, host="0.0.0.0", port=port)
