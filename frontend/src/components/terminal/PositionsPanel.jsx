import { useState } from "react";
import { toast } from "sonner";
import { api, errMsg } from "@/lib/api";
import { fmtPrice, fmt, fmtUsd, signColor } from "@/lib/format";
import { X } from "@phosphor-icons/react";

export default function PositionsPanel({ positions, orders, onRefresh }) {
  const [tab, setTab] = useState("positions");

  const closePosition = async (p, fraction) => {
    try {
      await api.closePosition(p.symbol, fraction);
      toast.success(`${fraction >= 1 ? "Closed" : `Scaled out ${Math.round(fraction * 100)}%`} ${p.symbol}`);
      onRefresh?.();
    } catch (e) {
      toast.error(errMsg(e.response?.data?.detail, e.message));
    }
  };

  const cancel = async (id) => {
    try {
      await api.cancelOrder(id);
      toast.success("Order cancelled");
      onRefresh?.();
    } catch (e) {
      toast.error(errMsg(e.response?.data?.detail, e.message));
    }
  };

  const openOrders = orders.filter((o) => ["PENDING", "ACK", "PARTIAL"].includes(o.status));

  const tabs = [
    ["positions", `Positions (${positions.length})`],
    ["orders", `Open Orders (${openOrders.length})`],
    ["history", "Order History"],
  ];

  return (
    <div className="panel h-full flex flex-col" data-testid="positions-panel">
      <div className="panel-head px-2 flex items-center gap-1">
        {tabs.map(([k, label]) => (
          <button
            key={k}
            data-testid={`tab-${k}`}
            onClick={() => setTab(k)}
            className={`mono text-[11px] px-3 py-2 transition-colors border-b-2 ${
              tab === k ? "text-white border-volt" : "text-txtmuted border-transparent hover:text-txtsec"
            }`}
          >
            {label}
          </button>
        ))}
      </div>

      <div className="flex-1 overflow-auto">
        {tab === "positions" && (
          <table className="w-full text-[11px] mono">
            <thead className="text-txtmuted sticky top-0 bg-panel">
              <tr className="border-b border-white/10">
                {["Symbol", "Side", "Qty", "Entry", "Mark", "Notional", "uPnL", "Scale Out"].map((h) => (
                  <th key={h} className="text-left px-3 py-1.5 font-medium">{h}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {positions.length === 0 && (
                <tr><td colSpan={8} className="text-center text-txtmuted py-8">— no open positions —</td></tr>
              )}
              {positions.map((p) => (
                <tr key={p.id} className="border-b border-white/5 hover:bg-white/5" data-testid={`position-${p.symbol}`}>
                  <td className="px-3 py-1.5 font-semibold">{p.symbol}</td>
                  <td className={`px-3 py-1.5 ${p.signed_qty > 0 ? "text-buy" : "text-sell"}`}>
                    {p.signed_qty > 0 ? "LONG" : "SHORT"}
                  </td>
                  <td className="px-3 py-1.5">{fmt(p.qty, 3)}</td>
                  <td className="px-3 py-1.5 text-txtsec">{fmtPrice(p.avg_entry)}</td>
                  <td className="px-3 py-1.5 text-txtsec">{fmtPrice(p.mark_price)}</td>
                  <td className="px-3 py-1.5 text-txtsec">{fmtUsd(p.notional, 0)}</td>
                  <td className={`px-3 py-1.5 ${signColor(p.unrealized_pnl)}`}>{fmtUsd(p.unrealized_pnl)}</td>
                  <td className="px-3 py-1.5">
                    <div className="flex gap-1">
                      {[0.25, 0.5, 1].map((f) => (
                        <button key={f} data-testid={`close-${p.symbol}-${f}`} onClick={() => closePosition(p, f)}
                          className="mono text-[10px] px-1.5 py-0.5 rounded-sm bg-white/5 hover:bg-sell/20 hover:text-sell transition-colors">
                          {f === 1 ? "100" : f * 100}%
                        </button>
                      ))}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}

        {(tab === "orders" || tab === "history") && (
          <table className="w-full text-[11px] mono">
            <thead className="text-txtmuted sticky top-0 bg-panel">
              <tr className="border-b border-white/10">
                {["Symbol", "Side", "Type", "Qty", "Price", "Status", ""].map((h) => (
                  <th key={h} className="text-left px-3 py-1.5 font-medium">{h}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {(tab === "orders" ? openOrders : orders).length === 0 && (
                <tr><td colSpan={7} className="text-center text-txtmuted py-8">— no orders —</td></tr>
              )}
              {(tab === "orders" ? openOrders : orders).map((o) => (
                <tr key={o.id} className="border-b border-white/5 hover:bg-white/5">
                  <td className="px-3 py-1.5 font-semibold">{o.symbol}</td>
                  <td className={`px-3 py-1.5 ${o.side === "buy" ? "text-buy" : "text-sell"}`}>{o.side.toUpperCase()}</td>
                  <td className="px-3 py-1.5 text-txtsec">{o.type}</td>
                  <td className="px-3 py-1.5">{fmt(o.qty, 3)}</td>
                  <td className="px-3 py-1.5 text-txtsec">{o.avg_fill_price ? fmtPrice(o.avg_fill_price) : o.price ? fmtPrice(o.price) : "MKT"}</td>
                  <td className="px-3 py-1.5">
                    <span className={`px-1.5 py-0.5 rounded-sm text-[10px] ${
                      o.status === "FILLED" ? "bg-buy/15 text-buy"
                      : o.status === "REJECTED" || o.status === "CANCELLED" ? "bg-sell/15 text-sell"
                      : "bg-white/10 text-txtsec"
                    }`}>{o.status}</span>
                  </td>
                  <td className="px-3 py-1.5">
                    {["PENDING", "ACK", "PARTIAL"].includes(o.status) && (
                      <button onClick={() => cancel(o.id)} className="text-txtmuted hover:text-sell transition-colors">
                        <X size={13} weight="bold" />
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}
