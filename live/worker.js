/* 관심종목 실시간 현재가 중계 (Cloudflare Worker)
 *
 * 웹페이지 → 이 Worker → (열려 있는 연결) → 집의 맥 → 한국투자증권 Open API
 *  - 한국투자증권이 해외 서버의 접속에 답하지 않아(2026-12), 시세는 맥이 받고 여기서는 전달만 합니다.
 *  - 한투 앱키·시크릿은 이 Worker 의 비밀값(KIS_APPKEY, KIS_APPSECRET)에 있고, 열쇠를 확인한 맥에만 요청과 함께 보냅니다. 웹페이지로는 나가지 않습니다.
 *  - 웹페이지는 X-Relay-Token(RELAY_TOKEN), 맥은 Authorization(AGENT_TOKEN) 열쇠가 맞아야 합니다.
 */
import { DurableObject } from "cloudflare:workers";

const ALLOWED = ["https://shield777.github.io", "http://127.0.0.1:8765", "http://localhost:8765"];
const CACHE_MS = 1000, WAIT_MS = 12000;
let memo = { key: "", at: 0, body: null };

export default {
  async fetch(req, env) {
    const origin = req.headers.get("Origin") || "";
    const cors = {
      "Access-Control-Allow-Origin": ALLOWED.includes(origin) ? origin : ALLOWED[0],
      "Access-Control-Allow-Headers": "X-Relay-Token",
      "Access-Control-Allow-Methods": "GET, OPTIONS",
      "Access-Control-Max-Age": "86400",
      "Vary": "Origin",
    };
    const json = (obj, status = 200) => new Response(JSON.stringify(obj), {
      status, headers: { ...cors, "content-type": "application/json; charset=utf-8", "cache-control": "no-store" } });
    if (req.method === "OPTIONS") return new Response(null, { status: 204, headers: cors });
    const url = new URL(req.url);
    const relay = () => env.RELAY.get(env.RELAY.idFromName("main"), { locationHint: "apac" });
    if (url.pathname === "/") return json({ ok: true, service: "stock-live", via: "mac" });
    if (url.pathname === "/agent") {
      if (!env.AGENT_TOKEN || req.headers.get("Authorization") !== "Bearer " + env.AGENT_TOKEN) return json({ error: "unauthorized" }, 401);
      if (req.headers.get("Upgrade") !== "websocket") return json({ error: "websocket required" }, 426);
      return relay().fetch(req);
    }
    if (url.pathname !== "/prices") return json({ error: "not found" }, 404);
    if (!env.RELAY_TOKEN || req.headers.get("X-Relay-Token") !== env.RELAY_TOKEN) return json({ error: "unauthorized" }, 401);
    const codes = [...new Set((url.searchParams.get("codes") || "").split(",").map(s => s.trim()).filter(s => /^[0-9A-Z]{6}$/.test(s)))].slice(0, 30);
    if (!codes.length) return json({ error: "codes required" }, 400);
    const key = codes.join(",");
    if (memo.key === key && Date.now() - memo.at < CACHE_MS) return json(memo.body);
    try {
      const r = await relay().prices(codes);
      if (r.error) return json({ error: r.error }, 502);
      const body = { at: r.at, items: r.items };
      memo = { key, at: Date.now(), body };
      return json(body);
    } catch (e) {
      return json({ error: String((e && e.message) || e) }, 502);
    }
  },
};

/* 맥과의 연결을 붙잡고 있는 곳. 앱이 시세를 물을 때만 맥에 요청을 보냄 */
export class Relay extends DurableObject {
  constructor(ctx, env) { super(ctx, env); this.wait = new Map(); }

  mac() {
    return this.ctx.getWebSockets("mac").filter(w => w.readyState === 1)
      .sort((a, b) => b.deserializeAttachment() - a.deserializeAttachment())[0];
  }

  async fetch() {
    for (const w of this.ctx.getWebSockets("mac")) { try { w.close(1012, "replaced"); } catch {} }
    const [client, server] = Object.values(new WebSocketPair());
    this.ctx.acceptWebSocket(server, ["mac"]);
    server.serializeAttachment(Date.now());
    return new Response(null, { status: 101, webSocket: client });
  }

  async prices(codes) {
    const w = this.mac();
    if (!w) return { error: "맥이 연결되어 있지 않습니다" };
    const id = crypto.randomUUID();
    return await new Promise(done => {
      const timer = setTimeout(() => { this.wait.delete(id); done({ error: "맥이 답하지 않습니다" }); }, WAIT_MS);
      this.wait.set(id, r => { clearTimeout(timer); this.wait.delete(id); done(r); });
      w.send(JSON.stringify({ id, codes, appkey: this.env.KIS_APPKEY, appsecret: this.env.KIS_APPSECRET }));
    });
  }

  webSocketMessage(ws, msg) {
    let r = null;
    try { r = JSON.parse(msg); } catch { return; }
    const f = this.wait.get(r && r.id);
    if (f) f(r.error ? { error: String(r.error) } : { at: r.at, items: r.items || {} });
  }
  webSocketClose(ws) { try { ws.close(); } catch {} }
  webSocketError() {}
}
