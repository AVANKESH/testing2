import { useRef } from "react";
import { useMarketMany } from "@/context/MarketStream";
import { fmtPrice, fmt } from "@/lib/format";
import { CaretUp, CaretDown } from "@phosphor-icons/react";

const WATCH = ["BTCUSD", "ETHUSD", "SOLUSD", "XRPUSD", "BNBUSD", "AVAXUSD", "LINKUSD", "DOGEUSD"];

export default function Watchlist({ selected, onSelect }) {
  const many = useMarketMany(WATCH);
  const prev = useRef({});

  return (
    <div className="panel h-full flex flex-col" data-testid="watchlist-panel">
      <div className="panel-head px-3 py-2 flex items-center justify-between">
        <span className="overline">Watchlist</span>
        <span className="overline text-buy">STREAM</span>
      </div>
      <div className="flex-1 overflow-y-auto">
        {WATCH.map((sym) => {
          const t = many[sym]?.ticker;
          const price = t?.price ?? null;
          const change = t?.change ?? null;
          const up = (change ?? 0) >= 0;
          const flash = prev.current[sym] != null && price != null
            ? price > prev.current[sym] ? "buy" : price < prev.current[sym] ? "sell" : null : null;
          prev.current[sym] = price;
          const active = selected === sym;
          return (
            <button
              key={sym}
              data-testid={`watch-${sym}`}
              onClick={() => onSelect(sym)}
              className={`w-full text-left px-3 py-2 border-b border-white/5 transition-colors ${
                active ? "bg-volt/10 border-l-2 border-l-volt" : "hover:bg-white/5 border-l-2 border-l-transparent"
              }`}
            >
              <div className="flex items-center justify-between">
                <span className="mono text-xs font-semibold">{sym}</span>
                <span className={`mono text-[11px] flex items-center gap-0.5 ${up ? "text-buy" : "text-sell"}`}>
                  {up ? <CaretUp size={10} weight="fill" /> : <CaretDown size={10} weight="fill" />}
                  {fmt(Math.abs(change ?? 0), 2)}%
                </span>
              </div>
              <div className={`mono text-[13px] mt-0.5 ${flash === "buy" ? "text-buy" : flash === "sell" ? "text-sell" : "text-white"}`}>
                {fmtPrice(price)}
              </div>
            </button>
          );
        })}
      </div>
    </div>
  );
}
