import { useCallback, useEffect, useState } from "react";
import { useAuth } from "@/context/AuthContext";
import { MarketStreamProvider, useMarketData } from "@/context/MarketStream";
import { ExchangeProvider } from "@/context/ExchangeContext";
import { api } from "@/lib/api";
import { fmtUsd, fmt, fmtPrice, signColor } from "@/lib/format";
import { toast } from "sonner";
import Watchlist from "@/components/terminal/Watchlist";
import ExchangeBar from "@/components/terminal/ExchangeBar";
import PriceChart from "@/components/terminal/PriceChart";
import OrderBook from "@/components/terminal/OrderBook";
import TradesTape from "@/components/terminal/TradesTape";
import OrderTicket from "@/components/terminal/OrderTicket";
import PositionsPanel from "@/components/terminal/PositionsPanel";
import { VaultDialog, RiskDialog, SecurityDialog, AuditDialog, CalcDialog } from "@/components/terminal/Dialogs";
import JournalDialog from "@/components/terminal/JournalDialog";
import SecurityStrip from "@/components/terminal/SecurityStrip";
import {
  ChartLineUp, Vault, ShieldCheck, Warning, ClipboardText, SignOut, Calculator, Notebook,
} from "@phosphor-icons/react";

function Stat({ label, value, cls = "text-white" }) {
  return (
    <div className="text-right">
      <div className="overline">{label}</div>
      <div className={`mono text-[11px] ${cls}`}>{value}</div>
    </div>
  );
}

function fmtCountdown(ms) {
  if (ms == null) return null;
  let s = Math.max(0, Math.floor((ms - Date.now()) / 1000));
  const h = Math.floor(s / 3600); s -= h * 3600;
  const m = Math.floor(s / 60); s -= m * 60;
  const pad = (n) => String(n).padStart(2, "0");
  return `${pad(h)}:${pad(m)}:${pad(s)}`;
}

// Isolated 1s ticker so the funding countdown doesn't re-render the whole terminal.
function FundingCountdown({ nextFundingTime }) {
  const [, setNow] = useState(0);
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, []);
  const cd = nextFundingTime ? fmtCountdown(nextFundingTime) : null;
  const urgent = nextFundingTime && nextFundingTime - Date.now() < 5 * 60 * 1000;
  return <Stat label="Funding In" value={cd || "—"} cls={cd ? (urgent ? "text-warn" : "text-txtsec") : "text-txtmuted"} />;
}

function TerminalInner() {
  const { user, logout, refresh: refreshUser } = useAuth();
  const [symbol, setSymbol] = useState("BTCUSD");
  const [positions, setPositions] = useState([]);
  const [orders, setOrders] = useState([]);
  const [account, setAccount] = useState(null);
  const [preset, setPreset] = useState(null);
  const [dialog, setDialog] = useState(null);
  const [tradeMode, setTradeMode] = useState("paper");
  const [secVersion, setSecVersion] = useState(0);
  const bumpSec = () => setSecVersion((v) => v + 1);

  const md = useMarketData(symbol);
  const ticker = md.ticker;

  const refreshAccount = useCallback(async () => {
    try {
      const [p, o, a] = await Promise.all([api.positions(), api.orders(), api.account()]);
      setPositions(p.data.positions);
      setOrders(o.data.orders);
      setAccount(a.data);
    } catch {}
  }, []);

  useEffect(() => {
    refreshAccount();
    const id = setInterval(refreshAccount, 2500);
    return () => clearInterval(id);
  }, [refreshAccount]);

  const equity = account ? account.balance?.available ?? 0 : null;
  const uPnl = positions.reduce((s, p) => s + (p.unrealized_pnl || 0), 0);
  const funding = ticker?.funding_rate;

  const act = async (fn, okMsg) => {
    try { await fn(); if (okMsg) toast.success(okMsg); refreshAccount(); }
    catch (e) {
      const d = e.response?.data?.detail;
      if (d && typeof d === "object" && d.rule) toast.error(`${d.rule}`, { description: d.message });
      else toast.error(typeof d === "string" ? d : e.message);
    }
  };
  const chartHandlers = {
    onPickPrice: (p) => setPreset({ p, t: Date.now() }),
    onModifyOrder: (id, fields) => api.modifyOrder(id, fields),
    onQuickTrade: (side, q) => act(() => api.placeOrder({ symbol, side, type: "market", qty: q, mode: "paper" }), `${side.toUpperCase()} ${q} ${symbol}`),
    onClosePosition: (s, f) => act(() => api.closePosition(s, f), `Closed ${Math.round(f * 100)}% ${s}`),
    onReverse: (s) => act(() => api.reversePosition(s), `Reversed ${s}`),
    onCancelAll: (s) => act(() => api.cancelAll(s), "Orders cancelled"),
  };
  const navBtn = "flex items-center gap-1.5 px-2.5 py-1.5 rounded-sm mono text-[11px] text-txtsec hover:text-white hover:bg-white/5 transition-colors";

  return (
    <div className="h-full flex flex-col bg-appbg text-white">
      <header className="h-12 shrink-0 panel-head flex items-center justify-between px-3">
        <div className="flex items-center gap-4">
          <div className="flex items-center gap-2">
            <div className="h-7 w-7 grid place-items-center bg-volt/15 border border-volt/40 rounded-sm">
              <ChartLineUp size={16} weight="bold" className="text-volt" />
            </div>
            <span className="font-black tracking-tight text-sm hidden sm:inline">QUANTDESK</span>
          </div>
          <ExchangeBar dataSource={ticker?.source} />
        </div>

        <div className="flex items-center gap-3">
          <div className="hidden xl:flex items-center gap-3 mono text-[11px] pr-3 border-r border-white/10">
            <Stat label="Mark" value={fmtPrice(ticker?.mark_price)} />
            <Stat label="Index" value={fmtPrice(ticker?.index_price)} cls="text-txtsec" />
            <Stat label="OI" value={ticker?.oi ? fmt(ticker.oi, 0) : "—"} cls="text-txtsec" />
            <Stat label="Funding" value={funding != null ? `${(funding * 100).toFixed(4)}%` : "—"} cls={funding >= 0 ? "text-buy" : "text-sell"} />
            <FundingCountdown nextFundingTime={ticker?.next_funding_time} />
            <Stat label="CVD" value={ticker?.cvd != null ? fmt(ticker.cvd, 1) : "—"} cls={(ticker?.cvd ?? 0) >= 0 ? "text-buy" : "text-sell"} />
          </div>
          <div className="hidden md:flex items-center gap-3 mono text-[11px]">
            <Stat label="Equity" value={account ? fmtUsd(equity, 0) : "—"} />
            <Stat label="Unreal." value={fmtUsd(uPnl)} cls={signColor(uPnl)} />
            <Stat label="Realized" value={account ? fmtUsd(account.realized_pnl) : "—"} cls={signColor(account?.realized_pnl || 0)} />
          </div>

          <div className="flex items-center gap-0.5">
            <button className={navBtn} onClick={() => setDialog("calc")} data-testid="open-calc"><Calculator size={15} /><span className="hidden lg:inline">Calc</span></button>
            <button className={navBtn} onClick={() => setDialog("journal")} data-testid="open-journal"><Notebook size={15} /><span className="hidden lg:inline">Journal</span></button>
            <button className={navBtn} onClick={() => setDialog("vault")} data-testid="open-vault"><Vault size={15} /><span className="hidden lg:inline">Vault</span></button>
            <button className={navBtn} onClick={() => setDialog("risk")} data-testid="open-risk"><Warning size={15} /><span className="hidden lg:inline">Risk</span></button>
            <button className={navBtn} onClick={() => setDialog("security")} data-testid="open-security"><ShieldCheck size={15} className={user?.mfa_enabled ? "text-buy" : ""} /><span className="hidden lg:inline">Security</span></button>
            <button className={navBtn} onClick={() => setDialog("audit")} data-testid="open-audit"><ClipboardText size={15} /><span className="hidden lg:inline">Audit</span></button>
          </div>

          <div className="flex items-center gap-2 pl-2 border-l border-white/10">
            <span className="mono text-[11px] text-txtsec hidden sm:inline">{user?.email}</span>
            <button className={navBtn} onClick={logout} data-testid="logout-btn"><SignOut size={15} /></button>
          </div>
        </div>
      </header>

      <SecurityStrip
        user={user}
        mode={tradeMode}
        reloadSignal={secVersion}
        onOpenVault={() => setDialog("vault")}
        onOpenSecurity={() => setDialog("security")}
      />

      <main className="flex-1 min-h-0 flex gap-2 p-2 grid-noise">
        <div className="w-52 shrink-0 hidden md:block">
          <Watchlist selected={symbol} onSelect={setSymbol} />
        </div>
        <div className="flex-1 min-w-0 flex flex-col gap-2">
          <div className="flex-1 min-h-0"><PriceChart symbol={symbol} ticker={ticker} positions={positions} orders={orders} onSelectSymbol={setSymbol} {...chartHandlers} /></div>
          <div className="h-56 shrink-0"><PositionsPanel positions={positions} orders={orders} onRefresh={refreshAccount} /></div>
        </div>
        <div className="w-60 shrink-0 hidden lg:flex flex-col gap-2">
          <div className="flex-1 min-h-0"><OrderBook symbol={symbol} onPrice={(p) => setPreset({ p, t: Date.now() })} /></div>
          <div className="h-64 shrink-0"><TradesTape symbol={symbol} /></div>
        </div>
        <div className="w-72 shrink-0">
          <OrderTicket symbol={symbol} ticker={ticker} presetPrice={preset?.p} mfaEnabled={user?.mfa_enabled} mode={tradeMode} onModeChange={setTradeMode} onFilled={refreshAccount} />
        </div>
      </main>

      <CalcDialog open={dialog === "calc"} onOpenChange={(o) => setDialog(o ? "calc" : null)} />
      <JournalDialog open={dialog === "journal"} onOpenChange={(o) => setDialog(o ? "journal" : null)} symbol={symbol} />
      <VaultDialog open={dialog === "vault"} onOpenChange={(o) => { setDialog(o ? "vault" : null); if (!o) bumpSec(); }} />
      <RiskDialog open={dialog === "risk"} onOpenChange={(o) => setDialog(o ? "risk" : null)} onChanged={refreshAccount} />
      <SecurityDialog open={dialog === "security"} onOpenChange={(o) => { setDialog(o ? "security" : null); if (!o) bumpSec(); }} user={user} onChanged={() => { refreshUser(); bumpSec(); }} />
      <AuditDialog open={dialog === "audit"} onOpenChange={(o) => setDialog(o ? "audit" : null)} />
    </div>
  );
}

export default function Terminal() {
  return (
    <ExchangeProvider>
      <MarketStreamProvider>
        <TerminalInner />
      </MarketStreamProvider>
    </ExchangeProvider>
  );
}
