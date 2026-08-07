import { createContext, useContext, useEffect, useState, useCallback } from "react";
import { api, setApiExchange } from "@/lib/api";

const Ctx = createContext(null);

// Canonical display metadata for known venues (backend `code` is the source of truth
// for which are actually available; this only supplies pretty names/order).
const META = {
  delta: { name: "Delta Exchange", short: "DELTA" },
  bybit: { name: "Bybit", short: "BYBIT" },
  binance: { name: "Binance", short: "BINANCE" },
  binancefutures: { name: "Binance Futures", short: "BINANCE-F" },
  kucoin: { name: "KuCoin", short: "KUCOIN" },
  htx: { name: "HTX", short: "HTX" },
  coinex: { name: "CoinEx", short: "COINEX" },
  okx: { name: "OKX", short: "OKX" },
};

export function metaFor(code) {
  return META[code] || { name: code?.toUpperCase() || "—", short: code?.toUpperCase() || "—" };
}

export function ExchangeProvider({ children }) {
  const [exchanges, setExchanges] = useState([]);
  const [exchange, setExchangeState] = useState("delta");
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const { data } = await api.exchanges();
        if (!alive) return;
        setExchanges(data.exchanges || []);
        const codes = (data.exchanges || []).map((e) => e.code);
        const def = codes.includes(data.default) ? data.default : (codes[0] || "delta");
        setApiExchange(def);
        setExchangeState(def);
      } catch {
        // keep default delta so the terminal still works if the list fails
      } finally {
        if (alive) setLoading(false);
      }
    })();
    return () => { alive = false; };
  }, []);

  const setExchange = useCallback((code) => {
    setApiExchange(code); // REST calls follow immediately, before effects re-run
    setExchangeState(code);
  }, []);

  return (
    <Ctx.Provider value={{ exchange, setExchange, exchanges, loading }}>
      {children}
    </Ctx.Provider>
  );
}

export function useExchange() {
  return (
    useContext(Ctx) || { exchange: "delta", setExchange: () => {}, exchanges: [], loading: false }
  );
}
