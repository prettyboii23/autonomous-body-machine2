"""End-to-end smoke test verifying Brain, Heart, Workers, Lil Bots, and Dual Bridge."""

import asyncio
import os
import tempfile

os.environ.setdefault("DUAL_BRIDGE_API_KEY", "test_bridge_secret_2026_verify_only")
os.environ.setdefault("HEART_INTERVAL_SEC", "1")

import autonomous_body_machine as abm


async def run_smoke_tests() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = os.path.join(tmp, "test_body.db")
        store = abm.BodyMemoryStore(db_path=db_path)
        await store.init()

        # 1. Verify seeded skills
        skills = await store.list_skills()
        assert len(skills) == 4, f"Expected 4 seeded skills, got {len(skills)}"

        # 2. Verify Brain + Hops & Learn embedding
        brain = abm.BrainCortex(store)
        sample_result = abm.WorkerResult(
            mission_id="msn_smoke_01",
            worker_type="hop_navigator",
            skill_id="hop_navigator_3hop",
            success=True,
            latency_ms=42,
            summary="Smoke hop test succeeded",
            hops=[
                abm.HopNode(
                    hop_depth=1,
                    source="https://example.com",
                    discovered_target="https://example.com/next",
                    signal_score=0.88,
                    extracted_insight="High-signal outbound link discovered.",
                )
            ],
        )
        await store.log_run(sample_result)
        directive = await brain.embed_hops_into_body(sample_result)
        assert directive, "Brain failed to embed hop learning"
        directives = await store.get_recent_directives(limit=5)
        assert len(directives) >= 1, "Directive was not persisted to SQLite"

        # 3. Verify WorkerPool synthesizer + HeartPulse loop
        workers = abm.WorkerPool(store, brain)
        lil_bots = abm.MicroOptimizerBots(store, brain)
        heart = abm.HeartPulse(store, workers, lil_bots)
        heart.interval_sec = 1

        await heart.start()
        await heart.enqueue(
            abm.MissionRequest(
                worker_type="synthesizer",
                target="internal://memory",
                objective="Synthesize smoke test learnings",
            )
        )
        await asyncio.sleep(2.2)
        await heart.stop()
        assert heart.status.beats >= 2, f"Heart did not beat as expected: {heart.status.beats}"

        # 4. Verify Lil Bots optimize a degraded skill
        scout = await store.get_skill("playwright_scout")
        degraded = scout.model_copy(update={"success_rate": 0.5, "total_runs": 4})
        await store.upsert_skill(degraded)
        upgrades = await lil_bots.run_optimization_cycle()
        assert any("playwright_scout_core" in u for u in upgrades), f"Lil Bot missed degraded skill: {upgrades}"

        # 5. Verify SHA-256 BridgeAuthGuard
        guard = abm.BridgeAuthGuard()
        assert guard.verify("test_bridge_secret_2026_verify_only") is True
        assert guard.verify("wrong_key") is False

        await store.close()
        print("ALL_SMOKE_TESTS_PASSED", {
            "seeded_skills": len(skills),
            "heart_beats": heart.status.beats,
            "directives_embedded": len(directives),
            "lil_bot_upgrades": upgrades,
        })


if __name__ == "__main__":
    asyncio.run(run_smoke_tests())
