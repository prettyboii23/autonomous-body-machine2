/**
 * Cloudflare Worker Free Cron Keepalive (100,000 req/day free, no credit card)
 * Deploy in Cloudflare Dashboard -> Workers & Pages -> Create Worker.
 * Add Cron Trigger: */10 * * * * (every 10 minutes)
 * Add Environment Variable: DUAL_BRIDGE_URL = https://your-service.onrender.com
 */

export default {
  async scheduled(event, env, ctx) {
    const baseUrl = (env.DUAL_BRIDGE_URL || "").replace(/\/$/, "");
    if (!baseUrl) {
      console.error("DUAL_BRIDGE_URL is not configured.");
      return;
    }
    const resp = await fetch(`${baseUrl}/health`, {
      method: "GET",
      headers: { "User-Agent": "AutonomousBody-Keepalive/2026" },
    });
    console.log(`Keepalive ping ${baseUrl}/health -> HTTP ${resp.status}`);
  },

  async fetch(request, env) {
    const baseUrl = (env.DUAL_BRIDGE_URL || "").replace(/\/$/, "");
    if (!baseUrl) {
      return new Response("Set DUAL_BRIDGE_URL in Worker Variables.", { status: 500 });
    }
    const resp = await fetch(`${baseUrl}/health`);
    const body = await resp.text();
    return new Response(body, {
      status: resp.status,
      headers: { "content-type": "application/json" },
    });
  },
};
