import { useMarketData } from "@/context/MarketStream";
import { fmtPrice, fmt, fmtTime } from "@/lib/format";

export default function TradesTape({ symbol }) {
  const md = useMarketData(symbol);
  const trades = (md.trades?.trades || []).slice(0, 26);
  const cvd = md.ticker?.cvd ?? 0;

  return (
    <div className="panel h-full flex flex-col" data-testid="trades-panel">
      <div className="panel-head px-3 py-2 flex items-center justify-between">
        <span className="overline">Time &amp; Sales</span>
        <span className={`mono text-[10px] ${cvd >= 0 ? "text-buy" : "text-sell"}`} data-testid="tape-cvd">
          CVD {cvd >= 0 ? "+" : ""}{fmt(cvd, 1)}
        </span>
      </div>
      <div className="flex-1 overflow-y-auto">
        {trades.map((t, i) => (
          <div key={i} className="grid grid-cols-3 px-3 py-[3px] text-[11px] mono border-b border-white/5">
            <span className={t.side === "buy" ? "text-buy" : "text-sell"}>{fmtPrice(t.price)}</span>
            <span className="text-right text-txtsec">{fmt(t.size, 3)}</span>
            <span className="text-right text-txtmuted">
              {fmtTime(t.ts)}
            </span>
          </div>
        ))}
      </div>
    </div>
  );
}
