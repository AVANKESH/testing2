import { createContext, useContext, useEffect, useReducer, useRef } from "react";

const Ctx = createContext(null);
const BACKEND_URL = process.env.REACT_APP_BACKEND_URL;
const WS_URL = BACKEND_URL.replace(/^http/, "ws") + "/api/ws";

export function MarketStreamProvider({ children }) {
  const store = useRef({ data: {}, listeners: new Set(), counts: {} });
  const ws = useRef(null);
  const ready = useRef(false);
  const notifyScheduled = useRef(false);

  const notify = () => {
    if (notifyScheduled.current) return;
    notifyScheduled.current = true;
    setTimeout(() => {
      notifyScheduled.current = false;
      store.current.listeners.forEach((cb) => cb());
    }, 80);
  };

  const apply = (msg) => {
    const s = msg.symbol;
    if (!s) return;
    const cur = store.current.data[s] || {};
    if (msg.type === "snapshot") {
      store.current.data[s] = {
        ticker: msg.data.ticker, orderbook: msg.data.orderbook, trades: msg.data.trades,
      };
    } else if (msg.type === "ticker") {
      store.current.data[s] = { ...cur, ticker: msg.data };
    } else if (msg.type === "orderbook") {
      store.current.data[s] = { ...cur, orderbook: msg.data };
    } else if (msg.type === "trades") {
      store.current.data[s] = { ...cur, trades: msg.data };
    }
    notify();
  };

  useEffect(() => {
    let closed = false;
    let backoff = 500;
    const connect = () => {
      if (closed) return;
      const sock = new WebSocket(WS_URL);
      ws.current = sock;
      sock.onopen = () => {
        ready.current = true;
        backoff = 500;
        const syms = Object.keys(store.current.counts).filter((k) => store.current.counts[k] > 0);
        if (syms.length) sock.send(JSON.stringify({ action: "subscribe", symbols: syms }));
      };
      sock.onmessage = (e) => {
        try { apply(JSON.parse(e.data)); } catch {}
      };
      sock.onclose = () => {
        ready.current = false;
        if (!closed) {
          backoff = Math.min(backoff * 1.6, 8000);
          setTimeout(connect, backoff);
        }
      };
      sock.onerror = () => sock.close();
    };
    connect();
    return () => { closed = true; ws.current?.close(); };
  }, []);

  const subscribe = (symbols) => {
    const add = [];
    symbols.forEach((s) => {
      store.current.counts[s] = (store.current.counts[s] || 0) + 1;
      if (store.current.counts[s] === 1) add.push(s);
    });
    if (add.length && ready.current) ws.current.send(JSON.stringify({ action: "subscribe", symbols: add }));
  };

  const unsubscribe = (symbols) => {
    const rem = [];
    symbols.forEach((s) => {
      store.current.counts[s] = Math.max(0, (store.current.counts[s] || 0) - 1);
      if (store.current.counts[s] === 0) rem.push(s);
    });
    if (rem.length && ready.current) ws.current.send(JSON.stringify({ action: "unsubscribe", symbols: rem }));
  };

  const value = {
    subscribe, unsubscribe,
    getData: (s) => store.current.data[s],
    addListener: (cb) => { store.current.listeners.add(cb); return () => store.current.listeners.delete(cb); },
  };

  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useMarketData(symbol) {
  const ctx = useContext(Ctx);
  const [, force] = useReducer((x) => x + 1, 0);
  useEffect(() => {
    if (!symbol) return;
    ctx.subscribe([symbol]);
    const un = ctx.addListener(force);
    return () => { un(); ctx.unsubscribe([symbol]); };
  }, [symbol]); // eslint-disable-line
  return (symbol && ctx.getData(symbol)) || {};
}

export function useMarketMany(symbols) {
  const ctx = useContext(Ctx);
  const [, force] = useReducer((x) => x + 1, 0);
  const key = symbols.join(",");
  useEffect(() => {
    ctx.subscribe(symbols);
    const un = ctx.addListener(force);
    return () => { un(); ctx.unsubscribe(symbols); };
  }, [key]); // eslint-disable-line
  const out = {};
  symbols.forEach((s) => (out[s] = ctx.getData(s)));
  return out;
}
