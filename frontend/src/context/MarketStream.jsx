import { createContext, useContext, useEffect, useMemo, useReducer, useRef, useState } from "react";
import { useExchange } from "@/context/ExchangeContext";

const Ctx = createContext(null);
const StatusCtx = createContext({ wsConnected: false, wsLatency: null });
const BACKEND_URL = process.env.REACT_APP_BACKEND_URL;
const WS_URL = BACKEND_URL.replace(/^http/, "ws") + "/api/ws";

const keyOf = (ex, s) => `${ex || "delta"}:${s}`;
const splitKey = (k) => {
  const i = k.indexOf(":");
  return [k.slice(0, i), k.slice(i + 1)];
};

export function MarketStreamProvider({ children }) {
  const store = useRef({ data: {}, listeners: new Set(), counts: {} });
  const ws = useRef(null);
  const ready = useRef(false);
  const notifyScheduled = useRef(false);
  const pingSentAt = useRef(0);
  const [wsConnected, setWsConnected] = useState(false);
  const [wsLatency, setWsLatency] = useState(null);

  const notify = () => {
    if (notifyScheduled.current) return;
    notifyScheduled.current = true;
    setTimeout(() => {
      notifyScheduled.current = false;
      store.current.listeners.forEach((cb) => cb());
    }, 80);
  };

  const apply = (msg) => {
    if (msg.type === "pong") {
      if (pingSentAt.current) setWsLatency(Math.round(performance.now() - pingSentAt.current));
      return;
    }
    const s = msg.symbol;
    if (!s) return;
    const k = keyOf(msg.exchange, s);
    const cur = store.current.data[k] || {};
    if (msg.type === "snapshot") {
      store.current.data[k] = { ticker: msg.data.ticker, orderbook: msg.data.orderbook, trades: msg.data.trades };
    } else if (msg.type === "ticker") {
      store.current.data[k] = { ...cur, ticker: msg.data };
    } else if (msg.type === "orderbook") {
      store.current.data[k] = { ...cur, orderbook: msg.data };
    } else if (msg.type === "trades") {
      store.current.data[k] = { ...cur, trades: msg.data };
    } else {
      return;
    }
    notify();
  };

  useEffect(() => {
    let closed = false;
    let backoff = 500;
    let pingId = null;
    const connect = () => {
      if (closed) return;
      const sock = new WebSocket(WS_URL);
      ws.current = sock;
      sock.onopen = () => {
        ready.current = true;
        backoff = 500;
        setWsConnected(true);
        // resubscribe everything currently referenced, grouped by exchange
        const active = Object.keys(store.current.counts).filter((k) => store.current.counts[k] > 0);
        const byEx = {};
        active.forEach((k) => { const [ex, sym] = splitKey(k); (byEx[ex] = byEx[ex] || []).push(sym); });
        Object.entries(byEx).forEach(([ex, syms]) =>
          sock.send(JSON.stringify({ action: "subscribe", exchange: ex, symbols: syms })));
        pingId = setInterval(() => {
          if (ready.current) { pingSentAt.current = performance.now(); try { sock.send(JSON.stringify({ action: "ping" })); } catch {} }
        }, 5000);
      };
      sock.onmessage = (e) => { try { apply(JSON.parse(e.data)); } catch {} };
      sock.onclose = () => {
        ready.current = false;
        setWsConnected(false);
        if (pingId) { clearInterval(pingId); pingId = null; }
        if (!closed) { backoff = Math.min(backoff * 1.6, 8000); setTimeout(connect, backoff); }
      };
      sock.onerror = () => sock.close();
    };
    connect();
    return () => { closed = true; if (pingId) clearInterval(pingId); ws.current?.close(); };
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const value = useMemo(() => ({
    subscribe: (symbols, exchange) => {
      const add = [];
      symbols.forEach((s) => {
        const k = keyOf(exchange, s);
        store.current.counts[k] = (store.current.counts[k] || 0) + 1;
        if (store.current.counts[k] === 1) add.push(s);
      });
      if (add.length && ready.current) ws.current.send(JSON.stringify({ action: "subscribe", exchange: exchange || "delta", symbols: add }));
    },
    unsubscribe: (symbols, exchange) => {
      const rem = [];
      symbols.forEach((s) => {
        const k = keyOf(exchange, s);
        store.current.counts[k] = Math.max(0, (store.current.counts[k] || 0) - 1);
        if (store.current.counts[k] === 0) rem.push(s);
      });
      if (rem.length && ready.current) ws.current.send(JSON.stringify({ action: "unsubscribe", exchange: exchange || "delta", symbols: rem }));
    },
    getData: (s, ex) => store.current.data[keyOf(ex, s)],
    addListener: (cb) => { store.current.listeners.add(cb); return () => store.current.listeners.delete(cb); },
  }), []);

  const status = useMemo(() => ({ wsConnected, wsLatency }), [wsConnected, wsLatency]);

  return (
    <Ctx.Provider value={value}>
      <StatusCtx.Provider value={status}>{children}</StatusCtx.Provider>
    </Ctx.Provider>
  );
}

export function useMarketData(symbol) {
  const ctx = useContext(Ctx);
  const { exchange } = useExchange();
  const [, force] = useReducer((x) => x + 1, 0);
  useEffect(() => {
    if (!symbol) return;
    ctx.subscribe([symbol], exchange);
    const un = ctx.addListener(force);
    return () => { un(); ctx.unsubscribe([symbol], exchange); };
  }, [symbol, exchange]); // eslint-disable-line
  return (symbol && ctx.getData(symbol, exchange)) || {};
}

export function useMarketMany(symbols) {
  const ctx = useContext(Ctx);
  const { exchange } = useExchange();
  const [, force] = useReducer((x) => x + 1, 0);
  const key = symbols.join(",");
  useEffect(() => {
    ctx.subscribe(symbols, exchange);
    const un = ctx.addListener(force);
    return () => { un(); ctx.unsubscribe(symbols, exchange); };
  }, [key, exchange]); // eslint-disable-line
  const out = {};
  symbols.forEach((s) => (out[s] = ctx.getData(s, exchange)));
  return out;
}

export function useWsStatus() {
  return useContext(StatusCtx);
}
