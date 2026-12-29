"""Feed real de pump.fun vía PumpPortal (solo lectura). Rellena los campos que usan los gates."""
import asyncio, json, os, threading, time, urllib.request
import websockets

SUPPLY = 1_000_000_000
RPC_URL = os.getenv("RPC_URL", "https://api.mainnet-beta.solana.com")
PP_KEY = os.getenv("PUMPPORTAL_API_KEY")  # nunca imprimir ni versionar
WS_URL = "wss://pumpportal.fun/api/data" + (f"?api-key={PP_KEY}" if PP_KEY else "")
SMART = set()
if os.path.exists("smart_wallets.txt"):
    SMART = {l.strip() for l in open("smart_wallets.txt") if l.strip() and not l.startswith("#")}


class LiveFeed:
    def __init__(self, bot):
        self.bot = bot; self.error = None; self.coins = {}; self.loop = None; self.ws = None
        threading.Thread(target=lambda: asyncio.run(self._run()), daemon=True).start()

    async def _run(self):
        self.loop = asyncio.get_running_loop()
        while True:
            try:
                async with websockets.connect(WS_URL, ping_interval=20) as ws:
                    self.ws = ws
                    await ws.send(json.dumps({"method": "subscribeNewToken"}))
                    for m in list(self.coins): await ws.send(json.dumps({"method": "subscribeTokenTrade", "keys": [m]}))
                    async for raw in ws: self._on(json.loads(raw))
            except Exception:
                self.ws = None; await asyncio.sleep(3)

    def _sub(self, method, mint):
        if self.ws and self.loop:
            asyncio.run_coroutine_threadsafe(self.ws.send(json.dumps({"method": method, "keys": [mint]})), self.loop)

    def _on(self, m):
        if "message" in m and "API key" in str(m["message"]): self.error = "PumpPortal rechazo los trades: falta PUMPPORTAL_API_KEY o no tiene 0.02 SOL" if not PP_KEY else "PumpPortal rechazo la API key (revisa que tenga 0.02 SOL)"
        tx, mint = m.get("txType"), m.get("mint")
        if not mint: return
        now = time.time()
        if tx == "create":
            c = {"id": mint, "mint": mint, "sym": "$" + str(m.get("symbol", "?"))[:10], "created": now,
                 "mcap": m.get("marketCapSol", 0), "pool": m.get("pool"), "dev": m.get("traderPublicKey"),
                 "bal": {m.get("traderPublicKey"): m.get("initialBuy", 0)}, "snip": set(), "trades": [],
                 "status": "SCANNING", "gate": 0, "killed_by": None, "reason": "", "live": True,
                 "age": 0, "freeze_auth": False, "lp_locked": 100 if m.get("pool") == "pump" else 0,
                 "snipers": 0, "top10": 0, "smart": 0, "vol_x": 0, "follow": False, "drift": 0}
            self.coins[mint] = c; self._sub("subscribeTokenTrade", mint); self.bot.add_live_coin(c)
        elif tx in ("buy", "sell") and mint in self.coins:
            c = self.coins[mint]; w = m.get("traderPublicKey"); sol = m.get("solAmount", 0)
            c["mcap"] = m.get("marketCapSol", c["mcap"])
            c["bal"][w] = m.get("newTokenBalance", c["bal"].get(w, 0))
            c["trades"].append((now, tx, sol, w))
            if tx == "buy" and now - c["created"] <= 3 and w != c["dev"]: c["snip"].add(w)

    def prune(self, keep):
        for mint, c in list(self.coins.items()):
            if time.time() - c["created"] > 900 and mint not in keep:
                self._sub("unsubscribeTokenTrade", mint); del self.coins[mint]


def refresh_metrics(c):
    now = time.time(); c["age"] = int(now - c["created"])
    bal = sorted((v for k, v in c["bal"].items() if v), reverse=True)
    c["top10"] = sum(bal[:10]) / SUPPLY * 100
    c["snipers"] = sum(c["bal"].get(w, 0) for w in c["snip"]) / SUPPLY * 100
    buyers = {t[3] for t in c["trades"] if t[1] == "buy"}
    if SMART:
        c["smart"] = len(buyers & SMART); c["smart_min"] = 3
    else:  # sin wallets smart: usa compradores distintos como sustituto
        c["smart"] = len(buyers - {c["dev"]}); c["smart_min"] = 5
    recent = [t for t in c["trades"] if now - t[0] <= 10]
    older = [t for t in c["trades"] if t[0] < now - 10]
    rv = sum(t[2] for t in recent)
    ov = (sum(t[2] for t in older) / max((now - c["created"] - 10) / 10, 1)) if older else 0.01
    c["vol_x"] = rv / max(ov, 0.01)
    rb = sum(t[2] for t in recent if t[1] == "buy"); rs = sum(t[2] for t in recent if t[1] == "sell")
    c["follow"] = rb > rs and len({t[3] for t in recent if t[1] == "buy"}) >= 3


def mint_has_authorities(mint):
    """True si el mint aún tiene mint/freeze authority. Ante error de RPC devuelve True (no comprar)."""
    try:
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "getAccountInfo",
                           "params": [mint, {"encoding": "jsonParsed"}]}).encode()
        req = urllib.request.Request(RPC_URL, body, {"Content-Type": "application/json"})
        info = json.load(urllib.request.urlopen(req, timeout=5))["result"]["value"]["data"]["parsed"]["info"]
        return bool(info.get("freezeAuthority") or info.get("mintAuthority"))
    except Exception:
        return True
