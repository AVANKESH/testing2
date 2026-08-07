import { useEffect, useState, useCallback } from "react";
import { api } from "@/lib/api";
import { fmtAgo } from "@/lib/format";
import {
  ShieldCheck, ShieldWarning, Key, PlugsConnected, CheckCircle, XCircle,
  WarningCircle, LockKey, LockKeyOpen,
} from "@phosphor-icons/react";

const STALE_MS = 10 * 60 * 1000; // a verified key older than this is considered stale
const olderThan = (iso, ms) => {
  if (!iso) return true;
  const d = new Date(iso);
  return isNaN(d) || Date.now() - d.getTime() > ms;
};

const Pill = ({ testid, Icon, label, value, cls, onClick, title }) => (
  <button
    type="button"
    onClick={onClick}
    title={title}
    data-testid={testid}
    className={`flex items-center gap-1.5 px-2 py-0.5 rounded-sm border transition-colors ${cls} ${onClick ? "hover:brightness-125 cursor-pointer" : "cursor-default"}`}
  >
    <Icon size={12} weight="fill" />
    <span className="overline opacity-70">{label}</span>
    <span className="mono text-[10px] font-semibold">{value}</span>
  </button>
);

export default function SecurityStrip({ user, mode, onOpenVault, onOpenSecurity, reloadSignal }) {
  const [keys, setKeys] = useState([]);

  const load = useCallback(async () => {
    try { const { data } = await api.keys(); setKeys(data.keys || []); } catch {}
  }, []);

  useEffect(() => {
    load();
    const id = setInterval(load, 15000);
    return () => clearInterval(id);
  }, [load, reloadSignal]);

  const mfaOn = !!user?.mfa_enabled;
  const activeKeys = keys.filter((k) => k.status === "active");
  const verified = keys.filter((k) => k.last_test_ok === true);
  const anyFailed = keys.some((k) => k.last_test_ok === false);
  const lastValidatedIso = verified
    .map((k) => k.last_tested_at)
    .filter(Boolean)
    .sort()
    .slice(-1)[0];

  // staleness: a previously-verified key whose last successful test is old
  const staleVerified = verified.some((k) => olderThan(k.last_tested_at, STALE_MS));
  // subtle warning when a key is invalid OR verification has gone stale
  const warn = anyFailed || staleVerified;

  // connection health
  const health = verified.length
    ? (staleVerified
      ? { label: "Stale", cls: "text-warn border-warn/40 bg-warn/10", Icon: WarningCircle }
      : { label: "Healthy", cls: "text-buy border-buy/40 bg-buy/10", Icon: CheckCircle })
    : anyFailed
      ? { label: "Failed", cls: "text-sell border-sell/40 bg-sell/10", Icon: XCircle }
      : activeKeys.length
        ? { label: "Untested", cls: "text-warn border-warn/40 bg-warn/10", Icon: WarningCircle }
        : { label: "No key", cls: "text-txtmuted border-white/15 bg-white/5", Icon: WarningCircle };

  // overall live-readiness
  const liveReady = mfaOn && verified.length > 0;
  const reasons = [];
  if (!mfaOn) reasons.push("Enable MFA");
  if (verified.length === 0) reasons.push("Add & verify a Delta key");
  const overall = liveReady
    ? { label: "LIVE-READY", cls: "text-buy border-buy/50 bg-buy/15", Icon: ShieldCheck }
    : { label: "PAPER-ONLY", cls: "text-warn border-warn/50 bg-warn/15", Icon: ShieldWarning };

  const modeLive = mode === "live";

  const recheck = useCallback(async () => {
    try { await api.healthCheckKeys(); } catch {}
    load();
  }, [load]);

  return (
    <div
      className="h-8 shrink-0 flex items-center justify-between gap-2 px-3 bg-black/30 border-b border-white/10 overflow-x-auto"
      data-testid="security-strip"
    >
      <div className="flex items-center gap-1.5">
        <span className="overline text-txtmuted hidden md:inline mr-1">SECURITY</span>

        <Pill
          testid="sec-mfa"
          Icon={mfaOn ? LockKey : LockKeyOpen}
          label="MFA"
          value={mfaOn ? "ON" : "OFF"}
          cls={mfaOn ? "text-buy border-buy/40 bg-buy/10" : "text-warn border-warn/40 bg-warn/10"}
          onClick={onOpenSecurity}
          title={mfaOn ? "Two-factor authentication enabled" : "Enable MFA to trade live"}
        />

        <Pill
          testid="sec-apikey"
          Icon={Key}
          label="KEY"
          value={activeKeys.length ? `${activeKeys.length} active` : "none"}
          cls={activeKeys.length ? "text-txtsec border-white/15 bg-white/5" : "text-txtmuted border-white/15 bg-white/5"}
          onClick={onOpenVault}
          title="Manage broker API keys in the Vault"
        />

        <Pill
          testid="sec-connection"
          Icon={health.Icon}
          label="CONN"
          value={health.label}
          cls={health.cls}
          onClick={onOpenVault}
          title="Broker connection health (last connectivity test)"
        />

        <Pill
          testid="sec-validation"
          Icon={PlugsConnected}
          label="VERIFIED"
          value={lastValidatedIso ? fmtAgo(lastValidatedIso) : "never"}
          cls={lastValidatedIso ? "text-txtsec border-white/15 bg-white/5" : "text-txtmuted border-white/15 bg-white/5"}
          onClick={onOpenVault}
          title="Time of the last successful key validation"
        />

        <Pill
          testid="sec-mode"
          Icon={modeLive ? ShieldWarning : ShieldCheck}
          label="MODE"
          value={modeLive ? "LIVE" : "PAPER"}
          cls={modeLive ? "text-warn border-warn/50 bg-warn/15" : "text-volt border-volt/40 bg-volt/10"}
          title={modeLive ? "Orders route to the live broker" : "Orders use the paper engine"}
        />
      </div>

      <div className="flex items-center gap-1.5 shrink-0">
        {warn && (
          <button
            type="button"
            onClick={recheck}
            data-testid="sec-warning"
            title={anyFailed
              ? "A broker key failed validation — click to re-check now"
              : "Key validation is stale — click to re-check now"}
            className="flex items-center gap-1 px-1.5 py-0.5 rounded-sm border border-warn/50 bg-warn/10 text-warn animate-pulse hover:brightness-125"
          >
            <WarningCircle size={12} weight="fill" />
            <span className="overline">{anyFailed ? "KEY ISSUE" : "STALE"}</span>
          </button>
        )}
        <Pill
          testid="sec-overall"
          Icon={overall.Icon}
          label="STATUS"
          value={overall.label}
          cls={overall.cls}
          onClick={liveReady ? undefined : onOpenSecurity}
          title={liveReady ? "Account is ready for live trading" : `Not live-ready — ${reasons.join(" · ")}`}
        />
      </div>
    </div>
  );
}
