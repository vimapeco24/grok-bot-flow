# Grok Bot Flow
Pipeline: Incoming coins -> 4 gates (Rug, Bundle, Whales, Heat) -> Buy -> Exit guard (stop -4%, TP1/TP2/TP3).
Modo PAPER: feed simulado y wallet de papel. No mueve dinero real.

    python3 server.py        # http://127.0.0.1:8000
    export XAI_API_KEY=...   # opcional: Grok decide BUY/SKIP tras pasar los gates

Para operar real hay que reemplazar `new_coin` por un feed real (pump.fun/Helius) y `_buy/_close` por swaps (Jupiter). Hazlo solo tras probar en paper.

## Feed real (solo lectura, trades en papel)

    python3 -m venv .venv && .venv/bin/pip install websockets   # una vez
    FEED=live .venv/bin/python server.py

- Fuente: PumpPortal (websocket) para tokens nuevos y trades.
- Rug: verifica con RPC (`RPC_URL`, por defecto el público de Solana) que el mint no tenga mint/freeze authority.
- Bundle: % del supply en manos de compradores de los primeros 3 s, y top 10 holders.
- Whales: compradores que estén en `smart_wallets.txt` (agrega tus wallets; vacío = el gate mata todo).
- Heat: volumen de los últimos 10 s vs. el promedio previo, con más compras que ventas.
- `WINDOW=20` segundos de observación antes de evaluar cada moneda. Slippage de papel: 1%.

## Limitación del feed live
PumpPortal solo entrega trades por token (subscribeTokenTrade) con una API key financiada con 0.02 SOL (~$3).
Sin eso solo llegan los eventos de creación y los gates Bundle/Whales/Heat no tienen datos.
Alternativas: pagar esa API key, o usar RPC/websocket de Helius (plan gratis) leyendo el programa de pump.fun (requiere desarrollo extra).

Para trades reales: define la variable de entorno PUMPPORTAL_API_KEY (en Render: Environment). No la pongas en el codigo.
