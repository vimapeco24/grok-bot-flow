"""Grok Bot Flow: pipeline de 4 gates + exit guard + paper wallet.
Modo por defecto: SIMULADO (feed aleatorio, wallet de papel). No ejecuta trades reales."""
import json, os, random, threading, time, urllib.request
from collections import deque
try:
    from feed_live import refresh_metrics, mint_has_authorities, LiveFeed
except ImportError:
    LIVE_ERR = True

START_EQUITY = float(os.getenv("START_EQUITY", 109))
POSITION_PCT = 0.25      # fracción del equity por trade
STOP_LOSS = -0.04
TP_LADDER = [0.5, 1.5, 3.0]   # TP1, TP2, TP3 (+50%, +150%, +300%)
GATES = ["Rug", "Bundle", "Whales", "Heat"]
LIVE = os.getenv("FEED", "live") == "live"
WINDOW = int(os.getenv("WINDOW", 20))  # segundos de observación antes de evaluar (live)
SLIP = 0.01
MAX_DAILY_LOSS = float(os.getenv('MAX_DAILY_LOSS', 0.15))  # pausa compras si el equity cae 15% en el día
TRADES_CSV = 'trades.csv'
XAI_API_KEY = os.getenv("XAI_API_KEY")  # opcional: Grok como filtro final


def new_coin(i):
    name = random.choice(["BLIZZD","PUNCH","TODDY","CIDER","MATCHA","AVALAN","SKIER","YETI","SUMMIT","SNOWY","FROST","PEAK"]) + str(i % 100)
    good = random.random() < 0.12
    return {
        "id": i, "sym": "$" + name, "age": random.randint(1, 5), "mcap": random.randint(20000, 200000),
        "freeze_auth": random.random() < 0.45 and not good,
        "lp_locked": 100 if good else random.choice([0, 20, 60, 98, 100]),
        "snipers": random.uniform(2, 12) if good else random.uniform(2, 45),
        "top10": random.uniform(15, 35) if good else random.uniform(15, 85),
        "smart": random.randint(4, 12) if good else random.choice([0, 0, 1, 2, 3, 5]),
        "vol_x": random.uniform(3.2, 8) if good else random.uniform(0.5, 4),
        "follow": good or random.random() < 0.3,
        "status": "SCANNING", "gate": 0, "killed_by": None, "reason": "",
        "drift": random.uniform(0.02, 0.12) if good else random.uniform(-0.1, 0.03),
    }


def check_gate(c, g):
    """Devuelve (ok, motivo)."""
    if g == 0:
        if c["freeze_auth"]: return False, "freeze auth on"
        if c["lp_locked"] < 95: return False, f"LP {c['lp_locked']}% locked"
        return True, f"LP {c['lp_locked']}% locked"
    if g == 1:
        if c["snipers"] >= 20: return False, f"snipers {c['snipers']:.0f}%"
        if c["top10"] > 60: return False, f"top 10 own {c['top10']:.0f}%"
        return True, f"snipers {c['snipers']:.0f}%"
    if g == 2:
        if c["smart"] < c.get("smart_min", 3): return False, f"{c['smart']} smart/buyers (min {c.get('smart_min', 3)})"
        return True, f"{c['smart']} smart in"
    if g == 3:
        if c["vol_x"] < 3 or not c["follow"]: return False, "no follow-through"
        return True, f"vol x{c['vol_x']:.1f}"


def grok_veto(c):
    """Pregunta a Grok (xAI) si compra. Sin API key -> aprueba."""
    if not XAI_API_KEY: return True
    try:
        body = json.dumps({"model": os.getenv("XAI_MODEL", "grok-3-mini"), "messages": [
            {"role": "system", "content": "Eres un analista de memecoins. Responde solo BUY o SKIP."},
            {"role": "user", "content": json.dumps({k: c[k] for k in ("sym","mcap","lp_locked","snipers","top10","smart","vol_x")})}]}).encode()
        req = urllib.request.Request("https://api.x.ai/v1/chat/completions", body,
              {"Content-Type": "application/json", "Authorization": f"Bearer {XAI_API_KEY}"})
        out = json.load(urllib.request.urlopen(req, timeout=10))
        return "BUY" in out["choices"][0]["message"]["content"].upper()
    except Exception:
        return False  # ante error, no comprar


class Bot:
    def __init__(self):
        self.lock = threading.Lock()
        self.cash = START_EQUITY
        self.coins = deque(maxlen=300 if LIVE else 12)
        self.feed = None; self.alerted = set()
        self.positions = []
        self.log = deque(maxlen=40)
        self.equity_hist = deque(maxlen=400)
        self.gate_stats = [{"killed": 0, "seen": 0} for _ in GATES]
        self.scanned = 0; self.bought = 0; self.wins = 0; self.losses = 0; self.closed = 0
        self.t0 = time.time(); self.n = 0
        self.pnls = []; self.peak = START_EQUITY; self.max_dd = 0.0; self.day_start = START_EQUITY; self.day = time.strftime('%Y-%m-%d')
        if not os.path.exists(TRADES_CSV):
            open(TRADES_CSV, 'w').write('time,sym,size,pnl_pct,pnl_usd,reason\n')

    def equity(self):
        return self.cash + sum(p["size"] * p["price"] / p["entry"] for p in self.positions)

    def _log(self, kind, msg):
        self.log.appendleft({"t": time.strftime("%H:%M:%S"), "kind": kind, "msg": msg})

    def tick(self):
        with self.lock:
            self.n += 1
            if not LIVE and self.n % 2 == 0:
                self.coins.appendleft(new_coin(self.scanned)); self.scanned += 1
            for c in list(self.coins):                 # avanzar pipeline
                if c["status"] != "SCANNING": continue
                if LIVE:
                    if time.time() - c["created"] < WINDOW: continue
                    refresh_metrics(c)
                    if c["gate"] == 0 and mint_has_authorities(c["mint"]): c["freeze_auth"] = True
                g = c["gate"]; self.gate_stats[g]["seen"] += 1
                ok, why = check_gate(c, g)
                if not ok:
                    c.update(status="KILLED", killed_by=g + 1, reason=why)
                    self.gate_stats[g]["killed"] += 1
                    self._log("kill", f"kill {c['sym']} · G{g+1} {why}")
                elif g == 3:
                    if self.halted():
                        c.update(status='KILLED', killed_by=5, reason='daily loss limit')
                    elif grok_veto(c) and self.cash > 1:
                        self._buy(c)
                    else:
                        c.update(status="KILLED", killed_by=5, reason="grok veto/no cash")
                else:
                    c["gate"] += 1
            for p in list(self.positions):             # exit guard
                if LIVE: p["price"] = (p["coin"]["mcap"] / p["mc0"]) * (1 - SLIP)
                else: p["price"] *= 1 + p["drift"] * 0.2 + random.gauss(0, 0.03)
                pnl = p["price"] / p["entry"] - 1
                if pnl <= STOP_LOSS: self._close(p, "retro stop loss")
                else:
                    for i, tp in enumerate(TP_LADDER):
                        if pnl >= tp and p["tp"] <= i:
                            p["tp"] = i + 1
                            if i == 2: self._close(p, "take profit TP3"); break
            if LIVE and self.feed and self.n % 20 == 0: self.feed.prune({p["coin"]["mint"] for p in self.positions})
            self.equity_hist.append(round(self.equity(), 2))
            if self.n % 20 == 0: self.check_alerts()

    def _buy(self, c):
        size = min(self.cash, self.equity() * POSITION_PCT)
        self.cash -= size
        self.positions.append({"sym": c["sym"], "entry": 1.0, "price": 1.0, "size": size, "tp": 0,
                               "drift": c["drift"], "t": time.time(), "coin": c, "mc0": c.get("mcap", 1) or 1})
        if LIVE: self.positions[-1]["price"] = 1 - SLIP
        c.update(status="BOUGHT"); self.bought += 1
        self._log("buy", f"BUY {c['sym']} · cleared 4/4 gates")

    def _close(self, p, why):
        val = p["size"] * p["price"] / p["entry"]
        self.cash += val; self.positions.remove(p); self.closed += 1
        if val >= p["size"]: self.wins += 1
        else: self.losses += 1
        self._log("sell", f"{why} {p['sym']} {p['price']/p['entry']-1:+.0%}")
        pct = p["price"] / p["entry"] - 1
        self.pnls.append(pct)
        with open(TRADES_CSV, "a") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')},{p['sym']},{p['size']:.2f},{pct:.4f},{val-p['size']:.2f},{why}\n")
        eq = self.equity(); self.peak = max(self.peak, eq); self.max_dd = max(self.max_dd, 1 - eq / self.peak)

    def halted(self):
        today = time.strftime('%Y-%m-%d')
        if today != self.day: self.day, self.day_start = today, self.equity()
        return self.equity() < self.day_start * (1 - MAX_DAILY_LOSS)

    def readiness(self):
        n = len(self.pnls)
        if not n: return {"trades": 0, "win_rate": 0, "expectancy": 0, "max_dd": 0, "ready": False, "need": 200}
        w = [p for p in self.pnls if p > 0]; l = [p for p in self.pnls if p <= 0]
        exp = sum(self.pnls) / n
        return {"trades": n, "win_rate": round(len(w) / n * 100), "expectancy": round(exp * 100, 2),
                "max_dd": round(self.max_dd * 100, 1), "need": 200,
                "ready": LIVE and n >= 200 and exp > 0.02 and self.max_dd < 0.30}

    def guide(self):
        r = self.readiness(); n = r["trades"]
        has_w = os.path.exists("smart_wallets.txt") and any(l.strip() and not l.startswith("#") for l in open("smart_wallets.txt"))
        steps = [
            ("Bot corriendo en papel " + ("con datos reales" if LIVE else "con datos SIMULADOS (no valen)"), LIVE),
            ("Agregar wallets smart a smart_wallets.txt (opcional, mejora el gate Whales)", has_w),
            (f"Juntar 200 trades de papel ({n}/200). Solo espera, no hagas nada", n >= 200),
            ("Resultado bueno: expectativa > +2% por trade y drawdown < 30%", r["ready"]),
            ("Solo entonces: pedirme implementar dinero real con $20-50", False),
        ]
        cur = next((i for i, (_, d) in enumerate(steps) if not d), len(steps) - 1)
        if n >= 200 and not r["ready"]:
            msg = "200 trades listos y NO hay ventaja. Recomendacion: no uses dinero real."
        elif n < 200:
            msg = "Tu unica tarea: dejar el bot encendido. No depositar nada todavia."
        else:
            msg = "Hay ventaja en papel. Puedes pedir la version con dinero real, con monto minimo."
        if not LIVE:
            msg = "MODO SIMULADO: todos estos numeros son inventados por el programa. No significan ganancias. No deposites nada."
        if LIVE and self.feed and self.feed.error:
            msg = "FEED INCOMPLETO: " + self.feed.error + ". Sin trades, los gates 2-4 y los precios no funcionan. Ver README."
        return {"steps": [{"text": t, "done": d} for t, d in steps], "current": cur, "msg": msg}

    def notify(self, text):
        try:
            import subprocess
            subprocess.Popen(["osascript", "-e", f'display notification "{text}" with title "Grok Bot Flow"'])
        except Exception: pass

    def check_alerts(self):
        r = self.readiness()
        marks = [(1, "Primer trade de papel cerrado"), (50, "50 trades. Sigue esperando, no deposites"),
                 (100, "100 trades. Mitad del camino"), (200, "200 trades. Revisa el dashboard: resultado final")]
        for k, m in marks:
            if r["trades"] >= k and k not in self.alerted: self.alerted.add(k); self.notify(m)
        if r["ready"] and "ready" not in self.alerted: self.alerted.add("ready"); self.notify("Hay ventaja en papel. Vuelve a hablar conmigo antes de depositar")
        if self.halted() and "halt" not in self.alerted: self.alerted.add("halt"); self.notify("Limite de perdida diaria alcanzado: compras pausadas")

    def add_live_coin(self, c):
        with self.lock:
            self.coins.appendleft(c); self.scanned += 1

    def state(self):
        with self.lock:
            eq = self.equity()
            return {"equity": round(eq, 2), "start": START_EQUITY, "mult": round(eq / START_EQUITY, 2),
                    "hist": list(self.equity_hist), "scanned": self.scanned, "bought": self.bought,
                    "wins": self.wins, "losses": self.losses, "uptime": int(time.time() - self.t0),
                    "gates": [{"name": n, **s} for n, s in zip(GATES, self.gate_stats)],
                    "coins": [{k: c.get(k) for k in ("sym","status","killed_by","reason")} for c in list(self.coins)[:8]],
                    "positions": [{"sym": p["sym"], "pnl": round(p["price"]/p["entry"]-1, 4), "tp": p["tp"],
                                   "size": round(p["size"], 2)} for p in self.positions],
                    "log": list(self.log)[:15], "ready": self.readiness(), "guide": self.guide(), "grok": bool(XAI_API_KEY), "mode": "PAPER · " + ("LIVE FEED" if LIVE else "SIM")}

    def run(self):
        if LIVE: self.feed = LiveFeed(self)
        while True:
            self.tick(); time.sleep(0.5)
