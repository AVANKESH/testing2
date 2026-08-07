# QuantDesk — Product Requirements & Progress

## Original Problem Statement
Build QuantDesk: a desktop-class, multi-panel web trading terminal (TradingView/Bookmap-inspired)
for crypto derivatives, broker-agnostic with **Delta Exchange** as the first adapter. Engineered to
enterprise standards (auth + MFA, encrypted credential vault, pre-trade risk engine, L2 depth,
order/execution engine, audit log). Full 9-phase blueprint provided; this repo delivers a working MVP
slice on the React + FastAPI + MongoDB stack.

## User Choices (from kickoff)
- MVP: lightweight JWT auth + terminal dashboard together.
- Market data: real Delta Exchange public API, with simulated fallback.
- Execution: paper trading now; live Delta order placement wired for when user adds testnet keys.
- Auth: JWT email/password + optional TOTP MFA (Google login deferred).
- Vault: app-level AES-256-GCM encryption with env key (KMS stand-in) — approved.

## Architecture
- **Backend** (`/app/backend`): FastAPI, modular — `security.py` (bcrypt, JWT, AES-256-GCM vault, pyotp),
  `delta.py` (Delta public REST + HMAC-signed private + simulation fallback), `deps.py` (auth dependency,
  serializer), `audit.py` (hash-chained log), route modules: `auth_routes`, `vault_routes`,
  `market_routes`, `trading_routes`. Mongo via motor.
- **Frontend** (`/app/frontend`): React 19, Chivo + JetBrains Mono, Tailwind dark "Performance Pro"
  theme, lightweight-charts candles, Phosphor icons, sonner toasts, shadcn/ui. AuthContext + polling.
- **DB collections**: users, risk_profiles, balances, orders, fills, positions, api_credentials,
  audit_logs, login_attempts.

## Implemented (2026-08-07)
### Iteration 1 — Auth + Terminal MVP
- Auth: register/login/me/logout/refresh, bcrypt, JWT access+refresh httpOnly cookies, brute-force lockout, seeded owner. Self-registered users = role `trader` + $100k paper USD.
- MFA (TOTP): setup/enable/disable; login returns `{mfa_required}`; gates live trading.
- Credential Vault: add/list/test/revoke Delta keys, AES-256-GCM at rest, secrets never returned.
- Market data (REST): products, ticker, L2 orderbook, trades, candles — real Delta w/ sim fallback.
- Paper trading: market/limit, idempotency (409), position+P&L engine, reduce-only close.
- Risk engine: pre-trade gate + kill-switch, versioned & audited. Hash-chained audit log.
- Terminal UI: watchlist, chart, L2 book, tape, order ticket, positions/orders, dialogs.
- Verified: 16/16 backend + all frontend E2E PASS.

### Iteration 2 — Phase 1 (Advanced Orders) + Phase 2 (WebSocket Streaming)
- **Redis** provisioned (supervisor `redis` program) as pub/sub fanout backbone + `REDIS_URL`.
- **Broker adapter interface** (`brokers.py`): `BrokerAdapter` ABC + `DeltaAdapter` + registry — future venues (Binance/Bybit/OKX/Kite/Dhan) plug in without touching app/domain layers.
- **WebSocket streaming** (`market_hub.py` + `ws_gateway.py`): cookie-authed `/api/ws`; single upstream producer per symbol fanned out via Redis pub/sub (in-process fallback); pushes ticker/orderbook/trades + computes **CVD**, **order-book imbalance**; exposes **mark/index price, OI, funding rate**. Confirmed over public wss ingress.
- **Advanced orders** (`engine.py` + `trading_routes.py`): market, limit, stop_market, stop_limit, trailing_stop, OCO; **Bracket (SL+TP)** with HELD→WORKING child activation on entry fill; **OCO cancel-on-fill**; **trailing stop** with anchor tracking; background trigger engine loop (~0.6s).
- **Scale in/out / partial close** (`/positions/{symbol}/close?fraction=`), **Auto-SL** on entry (risk flag), **Position-size calculator** (`/trading/calc`), extra risk fields (daily profit target, max drawdown).
- **Frontend**: WS `MarketStream` context (external store, `useMarketData`/`useMarketMany`); panels stream live; advanced order ticket (type select, bracket toggle, one-click + confirm flow); header order-flow stats; scale-out buttons; Calculator dialog; auto-SL in Risk dialog.
- Verified: 28/28 backend + 23/23 frontend E2E PASS, no bugs.

### Iteration 4 — Phase 5 (remaining orders) + Phase 6.5 (Interactive Chart Trading)
- **Order types completed**: post-only (rejects if it would cross), IOC & FOK (never rest), plus existing market/limit/stop/stop-limit/trailing/bracket/OCO/reduce-only/partial/scale.
- **Smart validation** (fat-finger guard): blocks wrong-direction entry stops, prices >3x/<1/3 of mark, invalid bracket TP/SL placement, and bad reduce-only orders (`_smart_validate`).
- **Order lifecycle**: PATCH `/orders/{id}` modify (price/trigger/qty), `/orders/cancel-all`, `/positions/{symbol}/reverse`. Atomic fill-claim in `engine.fill_order` prevents double-fill races.
- **Interactive Chart Trading** (`PriceChart.jsx`): left-click price pick + preview line; live **position line** (side/qty/uPnL) and **order lines** (limit/stop/TP/SL colored); **drag-to-modify** order lines → PATCH; **right-click context menu** (buy/sell market, close 25/50/75/100%, reverse, cancel-all, set-price); **floating toolbar** (qty, BUY/SELL market, FLAT, REV, CXL, 1-click); picked prices rounded.
- **Order ticket**: TIF (GTC/IOC/FOK) buttons + Post-Only switch.
- Verified: 19/19 backend + full frontend E2E PASS, no bugs.

## Remaining backlog (from user's 9-phase roadmap)
- **P1**: real-time WebSocket fanout (Redis Pub/Sub) instead of polling; live Delta order/position sync
  + reconciliation job; Decimal128 for money; resting limit-order fill engine (background).
- **P1**: dockable/resizable panels + persisted workspaces; drawing tools; 30+ indicators in web workers.
- **P2**: DOM/footprint/volume-profile/CVD; strategy automation + backtesting; alerts (Telegram/email);
  trade journal + analytics; RBAC roles beyond owner/trader; refresh-token rotation w/ reuse detection.
- **P2**: Indian broker adapters (Kite/Dhan/Fyers) behind BrokerAdapter contract; mobile companion.

## Notes / Mocks
- Market data uses a SIMULATED generator ONLY when Delta public API is unreachable (response `source` field).
- LIVE broker order placement is real code but UNTESTED (no user API keys); requires an active vault key + MFA.
- Vault encryption uses an env master key as a KMS stand-in (no cloud KMS in this environment).

## Test Credentials
- Owner: `owner@quantdesk.io` / `QuantDesk!2026` (see `/app/memory/test_credentials.md`).

### Iteration 6 & 7 — Phase 6 Professional Charting COMPLETE (2026-06)
- **Fixed drawings stale closure** (`PriceChart.jsx`): `onChartClick` was bound once at mount via `chart.subscribeClick` and read `drawMode` from a stale closure (always null). Fixed with `drawModeRef` read inside the handler. Trend branch had a second-order bug (ref nulled before setState updater ran) — snapshot `pendingRef.current` into locals `p1/p2` before nulling.
- **Fixed symbol-search race** (`PriceChart.jsx`): products now fetched once via `useEffect` keyed on `[!!search, search?.list]`; `doSearch` uses functional `setSearch`; filtering is client-side. Rapid typing no longer drops/overwrites results.
- **Fixed backend products truncation** (`delta.py get_products`): removed `[:120]` slice that hid major pairs (BTCUSD/ETHUSD/SOL...) from search; now returns full universe (220 symbols) sorted with `_SEED_PRICES` majors first.
- Verified: frontend E2E 100% (iteration_6 + iteration_7) — draw hline/trend/clear, symbol-search→ETHUSD→BTCUSD, one-click BUY/FLAT, drag-modify, indicators, RSI/MACD, timeframes, replay, screenshot, fullscreen. No regressions.

### Security hardening (2026-06) — Auth + Vault + Live-gate verified
- **Fixed CRITICAL brute-force lockout bug** (`auth_routes.py`): Motor reads BSON datetimes tz-naive, so `locked_until > now(utc)` threw TypeError → 500 (lockout was a no-op). Added `_is_locked()` (tz-normalizes on read) → correct 429. Verified [401×5, 429].
- **MFA brute-force gap closed**: wrong-MFA attempts now count toward lockout via shared `_register_failed_attempt()`.
- **No secret leakage**: `serialize()` strips `password_hash` / `mfa_secret_enc` / `mfa_pending_enc`.
- **Vault** (`vault_routes.py` + `security.py`): AES-256-GCM envelope at rest (12-byte nonce), listing masks key & never returns secret, test-connectivity fail-safe returns {ok:false} (no 500), revoke + hash-chained audit — all verified.
- **Paper→Live fail-safes** (`trading_routes.py`): live order with no vault key → 400; key present but MFA off → 403; `_smart_validate` + `_run_risk_checks` (incl. kill-switch) run BEFORE the live branch. Verified 15/15 (iteration_11).
- ⚠️ LIVE broker order placement remains real-but-UNTESTED (no user Delta keys) — MOCK boundary; only fail-safe gates + connectivity-test failure path validated.

### Vault UX — Key rotation + connection health (2026-06)
- **New** `POST /api/vault/keys/{id}/rotate` (`vault_routes.py`): re-encrypts new secret (AES-256-GCM), updates `rotated_at`, resets stale test status, then AUTO re-tests connectivity and stores result; returns masked key + test result (secret never returned).
- **Vault UI** (`Dialogs.jsx`): per-key connection-health badge (Healthy/Failed/Untested), last-tested relative time (`fmtAgo`), rotated-at, permission chips, per-key Re-test button, and inline Rotate form (new key optional + new secret → rotate & auto re-test).
- **Cleaner error surfacing** (`delta.test_connectivity`): normalizes Delta error dict → clean string (e.g. "invalid api key") instead of Python dict-repr.
- Verified: iteration_12 backend+frontend 100% (add/test/rotate/revoke, no secret leakage, health display); message-format fix curl-verified.

### Security Status Strip (2026-06)
- **New** `SecurityStrip.jsx` — slim status bar below the header with 6 live pills: **MFA** (ON/OFF), **KEY** (active count), **CONN** (connection health: Healthy/Failed/Untested/No key), **VERIFIED** (last successful key validation, relative), **MODE** (PAPER/LIVE), **STATUS** (LIVE-READY vs PAPER-ONLY with reasons tooltip).
- Trading **mode state lifted** from `OrderTicket` to `Terminal` (now controlled via `mode`/`onModeChange`) so the strip's MODE pill mirrors the ticket toggle.
- Pills are actionable: MFA→Security dialog; KEY/CONN/VERIFIED→Vault dialog. Strip auto-refreshes (15s poll + `reloadSignal` bump when vault/security dialogs close).
- `liveReady = MFA on && ≥1 verified key`; otherwise PAPER-ONLY with reasons.
- Verified: iteration_13 frontend 100% (all pills, mode lift, dialog refresh, order-flow + live-gate regression clean).

### Vault connection monitoring + auto re-validation (2026-06)
- **Backend** (`vault_routes.py`): `health_check_loop()` background task (every `VAULT_HEALTH_INTERVAL`=300s, started in `server.py` on_startup) re-tests ALL active credentials and persists `last_test_ok/msg/tested_at`. Manual `POST /api/vault/keys/health-check` re-checks the current user's keys on demand. Shared `_run_and_store_test()` helper (also used by `test_key`/`rotate`). Pure metadata updates — paper trading never interrupted.
- **Frontend** (`SecurityStrip.jsx`): connection monitoring — CONN pill now also shows **Stale** (verified key older than 10min); a subtle pulsing **sec-warning** pill (KEY ISSUE / STALE) appears on invalid/stale keys and triggers an on-demand re-check (`api.healthCheckKeys`) on click; clears on revoke.
- Verified: iteration_14 backend+frontend 100% (health-check persists, background loop running, warning appears/clears, on-demand re-check, PAPER order fills while warning shown, no regressions).

### Phase 5 production hardening (2026-06)
- **`OrderIn.tif`/`OrderIn.mode` → `Literal`**: invalid values now 422 at Pydantic (were silently defaulting).
- **`modify_order` qty guard**: rejects shrinking qty below already-filled qty (400 VALIDATION).
- **`GET /orders?status=<STATUS>`**: exact-status filter added (alongside `?status=open`).
- **Fixed fat-finger guard bug** (`modify_order`): guard read a cold `hub.price` (None) and silently skipped; now falls back to `delta.get_ticker` (matches `place_order`). This fixed the pre-existing failing test.
- Reviewer notes verified already-correct (no change): cancel-all cascades bracket children (OPEN includes HELD); `engine.fill_order` already has an atomic WORKING→FILLED claim.
- Verified: **41/41 pytest** (test_phase5_6.py 29 + test_phase5_hardening.py 12) all green.

### Multi-Exchange architecture — Step 1 (2026-06) — Delta migration COMPLETE
- **New `exchanges/` package** (additive, non-breaking):
  - `base.ExchangePlugin` — common venue interface (public data required; private/trading optional; canonical↔native symbol mapping).
  - `unified.py` — canonical data model (ticker/orderbook/trades/candles/products) matching existing API shapes.
  - `manager.ExchangeManager` — single router: adapter routing, token-bucket **rate-limiting**, **retries w/ backoff** (NEVER for order placement), symbol mapping, **error normalization** (`ExchangeError`).
  - `registry.discover()` — **plugin system**: any `ExchangePlugin` subclass dropped in `exchanges/plugins/` is auto-registered. Adding an exchange = one file.
  - `plugins/delta_plugin.py` — Delta migrated into the plugin pattern (wraps existing `delta.py`; public + signed/private; identity symbol map).
- **Rewiring** (behavior-identical): `brokers.py` is now a backward-compatible facade → manager; `market_routes.py`, `trading_routes.py`, `vault_routes.py`, and `market_hub` (via brokers) all route Delta calls through the manager. New `GET /api/market/exchanges` lists venues; market endpoints accept optional `?exchange=` (default delta, unknown → 400).
- **Production hardening applied**: rate-limiter head-of-line-blocking fix (release lock before sleep); `market_routes` validates `exchange` (400 on unknown); `unified.ticker` mark_price `is None` guard; **`OrderIn` side/type case-normalization + validation** (uppercase BUY/MARKET now normalize; invalid → 422).
- **Verified**: iteration_16 (behavior-preserving, frontend smoke 100%) + **73/73 pytest** (migration + phase5 + hardening + vault + auth + risk). No regressions; Delta trading fully intact.
- Pre-existing STALE tests (NOT from this work): `test_phase2.py` (bracket TP-below-entry expects 200 but smart-validation correctly 400s; flaky stop-trigger timing) and `test_media_journal.py` (object-storage env). Superseded by `test_phase5_6.py`.

### Multi-Exchange — remaining roadmap (Step 2+)
- Step 2: **Bybit** plugin (public market data first — tickers/candles/orderbook/trades/funding/OI + WS). Then Binance, KuCoin, HTX, CoinEx, OKX — one plugin each. Private/trading + UI exchange switcher deferred until public data per venue is done. (User: ask approval before starting each phase.)

### Multi-Exchange — Step 2: Bybit PUBLIC data (2026-06) — COMPLETE
- **New `plugins/bybit_plugin.py`** — Bybit V5 public REST (instruments-info / tickers / orderbook / recent-trade / kline) normalized to the unified model; funding_rate + open_interest via tickers; symbol map canonical BTCUSD ↔ native BTCUSDT (linear USDT perps). Public-data-only capabilities (no auth/keys/trading — deferred). Simulated fallback (`source:"bybit-sim"`) on outage/geo-block.
- **Exchange-aware WS hub** (`market_hub.py`): streams keyed `"{exchange}:{symbol}"`, producers route via `manager.<method>(exchange, symbol)`; `price/ensure/release/snapshot` default `exchange="delta"` (all existing Delta callers unchanged). `ws_gateway.py` subscribe accepts optional `exchange` field (default delta).
- **Hardening applied**: hub `release()` now cancels the producer task + cleans state at refcount 0 (fixes idle-REST resource leak, doubled with 2 exchanges); `hub.price` mark_price `is None` guard; **Time & Sales "Invalid Date" fix** — new robust `fmtTime()` (`format.js`) normalizes seconds/ms/microseconds/ISO across all plugins.
- **Verified**: iteration_17 — **99/99 backend** (new `test_bybit_step2.py` 26 + 73 maintained) + frontend smoke 100%, retest_needed false. Post-fix re-run 66/66 (bybit_step2 + migration + phase5) + frontend compile clean.
- **Environment note**: this pod is CloudFront geo-blocked from Bybit, so Bybit returns shape-valid SIMULATED data (`bybit-sim`); real V5 endpoints/normalization would return live data in an allowed region. Delta remains real.
- No frontend exchange switcher yet (Bybit is backend/API-only this step, per plan).

### Multi-Exchange — remaining roadmap
- Step 3: **Binance** plugin (public data), then KuCoin, HTX, CoinEx, OKX — one plugin each. Then UI exchange switcher + per-venue private/trading. (Ask approval before each.)

## Roadmap status
- ✅ Multi-Exchange Step 2 (Bybit public data + exchange-aware WS) — COMPLETE (99/99)
- ✅ Multi-Exchange Step 1 (architecture + Delta migration + hardening) — COMPLETE (73/73)
- ✅ Phase 5 Advanced Orders — COMPLETE, tested & hardened (41/41)
- ✅ Phase 6.5 Interactive Chart Trading — COMPLETE (iteration_9)
- ✅ Phase 6 Professional Charting — COMPLETE
- ⏭️ Phase 7 Professional Risk Management (P1) — NEXT: max daily loss, drawdown protection, position-size calc, exposure limits, real-time risk dashboard.
- Phase 8 Portfolio & Analytics (P1) — auto trade journal, P&L heatmap, expectancy, R-multiple.
- Phase 9 Workspaces (P2), Phase 10 Scanners & Alerts (P2).
- Minor backlog: ✅ FIXED — PUT /api/trading/risk now accepts partial bodies (all `RiskIn` fields optional, merged over prev profile via `DEFAULT_RISK`); kill-switch endpoint hardened for `prev=None`. Verified iteration_8 (backend 100%). Nit: replay speed `<option>` dev-only hydration warning remains.


### Project Re-import / Environment restoration (2026-06)
- Imported `trading1-main.zip` (existing QuantDesk production codebase) into `/app` — additive, no code overwritten. Analyzed full architecture + dependency graph before any change.
- Restored missing env-only config (never committed): generated `JWT_SECRET`, `VAULT_MASTER_KEY` (AES-256, 32-byte hex), wired `EMERGENT_LLM_KEY` for object storage/media, plus `ADMIN_EMAIL/PASSWORD`, `DELTA_BASE_URL`, `VAULT_HEALTH_INTERVAL`. MONGO_URL/DB_NAME/REACT_APP_BACKEND_URL preserved.
- Installed missing runtime deps into the venv: `pyotp`, `qrcode`, `redis` (redis-server binary absent in pod → market_hub uses its in-process pub/sub fallback; single-worker, functionally identical).
- Fixed test infra: added `pytest-asyncio` + `asyncio_mode = strict` (WS async tests never ran before → 3 false failures). `addopts` left untouched.
- **Verified after restoration**: `/api/health` ok, owner seeded, order engine + storage + WS hub started. Auth login/me, `/api/market/exchanges` (delta+bybit), real Delta ticker/orderbook/candles, Bybit sim fallback, live WS streaming, and full terminal UI (chart, DOM ladder, tape/CVD, order entry, security strip) all working. **99/99 backend pytest green** (26 bybit_step2 + 73 maintained).
- Delta = real public data; Bybit = SIMULATED (`bybit-sim`) due to pod CloudFront geo-block; LIVE broker order placement remains real-but-UNTESTED (needs user vault keys + MFA).

## Next roadmap (awaiting user approval before starting — project rule: ask before each new exchange/phase)

### Institutional-grade UI upgrade — MILESTONE 1: Exchange Selector (2026-06) — COMPLETE
- **Frontend-only, additive, zero backend change.** Backend already supported per-exchange REST (`?exchange=`) + WS (composite `exchange:symbol` keys). Trading Engine / Interactive Chart Trading / Vault / Login untouched (requirement met).
- **New `context/ExchangeContext.jsx`**: fetches `/api/market/exchanges`, holds the active venue, and calls `setApiExchange()` so REST calls follow the selector immediately.
- **`lib/api.js`**: market endpoints (products/ticker/orderbook/trades/candles) now append `?exchange=`; added `api.exchanges()`. Module-level `setApiExchange/getApiExchange`. Trading endpoints unchanged (paper engine is exchange-agnostic).
- **`context/MarketStream.jsx`**: store re-keyed by `exchange:symbol`; `useMarketData`/`useMarketMany` read the active exchange and resubscribe on switch; WS ping/pong latency; separate status context (`useWsStatus`) so latency ticks don't re-render data panels. Reconnect resubscribes grouped by exchange.
- **New `components/terminal/ExchangeBar.jsx`** (header): professional exchange dropdown (venues from backend, active-venue + capabilities shown) + live status pills — **WS** (connected + RTT ms), **REST** (`/api/health` latency, green/yellow/red tiers), **DATA** (LIVE vs SIM, seeded instantly from a REST ticker). `PriceChart` candle+product loads are now exchange-aware.
- **Verified**: iteration_18 frontend 100%, no bugs, retest_needed=false. Delta↔Bybit switch updates chart/watchlist/DOM/tape with NO page reload; paper-trade regression (BUY 0.01 → position → close) intact; all nav dialogs open. Delta=real, Bybit=SIM (pod geo-block, expected).

### Multi-Exchange — Step 3: Binance SPOT public data (2026-06) — COMPLETE
- **New `plugins/binance_plugin.py`** — Binance SPOT public REST (`api.binance.com /api/v3/*`: exchangeInfo / ticker/24hr / depth / trades / klines) normalized to the unified model. Symbol map canonical BTCUSD ↔ native BTCUSDT (USDT spot). Trade side from `isBuyerMaker`. Spot has no funding/OI → `funding_rate`/`oi` = None (uniform shape preserved; header shows "—"). Public-data-only caps (no auth/keys/trading — deferred). Simulated fallback (`source="binance-sim"`) on outage/geo-block.
- **Auto-wired**: plugin auto-registers via `registry.discover()`, auto-appears in `/api/market/exchanges` and the frontend Exchange Selector (now 3 venues). WS hub streams `binance:{symbol}` with no hub change. **Zero change to Trading Engine / Unified Model / Exchange Manager** — pure adapter addition.
- **Environment note**: this pod is geo-blocked from Binance (HTTP **451**), so Binance returns shape-valid SIMULATED data (`binance-sim`); real V3 data would flow in an allowed region. Delta remains REAL.
- Fixed one stale over-strict assertion in `test_bybit_step2.py` (exact `codes == {bybit,delta}` → subset `{bybit,delta} <= codes`) so the suite is forward-compatible as venues are added.
- **Verified**: new `test_binance_step3.py` 18/18 + full maintained suite → **117/117 pytest green** (binance 18 + bybit 26 + migration/phase5/vault/auth/risk 73). Frontend: selector shows 3 venues, Binance switch streams spot data with no reload; Delta unaffected.

### Multi-Exchange — remaining order (public data only, one per milestone, approval between each)
- NEXT: **OKX** → then **Bybit(review)**. Private/trading + market-type selector deferred until all public feeds done.

### Multi-Exchange — Step 7: CoinEx (spot + perp) public data (2026-06) — COMPLETE
- **`plugins/coinex_plugin.py`** (SPOT) + **`plugins/coinexfutures_plugin.py`** (USDT-M PERP), CoinEx v2 API (`api.coinex.com/v2/{spot,futures}/*`): market / ticker / depth / deals / kline; futures adds `futures/funding-rate` for funding + next-funding-time, and mark/index/OI from the futures ticker (`mark_price`, `index_price`, `open_interest_volume`). Map BTCUSD↔BTCUSDT. Uses shared `simfeed` fallback.
- **REAL data** (pod not geo-blocked): CoinEx Futures verified live — mark/index/OI/funding + ticking countdown. 9 venues total now.
- **Verified**: `test_coinex_step7.py` (25) + full suite → **200/200 pytest green**. Frontend selector shows **9 LIVE venues**; CoinEx Futures streams live perp data. Delta intact.
- Note: "real" ETH in this env ≈ $1,914 (Delta/KuCoin/CoinEx agree); SIM-only venues (Binance/Bybit here) show a higher stale seed — expected, sim vs real.


### Multi-Exchange — Steps 5 & 6: KuCoin (spot + perp) + HTX (spot) public data (2026-06) — COMPLETE
- **New `exchanges/simfeed.py`** — shared simulated-feed helpers (ticker/orderbook/trades/candles, perp flag) so new plugins stay DRY; existing plugins untouched.
- **`plugins/kucoin_plugin.py`** (SPOT, `api.kucoin.com`): symbols / market/stats / orderbook level2_20|100 / histories / candles. Map BTCUSD↔BTC-USDT. Spot → funding/OI None.
- **`plugins/kucoinfutures_plugin.py`** (USDT-M PERP, `api-futures.kucoin.com`): contracts/{sym} (one call → mark/index/funding/OI/price/next-funding), level2 depth, trade/history, kline/query (bounded `from`/`to` for reliability). Map BTCUSD↔**XBT**USDTM (BTC→XBT quirk). Real funding countdown.
- **`plugins/htx_plugin.py`** (SPOT, `api.huobi.pro`): common/symbols / detail/merged / depth step0 / history/trade (nested flatten) / history/kline. Map BTCUSD↔btcusdt. Spot → funding/OI None.
- **REAL data**: this pod is NOT geo-blocked from KuCoin or HTX — all three serve **live** data (KuCoin Futures: real mark/index/OI ~20M/funding + countdown). Sim fallback still present per-endpoint.
- **Verified**: `test_kucoin_step5.py` (25) + `test_htx_step6.py` (16) = 41, and full suite **176/176 pytest green**. Frontend: selector now **7 LIVE venues**; KuCoin Futures streams live perp data + ticking countdown; Delta intact. No Trading Engine / Unified Model changes beyond the additive `next_funding_time`.


### Multi-Exchange — Step 4: Binance USDT-M Futures + header Funding Countdown (2026-06) — COMPLETE
- **New `plugins/binancefutures_plugin.py`** — Binance USDT-M perp public REST (`fapi.binance.com /fapi/v1/*`: exchangeInfo / ticker/24hr / premiumIndex / openInterest / depth / trades / klines). Real **mark_price, index_price, funding_rate, open_interest, next_funding_time** (premiumIndex `nextFundingTime`). Symbol map BTCUSD↔BTCUSDT perp. Sim fallback `binancefutures-sim`. ticker() gathers the 3 endpoints concurrently.
- **Unified model extended (additive)**: `unified.ticker` now carries `next_funding_time` (None where unavailable — Delta/Binance-spot). Bybit plugin also emits it now (real + sim).
- **Header (`Terminal.jsx`)**: live **Funding Countdown** (`FundingCountdown`, isolated 1s ticker, HH:MM:SS, warn <5min) beside existing OI + Funding; layout preserved, streams via existing WS.
- **Verified**: new `test_binancefutures_step4.py` 20/20 + full suite → **135/135 pytest green**. Frontend: 4 venues; Binance Futures streams live perp data + countdown ticks; Delta + Binance-spot intact.
- **Env note**: pod geo-blocked (fapi 451) → `binancefutures-sim`; real data in allowed region. First switch right after a backend restart may blank ~1s (cold producer); warm it's instant.

### Remaining institutional-UI milestones (Phases A–K from user spec — one at a time, test + approval between each)
- Phase B: Market-type selector (Spot / Futures / Perp / Delivery). Phase C: full professional header (latency/health already done; add market/timeframe/last-sync/theme toggle/notifications).
- Phase D: real-time Account Dashboard (margin, funding countdown, ROI, liquidation, risk level). Phase E: pro order panel (cross/isolated, hedge mode, liq-price preview, fees). Phase F: Exchange Health Monitor module. Phase G: Workspace Manager (dockable/floating/resizable, persisted). Phase H: nav (Scanner/Alerts/News). Phase J/K: virtualization, perf, polish, a11y.
