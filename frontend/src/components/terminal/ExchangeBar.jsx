import { useEffect, useRef, useState } from "react";
import { useExchange, metaFor } from "@/context/ExchangeContext";
import { useWsStatus } from "@/context/MarketStream";
import { api } from "@/lib/api";
import {
  CaretDown, Broadcast, WifiSlash, Lightning, CircleNotch, Check, Pulse,
} from "@phosphor-icons/react";

const API = `${process.env.REACT_APP_BACKEND_URL}/api`;

// classify a latency (ms) into a health tier
function tier(ms) {
  if (ms == null) return { cls: "text-txtmuted", dot: "bg-txtmuted" };
  if (ms < 300) return { cls: "text-buy", dot: "bg-buy" };
  if (ms < 900) return { cls: "text-warn", dot: "bg-warn" };
  return { cls: "text-sell", dot: "bg-sell" };
}

function StatusPill({ testid, Icon, label, value, cls, title, spin }) {
  return (
    <div
      data-testid={testid}
      title={title}
      className={`flex items-center gap-1.5 px-2 py-0.5 rounded-sm border border-white/10 bg-white/[0.03] ${cls}`}
    >
      <Icon size={12} weight="fill" className={spin ? "animate-spin" : ""} />
      <span className="overline opacity-60">{label}</span>
      <span className="mono text-[10px] font-semibold">{value}</span>
    </div>
  );
}

export default function ExchangeBar({ dataSource }) {
  const { exchange, setExchange, exchanges } = useExchange();
  const { wsConnected, wsLatency } = useWsStatus();
  const [open, setOpen] = useState(false);
  const [rest, setRest] = useState({ ms: null, ok: null });
  const [seedSrc, setSeedSrc] = useState(null);
  const boxRef = useRef(null);

  // seed the DATA pill immediately from a REST ticker so it reads LIVE/SIM before the
  // first WS frame arrives; re-seeds whenever the active exchange changes.
  useEffect(() => {
    let alive = true;
    setSeedSrc(null);
    (async () => {
      try {
        const { data } = await api.ticker("BTCUSD");
        if (alive) setSeedSrc(data?.source || null);
      } catch {}
    })();
    return () => { alive = false; };
  }, [exchange]);

  // close dropdown on outside click
  useEffect(() => {
    const onDoc = (e) => { if (boxRef.current && !boxRef.current.contains(e.target)) setOpen(false); };
    document.addEventListener("mousedown", onDoc);
    return () => document.removeEventListener("mousedown", onDoc);
  }, []);

  // REST health probe — backend /api/health latency
  useEffect(() => {
    let alive = true;
    const ping = async () => {
      const t0 = performance.now();
      try {
        const r = await fetch(`${API}/health`, { credentials: "include" });
        if (!alive) return;
        setRest({ ms: Math.round(performance.now() - t0), ok: r.ok });
      } catch {
        if (alive) setRest({ ms: null, ok: false });
      }
    };
    ping();
    const id = setInterval(ping, 10000);
    return () => { alive = false; clearInterval(id); };
  }, []);

  const meta = metaFor(exchange);
  const restTier = tier(rest.ms);
  const wsTier = wsConnected ? tier(wsLatency) : { cls: "text-sell", dot: "bg-sell" };
  const effSrc = dataSource || seedSrc;
  const isSim = typeof effSrc === "string" && effSrc.endsWith("-sim");

  return (
    <div className="flex items-center gap-2 mono text-[11px]" data-testid="exchange-bar">
      {/* Exchange selector */}
      <div className="relative" ref={boxRef}>
        <button
          type="button"
          data-testid="exchange-selector"
          onClick={() => setOpen((o) => !o)}
          className="flex items-center gap-2 px-2.5 py-1 rounded-sm border border-volt/40 bg-volt/10 hover:bg-volt/15 transition-colors"
        >
          <span className="h-1.5 w-1.5 rounded-full bg-volt animate-pulse" />
          <span className="font-black tracking-tight text-white text-[12px]">{meta.short}</span>
          <CaretDown size={12} className={`text-volt transition-transform ${open ? "rotate-180" : ""}`} />
        </button>

        {open && (
          <div
            data-testid="exchange-dropdown"
            className="absolute left-0 top-[calc(100%+6px)] z-50 w-56 rounded-md border border-white/12 bg-[#0d0d0d] shadow-2xl overflow-hidden"
          >
            <div className="px-3 py-2 border-b border-white/8 flex items-center justify-between">
              <span className="overline text-txtmuted">Select Exchange</span>
              <span className="overline text-txtmuted">{exchanges.length} live</span>
            </div>
            <div className="max-h-72 overflow-y-auto py-1">
              {exchanges.map((ex) => {
                const m = metaFor(ex.code);
                const active = ex.code === exchange;
                const priv = ex.capabilities?.private_trading;
                return (
                  <button
                    key={ex.code}
                    type="button"
                    data-testid={`exchange-opt-${ex.code}`}
                    onClick={() => { setExchange(ex.code); setOpen(false); }}
                    className={`w-full flex items-center justify-between px-3 py-2 text-left transition-colors ${active ? "bg-volt/10" : "hover:bg-white/5"}`}
                  >
                    <div className="flex flex-col">
                      <span className={`text-[12px] font-semibold ${active ? "text-volt" : "text-white"}`}>{m.name}</span>
                      <span className="overline text-txtmuted">
                        {priv ? "public + trading" : "public data"}
                      </span>
                    </div>
                    {active
                      ? <Check size={14} weight="bold" className="text-volt" />
                      : <span className="h-1.5 w-1.5 rounded-full bg-buy/70" />}
                  </button>
                );
              })}
              {exchanges.length === 0 && (
                <div className="px-3 py-4 text-center text-txtmuted overline">loading venues…</div>
              )}
            </div>
          </div>
        )}
      </div>

      {/* WebSocket status */}
      <StatusPill
        testid="ws-status"
        Icon={wsConnected ? Broadcast : (wsLatency === null && !wsConnected ? CircleNotch : WifiSlash)}
        label="WS"
        value={wsConnected ? (wsLatency != null ? `${wsLatency}ms` : "live") : "down"}
        cls={wsTier.cls}
        spin={!wsConnected && wsLatency === null}
        title={wsConnected ? `WebSocket connected · round-trip ${wsLatency ?? "—"}ms` : "WebSocket disconnected — reconnecting"}
      />

      {/* REST status */}
      <StatusPill
        testid="rest-status"
        Icon={Lightning}
        label="REST"
        value={rest.ok === false ? "down" : (rest.ms != null ? `${rest.ms}ms` : "…")}
        cls={rest.ok === false ? "text-sell" : restTier.cls}
        title={rest.ok === false ? "REST API unreachable" : `REST API healthy · ${rest.ms ?? "—"}ms`}
      />

      {/* Data source / connection health */}
      <StatusPill
        testid="data-source"
        Icon={Pulse}
        label="DATA"
        value={effSrc ? (isSim ? "SIM" : "LIVE") : "—"}
        cls={effSrc ? (isSim ? "text-warn" : "text-buy") : "text-txtmuted"}
        title={isSim ? "Simulated feed (venue unreachable from this region)" : "Live market data feed"}
      />
    </div>
  );
}
