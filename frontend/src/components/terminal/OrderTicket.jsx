import { useEffect, useState } from "react";
import { toast } from "sonner";
import { api, errMsg } from "@/lib/api";
import { fmtPrice } from "@/lib/format";
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { ShieldWarning, Target, TrendDown } from "@phosphor-icons/react";

const TYPES = [
  ["market", "Market"], ["limit", "Limit"], ["stop_market", "Stop Market"],
  ["stop_limit", "Stop Limit"], ["trailing_stop", "Trailing Stop"], ["oco", "OCO"],
];

export default function OrderTicket({ symbol, ticker, presetPrice, onFilled, mfaEnabled, mode, onModeChange }) {
  const [side, setSide] = useState("buy");
  const [type, setType] = useState("market");
  const [qty, setQty] = useState("");
  const [price, setPrice] = useState("");
  const [trigger, setTrigger] = useState("");
  const [trail, setTrail] = useState("");
  const [leverage, setLeverage] = useState("5");
  const [bracket, setBracket] = useState(false);
  const [tp, setTp] = useState("");
  const [sl, setSl] = useState("");
  const [tif, setTif] = useState("GTC");
  const [postOnly, setPostOnly] = useState(false);
  const [oneClick, setOneClick] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (presetPrice) {
      if (type === "market") setType("limit");
      if (["stop_market", "stop_limit", "trailing_stop"].includes(type)) setTrigger(String(presetPrice));
      else setPrice(String(presetPrice));
    }
  }, [presetPrice]); // eslint-disable-line

  const ref = ticker?.price;
  const needsPrice = ["limit", "stop_limit", "oco"].includes(type);
  const needsTrigger = ["stop_market", "stop_limit", "oco"].includes(type);
  const needsTrail = type === "trailing_stop";
  const canBracket = ["market", "limit"].includes(type);
  const notional = qty ? Number(qty) * (Number(price) || ref || 0) : 0;

  const doSubmit = async () => {
    setBusy(true);
    setConfirming(false);
    try {
      const payload = {
        symbol, side, type, qty: Number(qty), leverage: Number(leverage), mode,
        tif, post_only: postOnly,
        price: needsPrice ? Number(price) : undefined,
        trigger_price: needsTrigger ? Number(trigger) : undefined,
        trail_offset: needsTrail ? Number(trail) : undefined,
        take_profit: bracket && canBracket && tp ? Number(tp) : undefined,
        stop_loss: bracket && canBracket && sl ? Number(sl) : undefined,
      };
      const { data } = await api.placeOrder(payload);
      const o = data.order;
      if (o.status === "FILLED") toast.success(`${side.toUpperCase()} ${qty} ${symbol} filled @ ${fmtPrice(o.avg_fill_price)}`);
      else toast.success(`${side.toUpperCase()} ${type} order placed · ${o.status}`);
      setQty(""); setTp(""); setSl("");
      onFilled?.();
    } catch (e) {
      const d = e.response?.data?.detail;
      if (d && typeof d === "object" && d.rule) toast.error(`RISK BLOCK · ${d.rule}`, { description: d.message });
      else toast.error(errMsg(d, e.message));
    } finally { setBusy(false); }
  };

  const onClick = () => {
    if (!qty || Number(qty) <= 0) return toast.error("Enter a quantity");
    if (needsPrice && (!price || Number(price) <= 0)) return toast.error("Enter a price");
    if (needsTrigger && (!trigger || Number(trigger) <= 0)) return toast.error("Enter a trigger price");
    if (needsTrail && (!trail || Number(trail) <= 0)) return toast.error("Enter a trail offset");
    if (oneClick) doSubmit();
    else setConfirming(true);
  };

  const fld = "mono text-xs bg-black/40 border-white/15 h-9 mt-1";

  return (
    <div className="panel h-full flex flex-col" data-testid="order-ticket">
      <div className="panel-head px-3 py-2 flex items-center justify-between">
        <span className="overline">Order Entry</span>
        <div className="flex rounded-sm overflow-hidden border border-white/10">
          {["paper", "live"].map((m) => (
            <button key={m} data-testid={`mode-${m}`} onClick={() => onModeChange(m)}
              className={`mono text-[10px] px-2 py-0.5 transition-colors ${
                mode === m ? (m === "live" ? "bg-warn/20 text-warn" : "bg-volt/20 text-volt") : "text-txtmuted"}`}>
              {m.toUpperCase()}
            </button>
          ))}
        </div>
      </div>

      <div className="p-3 flex flex-col gap-3 flex-1 overflow-y-auto">
        <div className="grid grid-cols-2 gap-2">
          <button data-testid="side-buy" onClick={() => setSide("buy")}
            className={`h-9 rounded-sm mono text-xs font-bold transition-colors ${side === "buy" ? "bg-buy text-black" : "bg-buy/10 text-buy hover:bg-buy/20"}`}>
            BUY / LONG
          </button>
          <button data-testid="side-sell" onClick={() => setSide("sell")}
            className={`h-9 rounded-sm mono text-xs font-bold transition-colors ${side === "sell" ? "bg-sell text-white" : "bg-sell/10 text-sell hover:bg-sell/20"}`}>
            SELL / SHORT
          </button>
        </div>

        <div>
          <label className="overline">Order Type</label>
          <Select value={type} onValueChange={setType}>
            <SelectTrigger data-testid="order-type" className={fld}><SelectValue /></SelectTrigger>
            <SelectContent className="bg-panel border-white/15">
              {TYPES.map(([v, l]) => <SelectItem key={v} value={v}>{l}</SelectItem>)}
            </SelectContent>
          </Select>
        </div>

        {needsPrice && (
          <div>
            <label className="overline">{type === "oco" ? "Limit Leg Price" : "Limit Price"}</label>
            <Input data-testid="price-input" value={price} onChange={(e) => setPrice(e.target.value)} placeholder={fmtPrice(ref)} className={fld} />
          </div>
        )}
        {needsTrigger && (
          <div>
            <label className="overline">{type === "oco" ? "Stop Leg Trigger" : "Trigger Price"}</label>
            <Input data-testid="trigger-input" value={trigger} onChange={(e) => setTrigger(e.target.value)} placeholder={fmtPrice(ref)} className={fld} />
          </div>
        )}
        {needsTrail && (
          <div>
            <label className="overline">Trail Offset ($)</label>
            <Input data-testid="trail-input" value={trail} onChange={(e) => setTrail(e.target.value)} placeholder="e.g. 25" className={fld} />
          </div>
        )}

        <div>
          <label className="overline">Quantity</label>
          <Input data-testid="qty-input" value={qty} onChange={(e) => setQty(e.target.value)} placeholder="0.00" className={fld} />
        </div>

        <div>
          <label className="overline">Leverage · {leverage}x</label>
          <input data-testid="leverage-input" type="range" min="1" max="50" value={leverage} onChange={(e) => setLeverage(e.target.value)} className="w-full mt-2 accent-volt" />
        </div>

        {canBracket && (
          <div className="border border-white/10 rounded-sm p-2">
            <div className="flex items-center justify-between">
              <span className="mono text-[11px] flex items-center gap-1.5"><Target size={13} className="text-volt" />Bracket (SL + TP)</span>
              <Switch checked={bracket} onCheckedChange={setBracket} data-testid="bracket-toggle" />
            </div>
            {bracket && (
              <div className="grid grid-cols-2 gap-2 mt-2">
                <div>
                  <label className="overline text-buy">Take Profit</label>
                  <Input data-testid="tp-input" value={tp} onChange={(e) => setTp(e.target.value)} className={fld} />
                </div>
                <div>
                  <label className="overline text-sell">Stop Loss</label>
                  <Input data-testid="sl-input" value={sl} onChange={(e) => setSl(e.target.value)} className={fld} />
                </div>
              </div>
            )}
          </div>
        )}

        <div className="flex items-center justify-between gap-2">
          <div className="flex rounded-sm overflow-hidden border border-white/10">
            {["GTC", "IOC", "FOK"].map((t) => (
              <button key={t} data-testid={`tif-${t}`} onClick={() => setTif(t)}
                className={`mono text-[10px] px-2 py-1 transition-colors ${tif === t ? "bg-volt/20 text-volt" : "text-txtmuted hover:bg-white/5"}`}>{t}</button>
            ))}
          </div>
          {needsPrice && (
            <label className="flex items-center gap-1.5 mono text-[10px] text-txtsec">
              Post-Only
              <Switch checked={postOnly} onCheckedChange={setPostOnly} data-testid="postonly-toggle" />
            </label>
          )}
        </div>

        <div className="flex items-center justify-between mono text-[11px] text-txtsec">
          <span className="flex items-center gap-1.5"><TrendDown size={12} />One-click (skip confirm)</span>
          <Switch checked={oneClick} onCheckedChange={setOneClick} data-testid="oneclick-toggle" />
        </div>

        <div className="flex items-center justify-between mono text-[11px] text-txtsec border-t border-white/10 pt-2">
          <span>Est. Notional</span>
          <span className="text-white">${notional ? notional.toLocaleString("en-US", { maximumFractionDigits: 0 }) : "0"}</span>
        </div>

        {mode === "live" && !mfaEnabled && (
          <div className="flex items-start gap-2 text-[10px] mono text-warn bg-warn/10 border border-warn/30 p-2 rounded-sm">
            <ShieldWarning size={14} weight="bold" className="shrink-0 mt-0.5" />
            <span>Enable MFA + add a Delta key to trade live.</span>
          </div>
        )}

        {confirming ? (
          <div className="grid grid-cols-2 gap-2" data-testid="confirm-row">
            <Button onClick={() => setConfirming(false)} className="h-11 rounded-sm mono text-xs bg-white/10 hover:bg-white/15">Cancel</Button>
            <Button data-testid="confirm-order-btn" onClick={doSubmit} disabled={busy}
              className={`h-11 rounded-sm font-bold mono text-xs ${side === "buy" ? "bg-buy text-black" : "bg-sell text-white"}`}>
              Confirm {side.toUpperCase()}
            </Button>
          </div>
        ) : (
          <Button data-testid="submit-order-btn" onClick={onClick} disabled={busy}
            className={`h-11 rounded-sm font-bold mono text-sm transition-colors ${side === "buy" ? "bg-buy hover:bg-buy/90 text-black" : "bg-sell hover:bg-sell/90 text-white"}`}>
            {busy ? "…" : `${side === "buy" ? "BUY" : "SELL"} ${symbol}`}
          </Button>
        )}
      </div>
    </div>
  );
}
