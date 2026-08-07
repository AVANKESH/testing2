import { useEffect, useState } from "react";
import { toast } from "sonner";
import { api, errMsg } from "@/lib/api";
import { fmtAgo } from "@/lib/format";
import {
  Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import {
  Trash, PlugsConnected, Plus, Copy, ArrowsClockwise, CheckCircle, XCircle,
  WarningCircle, ShieldCheck, X,
} from "@phosphor-icons/react";

const box = "mono text-xs bg-black/40 border-white/15 h-9";
const overline = "overline";

/* health badge for a vault key's last connectivity test */
function HealthBadge({ k }) {
  const state = k.last_test_ok === true ? "ok" : k.last_test_ok === false ? "fail" : "untested";
  const cfg = {
    ok: { Icon: CheckCircle, cls: "text-buy border-buy/40 bg-buy/10", label: "Healthy" },
    fail: { Icon: XCircle, cls: "text-sell border-sell/40 bg-sell/10", label: "Failed" },
    untested: { Icon: WarningCircle, cls: "text-warn border-warn/40 bg-warn/10", label: "Untested" },
  }[state];
  const { Icon } = cfg;
  return (
    <span className={`inline-flex items-center gap-1 mono text-[10px] px-1.5 py-0.5 rounded-sm border ${cfg.cls}`}
      data-testid={`key-health-${k.id}`}>
      <Icon size={11} weight="fill" /> {cfg.label}
    </span>
  );
}

/* ---------------- Vault ---------------- */
export function VaultDialog({ open, onOpenChange }) {
  const [keys, setKeys] = useState([]);
  const [form, setForm] = useState({ label: "", api_key: "", api_secret: "" });
  const [busy, setBusy] = useState(false);
  const [testing, setTesting] = useState(null);
  const [rotateId, setRotateId] = useState(null);
  const [rotateForm, setRotateForm] = useState({ api_key: "", api_secret: "" });
  const [rotating, setRotating] = useState(false);

  const load = async () => {
    try {
      const { data } = await api.keys();
      setKeys(data.keys);
    } catch {}
  };
  useEffect(() => { if (open) load(); }, [open]);

  const add = async () => {
    if (!form.label || !form.api_key || !form.api_secret) return toast.error("Fill all fields");
    setBusy(true);
    try {
      await api.addKey({ ...form, broker_code: "delta" });
      toast.success("Key encrypted & stored");
      setForm({ label: "", api_key: "", api_secret: "" });
      load();
    } catch (e) { toast.error(errMsg(e.response?.data?.detail, e.message)); }
    finally { setBusy(false); }
  };

  const test = async (id) => {
    setTesting(id);
    toast.loading("Testing connectivity…", { id: "t" });
    try {
      const { data } = await api.testKey(id);
      toast[data.ok ? "success" : "error"](data.message, { id: "t" });
      await load();
    } catch (e) { toast.error(errMsg(e.response?.data?.detail, e.message), { id: "t" }); }
    finally { setTesting(null); }
  };

  const openRotate = (id) => {
    setRotateId(id === rotateId ? null : id);
    setRotateForm({ api_key: "", api_secret: "" });
  };

  const rotate = async (id) => {
    if (!rotateForm.api_secret) return toast.error("New API secret required");
    setRotating(true);
    toast.loading("Rotating & re-testing…", { id: "r" });
    try {
      const { data } = await api.rotateKey(id, {
        api_secret: rotateForm.api_secret,
        api_key: rotateForm.api_key || undefined,
      });
      toast[data.test?.ok ? "success" : "error"](
        `Key rotated · ${data.test?.ok ? "verified" : data.test?.message || "verification failed"}`,
        { id: "r" });
      setRotateId(null);
      setRotateForm({ api_key: "", api_secret: "" });
      await load();
    } catch (e) { toast.error(errMsg(e.response?.data?.detail, e.message), { id: "r" }); }
    finally { setRotating(false); }
  };

  const revoke = async (id) => {
    try { await api.revokeKey(id); toast.success("Key revoked"); load(); }
    catch (e) { toast.error(errMsg(e.response?.data?.detail, e.message)); }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="bg-panel border-white/15 text-white max-w-lg" data-testid="vault-dialog">
        <DialogHeader>
          <DialogTitle className="tracking-tight flex items-center gap-2">
            <ShieldCheck size={18} className="text-volt" /> Broker Credential Vault
          </DialogTitle>
          <DialogDescription className="mono text-xs text-txtsec">
            Secrets are AES-256-GCM encrypted at rest and never returned in plaintext.
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-2 max-h-72 overflow-auto">
          {keys.length === 0 && <div className="mono text-xs text-txtmuted py-3 text-center">— no keys stored —</div>}
          {keys.map((k) => (
            <div key={k.id} className="border border-white/10 rounded-sm px-3 py-2 space-y-2" data-testid={`vault-key-${k.id}`}>
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0">
                  <div className="mono text-xs font-semibold truncate">
                    {k.label} <span className="text-txtmuted">· {k.broker_code}/{k.env}</span>
                  </div>
                  <div className="mono text-[10px] text-txtmuted mt-0.5">{k.key_masked}</div>
                  <div className="flex flex-wrap items-center gap-1 mt-1">
                    {(k.permissions || []).map((p) => (
                      <span key={p} className="mono text-[9px] uppercase px-1 py-0.5 rounded-sm bg-white/5 text-txtsec border border-white/10">{p}</span>
                    ))}
                  </div>
                </div>
                <div className="flex items-center gap-1 shrink-0">
                  <HealthBadge k={k} />
                </div>
              </div>

              {/* connection health + validation results */}
              <div className="flex items-center justify-between gap-2 border-t border-white/5 pt-1.5">
                <div className="mono text-[10px] text-txtmuted space-y-0.5">
                  <div data-testid={`key-lasttest-${k.id}`}>
                    last test: <span className={k.last_test_ok === true ? "text-buy" : k.last_test_ok === false ? "text-sell" : "text-warn"}>{fmtAgo(k.last_tested_at)}</span>
                    {k.rotated_at && <span> · rotated {fmtAgo(k.rotated_at)}</span>}
                  </div>
                  {k.last_test_ok === false && k.last_test_msg && (
                    <div className="text-sell truncate max-w-[280px]" data-testid={`key-testmsg-${k.id}`} title={k.last_test_msg}>↳ {k.last_test_msg}</div>
                  )}
                </div>
                <div className="flex gap-1 shrink-0">
                  <button onClick={() => test(k.id)} disabled={testing === k.id} title="Re-test connectivity"
                    className="p-1.5 text-txtsec hover:text-volt transition-colors disabled:opacity-40" data-testid={`test-key-${k.id}`}>
                    <PlugsConnected size={15} className={testing === k.id ? "animate-pulse" : ""} />
                  </button>
                  <button onClick={() => openRotate(k.id)} title="Rotate key"
                    className={`p-1.5 transition-colors ${rotateId === k.id ? "text-volt" : "text-txtsec hover:text-volt"}`} data-testid={`rotate-key-${k.id}`}>
                    <ArrowsClockwise size={15} />
                  </button>
                  <button onClick={() => revoke(k.id)} title="Revoke key"
                    className="p-1.5 text-txtsec hover:text-sell transition-colors" data-testid={`revoke-key-${k.id}`}>
                    <Trash size={15} />
                  </button>
                </div>
              </div>

              {/* inline rotate form */}
              {rotateId === k.id && (
                <div className="border-t border-white/10 pt-2 space-y-2" data-testid={`rotate-form-${k.id}`}>
                  <div className="flex items-center justify-between">
                    <div className="overline">Rotate credential</div>
                    <button onClick={() => setRotateId(null)} className="text-txtmuted hover:text-white"><X size={12} /></button>
                  </div>
                  <Input placeholder="New API Key (optional — keep current if blank)" className={box}
                    value={rotateForm.api_key} onChange={(e) => setRotateForm({ ...rotateForm, api_key: e.target.value })}
                    data-testid={`rotate-apikey-${k.id}`} />
                  <Input placeholder="New API Secret" type="password" className={box}
                    value={rotateForm.api_secret} onChange={(e) => setRotateForm({ ...rotateForm, api_secret: e.target.value })}
                    data-testid={`rotate-secret-${k.id}`} />
                  <Button onClick={() => rotate(k.id)} disabled={rotating}
                    className="w-full bg-volt hover:bg-volt/90 h-8 rounded-sm mono text-xs" data-testid={`rotate-submit-${k.id}`}>
                    <ArrowsClockwise size={13} weight="bold" className="mr-1" /> Rotate &amp; Re-test
                  </Button>
                </div>
              )}
            </div>
          ))}
        </div>

        <div className="border-t border-white/10 pt-3 space-y-2">
          <div className="overline">Add Delta Exchange Key</div>
          <Input placeholder="Label (e.g. Delta Testnet)" className={box} value={form.label} onChange={(e) => setForm({ ...form, label: e.target.value })} data-testid="key-label-input" />
          <Input placeholder="API Key" className={box} value={form.api_key} onChange={(e) => setForm({ ...form, api_key: e.target.value })} data-testid="key-api-input" />
          <Input placeholder="API Secret" type="password" className={box} value={form.api_secret} onChange={(e) => setForm({ ...form, api_secret: e.target.value })} data-testid="key-secret-input" />
          <Button onClick={add} disabled={busy} className="w-full bg-volt hover:bg-volt/90 h-9 rounded-sm mono text-xs" data-testid="add-key-btn">
            <Plus size={14} weight="bold" className="mr-1" /> Encrypt &amp; Store
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}

/* ---------------- Risk ---------------- */
export function RiskDialog({ open, onOpenChange, onChanged }) {
  const [r, setR] = useState(null);
  const fields = [
    ["max_order_notional", "Max Order Notional ($)"],
    ["max_position_qty", "Max Position Qty"],
    ["max_leverage", "Max Leverage (x)"],
    ["max_open_orders", "Max Open Orders"],
    ["daily_loss_cap", "Daily Loss Cap ($)"],
    ["max_consecutive_losses", "Max Consecutive Losses"],
    ["daily_profit_target", "Daily Profit Target ($)"],
    ["max_drawdown", "Max Drawdown ($)"],
  ];
  const load = async () => { try { const { data } = await api.risk(); setR(data.risk); } catch {} };
  useEffect(() => { if (open) load(); }, [open]);

  const save = async () => {
    try {
      await api.updateRisk({
        max_order_notional: Number(r.max_order_notional), max_position_qty: Number(r.max_position_qty),
        max_leverage: Number(r.max_leverage), max_open_orders: Number(r.max_open_orders),
        daily_loss_cap: Number(r.daily_loss_cap), max_consecutive_losses: Number(r.max_consecutive_losses),
        daily_profit_target: Number(r.daily_profit_target || 0), max_drawdown: Number(r.max_drawdown || 0),
        auto_sl: !!r.auto_sl, auto_sl_pct: Number(r.auto_sl_pct || 1),
        kill_switch: !!r.kill_switch,
      });
      toast.success("Risk profile updated");
      onChanged?.();
    } catch (e) { toast.error(errMsg(e.response?.data?.detail, e.message)); }
  };

  const kill = async () => {
    try { const { data } = await api.killSwitch(); toast.error(data.message); load(); onChanged?.(); }
    catch (e) { toast.error(errMsg(e.response?.data?.detail, e.message)); }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="bg-panel border-white/15 text-white max-w-lg" data-testid="risk-dialog">
        <DialogHeader>
          <DialogTitle className="tracking-tight">Pre-Trade Risk Engine</DialogTitle>
          <DialogDescription className="mono text-xs text-txtsec">Every order is gated by these hard limits.</DialogDescription>
        </DialogHeader>
        {r && (
          <>
            <div className="grid grid-cols-2 gap-3">
              {fields.map(([k, label]) => (
                <div key={k}>
                  <label className={overline}>{label}</label>
                  <Input className={`${box} mt-1`} value={r[k] ?? ""} onChange={(e) => setR({ ...r, [k]: e.target.value })} data-testid={`risk-${k}`} />
                </div>
              ))}
            </div>
            <div className="flex items-center justify-between border border-white/10 rounded-sm px-3 py-2 mono text-xs">
              <span className="flex items-center gap-2">Auto Stop-Loss on every entry
                <Input className="mono text-xs bg-black/40 border-white/15 h-7 w-16" value={r.auto_sl_pct ?? 1}
                  onChange={(e) => setR({ ...r, auto_sl_pct: e.target.value })} data-testid="auto-sl-pct" />
                <span className="text-txtmuted">%</span>
              </span>
              <Switch checked={!!r.auto_sl} onCheckedChange={(v) => setR({ ...r, auto_sl: v })} data-testid="auto-sl-toggle" />
            </div>
            <div className={`flex items-center justify-between border rounded-sm px-3 py-2 mono text-xs ${r.kill_switch ? "border-sell/50 bg-sell/10" : "border-white/10"}`}>
              <span>Kill-switch: <span className={r.kill_switch ? "text-sell" : "text-buy"}>{r.kill_switch ? "ENGAGED" : "disarmed"}</span></span>
            </div>
            <div className="flex gap-2">
              <Button onClick={save} className="flex-1 bg-volt hover:bg-volt/90 h-9 rounded-sm mono text-xs" data-testid="save-risk-btn">Save Limits</Button>
              <Button onClick={kill} className="flex-1 bg-sell hover:bg-sell/90 h-9 rounded-sm mono text-xs font-bold" data-testid="kill-switch-btn">ENGAGE KILL-SWITCH</Button>
            </div>
          </>
        )}
      </DialogContent>
    </Dialog>
  );
}

/* ---------------- Security / MFA ---------------- */
export function SecurityDialog({ open, onOpenChange, user, onChanged }) {
  const [step, setStep] = useState("idle");
  const [secret, setSecret] = useState("");
  const [uri, setUri] = useState("");
  const [code, setCode] = useState("");

  useEffect(() => { if (!open) { setStep("idle"); setCode(""); } }, [open]);

  const setup = async () => {
    try { const { data } = await api.mfaSetup(); setSecret(data.secret); setUri(data.otpauth_uri); setStep("verify"); }
    catch (e) { toast.error(errMsg(e.response?.data?.detail, e.message)); }
  };
  const enable = async () => {
    try { await api.mfaEnable(code); toast.success("MFA enabled — live trading unlocked"); setStep("idle"); onChanged?.(); }
    catch (e) { toast.error(errMsg(e.response?.data?.detail, e.message)); }
  };
  const disable = async () => {
    try { await api.mfaDisable(code); toast.success("MFA disabled"); setCode(""); onChanged?.(); }
    catch (e) { toast.error(errMsg(e.response?.data?.detail, e.message)); }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="bg-panel border-white/15 text-white max-w-md" data-testid="security-dialog">
        <DialogHeader>
          <DialogTitle className="tracking-tight">Security · Two-Factor Auth</DialogTitle>
          <DialogDescription className="mono text-xs text-txtsec">
            TOTP MFA is required to place live orders.
          </DialogDescription>
        </DialogHeader>

        {user?.mfa_enabled ? (
          <div className="space-y-3">
            <div className="mono text-xs text-buy border border-buy/30 bg-buy/10 rounded-sm px-3 py-2">✓ MFA is ENABLED</div>
            <label className={overline}>Enter code to disable</label>
            <Input className={box} maxLength={6} value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))} data-testid="mfa-disable-code" />
            <Button onClick={disable} className="w-full bg-sell/80 hover:bg-sell h-9 rounded-sm mono text-xs" data-testid="mfa-disable-btn">Disable MFA</Button>
          </div>
        ) : step === "idle" ? (
          <Button onClick={setup} className="w-full bg-volt hover:bg-volt/90 h-9 rounded-sm mono text-xs" data-testid="mfa-setup-btn">Set up authenticator</Button>
        ) : (
          <div className="space-y-3">
            <div className="mono text-[11px] text-txtsec">Add this secret to Google Authenticator / Authy:</div>
            <div className="flex items-center gap-2 border border-white/15 rounded-sm px-3 py-2 bg-black/40">
              <code className="mono text-sm text-volt break-all flex-1" data-testid="mfa-secret">{secret}</code>
              <button onClick={() => { navigator.clipboard.writeText(secret); toast.success("Copied"); }} className="text-txtsec hover:text-white"><Copy size={15} /></button>
            </div>
            <div className="mono text-[10px] text-txtmuted break-all">{uri}</div>
            <label className={overline}>Enter 6-digit code to confirm</label>
            <Input className={`${box} tracking-[0.3em] text-center`} maxLength={6} value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))} data-testid="mfa-enable-code" />
            <Button onClick={enable} className="w-full bg-buy hover:bg-buy/90 text-black h-9 rounded-sm mono text-xs font-bold" data-testid="mfa-enable-btn">Enable MFA</Button>
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}

/* ---------------- Position Size Calculator ---------------- */
export function CalcDialog({ open, onOpenChange }) {
  const [entry, setEntry] = useState("");
  const [stop, setStop] = useState("");
  const [risk, setRisk] = useState("100");
  const [tp, setTp] = useState("");
  const [res, setRes] = useState(null);

  const run = async () => {
    try {
      const { data } = await api.calc({ entry: Number(entry), stop: Number(stop),
        risk_amount: Number(risk), take_profit: tp ? Number(tp) : undefined });
      setRes(data);
    } catch (e) { toast.error(errMsg(e.response?.data?.detail, e.message)); }
  };

  const F = ({ label, v, set, tid }) => (
    <div>
      <label className="overline">{label}</label>
      <Input className="mono text-xs bg-black/40 border-white/15 h-9 mt-1" value={v} onChange={(e) => set(e.target.value)} data-testid={tid} />
    </div>
  );

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="bg-panel border-white/15 text-white max-w-md" data-testid="calc-dialog">
        <DialogHeader>
          <DialogTitle className="tracking-tight">Position Size Calculator</DialogTitle>
          <DialogDescription className="mono text-xs text-txtsec">Size a trade from your risk budget.</DialogDescription>
        </DialogHeader>
        <div className="grid grid-cols-2 gap-3">
          <F label="Entry" v={entry} set={setEntry} tid="calc-entry" />
          <F label="Stop" v={stop} set={setStop} tid="calc-stop" />
          <F label="Risk ($)" v={risk} set={setRisk} tid="calc-risk" />
          <F label="Take Profit (opt)" v={tp} set={setTp} tid="calc-tp" />
        </div>
        <Button onClick={run} className="w-full bg-volt hover:bg-volt/90 h-9 rounded-sm mono text-xs" data-testid="calc-run">Calculate</Button>
        {res && (
          <div className="mono text-xs border border-white/10 rounded-sm p-3 space-y-1" data-testid="calc-result">
            <div className="flex justify-between"><span className="text-txtsec">Position Qty</span><span className="text-volt">{res.qty}</span></div>
            <div className="flex justify-between"><span className="text-txtsec">Notional</span><span>${res.notional.toLocaleString()}</span></div>
            <div className="flex justify-between"><span className="text-txtsec">Risk / unit</span><span>{res.risk_per_unit}</span></div>
            {res.r_multiple_target != null && <div className="flex justify-between"><span className="text-txtsec">R:R Target</span><span className="text-buy">{res.r_multiple_target}R</span></div>}
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}

/* ---------------- Audit ---------------- */
export function AuditDialog({ open, onOpenChange }) {
  const [entries, setEntries] = useState([]);
  useEffect(() => {
    if (!open) return;
    api.audit().then((r) => setEntries(r.data.entries)).catch(() => {});
  }, [open]);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="bg-panel border-white/15 text-white max-w-2xl" data-testid="audit-dialog">
        <DialogHeader>
          <DialogTitle className="tracking-tight">Audit Log</DialogTitle>
          <DialogDescription className="mono text-xs text-txtsec">Append-only, hash-chained event trail.</DialogDescription>
        </DialogHeader>
        <div className="max-h-[60vh] overflow-auto">
          <table className="w-full mono text-[11px]">
            <thead className="text-txtmuted sticky top-0 bg-panel">
              <tr className="border-b border-white/10">
                {["Time", "Action", "Resource", "Hash"].map((h) => <th key={h} className="text-left px-2 py-1.5">{h}</th>)}
              </tr>
            </thead>
            <tbody>
              {entries.map((e) => (
                <tr key={e.id} className="border-b border-white/5">
                  <td className="px-2 py-1.5 text-txtmuted">{new Date(e.ts).toLocaleString("en-US", { hour12: false })}</td>
                  <td className="px-2 py-1.5 text-volt">{e.action}</td>
                  <td className="px-2 py-1.5 text-txtsec">{e.resource_type}</td>
                  <td className="px-2 py-1.5 text-txtmuted">{e.entry_hash?.slice(0, 10)}…</td>
                </tr>
              ))}
              {entries.length === 0 && <tr><td colSpan={4} className="text-center text-txtmuted py-8">— no events —</td></tr>}
            </tbody>
          </table>
        </div>
      </DialogContent>
    </Dialog>
  );
}
