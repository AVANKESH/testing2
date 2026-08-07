import { useState } from "react";
import { useNavigate, Link } from "react-router-dom";
import { motion } from "framer-motion";
import { ChartLineUp, ShieldCheck, LockKey, ArrowRight } from "@phosphor-icons/react";
import { toast } from "sonner";
import { api, errMsg } from "@/lib/api";
import { useAuth } from "@/context/AuthContext";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

export default function AuthPage({ mode }) {
  const nav = useNavigate();
  const { setUser } = useAuth();
  const isLogin = mode === "login";

  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [name, setName] = useState("");
  const [mfaCode, setMfaCode] = useState("");
  const [needMfa, setNeedMfa] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  const submit = async (e) => {
    e.preventDefault();
    setError("");
    setLoading(true);
    try {
      if (isLogin) {
        const { data } = await api.login({ email, password, mfa_code: needMfa ? mfaCode : undefined });
        if (data.mfa_required) {
          setNeedMfa(true);
          setLoading(false);
          toast.info("Enter your 6-digit authenticator code");
          return;
        }
        setUser(data.user);
        toast.success("Signed in");
        nav("/");
      } else {
        const { data } = await api.register({ email, password, name: name || "Trader" });
        setUser(data.user);
        toast.success("Account created — $100k paper balance funded");
        nav("/");
      }
    } catch (err) {
      setError(errMsg(err.response?.data?.detail, err.message));
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="h-full w-full flex bg-appbg text-white overflow-auto">
      {/* left brand rail */}
      <div className="hidden lg:flex flex-col justify-between w-[46%] border-r border-white/10 p-12 grid-noise relative">
        <div className="flex items-center gap-3">
          <div className="h-9 w-9 grid place-items-center bg-volt/15 border border-volt/40 rounded-sm">
            <ChartLineUp size={20} weight="bold" className="text-volt" />
          </div>
          <div>
            <div className="font-black tracking-tight text-lg leading-none">QUANTDESK</div>
            <div className="overline mt-1">Derivatives Terminal</div>
          </div>
        </div>

        <div className="max-w-md">
          <motion.h1
            initial={{ opacity: 0, y: 12 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.5 }}
            className="text-4xl font-black tracking-tight leading-[1.05]"
          >
            Trade crypto derivatives with an
            <span className="text-volt"> institutional edge.</span>
          </motion.h1>
          <p className="mt-4 mt-4 text-txtsec text-sm leading-relaxed">
            Real-time L2 depth, multi-timeframe charts, a hard pre-trade risk engine, and an
            encrypted broker-key vault. Delta Exchange live data, paper &amp; live execution.
          </p>
          <div className="mt-8 space-y-3">
            {[
              ["AES-256-GCM key vault", ShieldCheck],
              ["TOTP MFA-gated live trading", LockKey],
              ["Pre-trade risk gate + kill-switch", ChartLineUp],
            ].map(([label, Icon]) => (
              <div key={label} className="flex items-center gap-3 text-sm text-txtsec">
                <Icon size={16} className="text-buy" weight="bold" />
                <span className="mono text-xs">{label}</span>
              </div>
            ))}
          </div>
        </div>

        <div className="mono text-[10px] text-txtmuted leading-relaxed">
          $ system.status<br />
          &gt; feed: <span className="text-buy">DELTA.LIVE</span> · region: ap-south-1 · latency p95 ~148ms
        </div>
      </div>

      {/* right form */}
      <div className="flex-1 grid place-items-center p-6">
        <motion.form
          onSubmit={submit}
          initial={{ opacity: 0, y: 10 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.35 }}
          className="w-full max-w-sm panel p-7 rounded-sm"
          data-testid="auth-form"
        >
          <div className="lg:hidden flex items-center gap-2 mb-6">
            <ChartLineUp size={22} weight="bold" className="text-volt" />
            <span className="font-black tracking-tight">QUANTDESK</span>
          </div>

          <h2 className="text-2xl font-bold tracking-tight">
            {isLogin ? (needMfa ? "Two-factor auth" : "Welcome back") : "Create account"}
          </h2>
          <p className="text-txtsec text-xs mt-1 mono">
            {isLogin
              ? needMfa
                ? "Open your authenticator app"
                : "Sign in to your terminal"
              : "Start with a funded paper account"}
          </p>

          <div className="mt-6 space-y-3">
            {needMfa ? (
              <div>
                <label className="overline">Authenticator code</label>
                <Input
                  data-testid="mfa-code-input"
                  autoFocus
                  inputMode="numeric"
                  maxLength={6}
                  value={mfaCode}
                  onChange={(e) => setMfaCode(e.target.value.replace(/\D/g, ""))}
                  placeholder="123456"
                  className="mono tracking-[0.4em] text-center text-lg bg-black/40 border-white/15 mt-1"
                />
              </div>
            ) : (
              <>
                {!isLogin && (
                  <div>
                    <label className="overline">Display name</label>
                    <Input
                      data-testid="name-input"
                      value={name}
                      onChange={(e) => setName(e.target.value)}
                      placeholder="Alex Trader"
                      className="mono bg-black/40 border-white/15 mt-1"
                    />
                  </div>
                )}
                <div>
                  <label className="overline">Email</label>
                  <Input
                    data-testid="email-input"
                    type="email"
                    required
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    placeholder="you@desk.io"
                    className="mono bg-black/40 border-white/15 mt-1"
                  />
                </div>
                <div>
                  <label className="overline">Password</label>
                  <Input
                    data-testid="password-input"
                    type="password"
                    required
                    minLength={8}
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    placeholder="••••••••"
                    className="mono bg-black/40 border-white/15 mt-1"
                  />
                </div>
              </>
            )}
          </div>

          {error && (
            <div
              data-testid="auth-error"
              className="mt-3 text-xs mono text-sell bg-sell/10 border border-sell/30 px-3 py-2 rounded-sm"
            >
              {error}
            </div>
          )}

          <Button
            data-testid="auth-submit-btn"
            type="submit"
            disabled={loading}
            className="w-full mt-5 bg-volt hover:bg-volt/90 text-white font-bold rounded-sm h-11 transition-colors"
          >
            {loading ? "…" : isLogin ? (needMfa ? "Verify & enter" : "Sign in") : "Create account"}
            {!loading && <ArrowRight size={16} weight="bold" className="ml-1" />}
          </Button>

          {!needMfa && (
            <div className="mt-5 text-center text-xs text-txtsec mono">
              {isLogin ? (
                <>
                  No account?{" "}
                  <Link to="/register" className="text-volt hover:underline" data-testid="go-register">
                    Register
                  </Link>
                </>
              ) : (
                <>
                  Have an account?{" "}
                  <Link to="/login" className="text-volt hover:underline" data-testid="go-login">
                    Sign in
                  </Link>
                </>
              )}
            </div>
          )}
          {isLogin && !needMfa && (
            <div className="mt-4 text-[10px] text-txtmuted mono text-center border-t border-white/10 pt-3">
              demo · owner@quantdesk.io / QuantDesk!2026
            </div>
          )}
        </motion.form>
      </div>
    </div>
  );
}
