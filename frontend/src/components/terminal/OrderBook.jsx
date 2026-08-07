import { useMarketData } from "@/context/MarketStream";
import { fmtPrice, fmt } from "@/lib/format";

export default function OrderBook({ symbol, onPrice }) {
  const md = useMarketData(symbol);
  const book = md.orderbook || { bids: [], asks: [] };
  const imb = md.ticker?.imbalance ?? 0;

  const maxQty = Math.max(1, ...book.bids.map((b) => b[1]), ...book.asks.map((a) => a[1]));
  const asks = [...book.asks].slice(0, 12).reverse();
  const bids = book.bids.slice(0, 12);
  const spread = book.asks[0] && book.bids[0] ? book.asks[0][0] - book.bids[0][0] : null;

  const Row = ({ p, q, side }) => (
    <button
      onClick={() => onPrice?.(p)}
      className="relative w-full grid grid-cols-2 px-3 py-[3px] text-[11px] mono hover:bg-white/5 transition-colors"
    >
      <div className="depth-bar right-0" style={{ width: `${(q / maxQty) * 100}%`, background: side === "ask" ? "#FF3B30" : "#00E676" }} />
      <span className={`relative z-10 text-left ${side === "ask" ? "text-sell" : "text-buy"}`}>{fmtPrice(p)}</span>
      <span className="relative z-10 text-right text-txtsec">{fmt(q, 3)}</span>
    </button>
  );

  return (
    <div className="panel h-full flex flex-col" data-testid="orderbook-panel">
      <div className="panel-head px-3 py-2 flex items-center justify-between">
        <span className="overline">DOM · L2 Ladder</span>
        <span className={`mono text-[10px] ${imb >= 0 ? "text-buy" : "text-sell"}`} data-testid="ob-imbalance">
          IMB {imb >= 0 ? "+" : ""}{(imb * 100).toFixed(1)}%
        </span>
      </div>
      <div className="flex-1 flex flex-col justify-center overflow-hidden">
        <div className="flex flex-col justify-end">
          {asks.map((a, i) => <Row key={`a${i}`} p={a[0]} q={a[1]} side="ask" />)}
        </div>
        <div className="px-3 py-1.5 border-y border-white/10 bg-black/40 flex items-center justify-between">
          <span className="mono text-[11px] text-txtmuted">SPREAD</span>
          <span className="mono text-[11px] text-white">{spread != null ? fmtPrice(spread) : "—"}</span>
        </div>
        <div className="flex flex-col">
          {bids.map((b, i) => <Row key={`b${i}`} p={b[0]} q={b[1]} side="bid" />)}
        </div>
      </div>
    </div>
  );
}
