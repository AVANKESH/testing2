export const fmt = (n, d = 2) =>
  n == null || isNaN(n)
    ? "—"
    : Number(n).toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });

export const fmtPrice = (n) => {
  if (n == null || isNaN(n)) return "—";
  const a = Math.abs(n);
  const d = a >= 1000 ? 1 : a >= 1 ? 2 : a >= 0.01 ? 4 : 6;
  return Number(n).toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });
};

export const fmtUsd = (n, d = 2) => (n == null || isNaN(n) ? "—" : `$${fmt(n, d)}`);

export const signColor = (n) => (n > 0 ? "text-buy" : n < 0 ? "text-sell" : "text-txtsec");

export const fmtTime = (ts) => {
  if (ts == null || ts === "") return "";
  let ms;
  if (typeof ts === "number" || /^\d+$/.test(String(ts))) {
    let n = Number(ts);
    // detect unit by magnitude and normalize to milliseconds
    if (n < 1e11) n *= 1000;          // seconds -> ms
    else if (n >= 1e14 && n < 1e17) n /= 1000;   // microseconds -> ms
    else if (n >= 1e17) n /= 1e6;     // nanoseconds -> ms
    ms = n;
  } else {
    ms = Date.parse(ts);              // ISO string
  }
  const d = new Date(ms);
  return isNaN(d) ? "" : d.toLocaleTimeString("en-US", { hour12: false });
};

export const fmtAgo = (iso) => {
  if (!iso) return "never";
  const d = new Date(iso);
  if (isNaN(d)) return "never";
  const s = Math.floor((Date.now() - d.getTime()) / 1000);
  if (s < 0) return "just now";
  if (s < 60) return `${s}s ago`;
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  return `${Math.floor(s / 86400)}d ago`;
};
