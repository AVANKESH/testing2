// Pure indicator math for the charting engine. Inputs are candle arrays
// [{time, open, high, low, close, volume}]. Outputs are lightweight-charts
// series data [{time, value}] (nulls dropped) unless noted.

export function heikinAshi(candles) {
  const out = [];
  let prev = null;
  for (const c of candles) {
    const close = (c.open + c.high + c.low + c.close) / 4;
    const open = prev ? (prev.open + prev.close) / 2 : (c.open + c.close) / 2;
    const high = Math.max(c.high, open, close);
    const low = Math.min(c.low, open, close);
    const ha = { time: c.time, open, high, low, close };
    out.push(ha);
    prev = ha;
  }
  return out;
}

export function sma(candles, period) {
  const out = [];
  let sum = 0;
  for (let i = 0; i < candles.length; i++) {
    sum += candles[i].close;
    if (i >= period) sum -= candles[i - period].close;
    if (i >= period - 1) out.push({ time: candles[i].time, value: sum / period });
  }
  return out;
}

export function ema(candles, period) {
  const out = [];
  const k = 2 / (period + 1);
  let prev = null;
  for (let i = 0; i < candles.length; i++) {
    const price = candles[i].close;
    prev = prev == null ? price : price * k + prev * (1 - k);
    if (i >= period - 1) out.push({ time: candles[i].time, value: prev });
  }
  return out;
}

export function bollinger(candles, period = 20, mult = 2) {
  const upper = [], basis = [], lower = [];
  for (let i = period - 1; i < candles.length; i++) {
    const slice = candles.slice(i - period + 1, i + 1);
    const mean = slice.reduce((s, c) => s + c.close, 0) / period;
    const variance = slice.reduce((s, c) => s + (c.close - mean) ** 2, 0) / period;
    const sd = Math.sqrt(variance);
    const t = candles[i].time;
    basis.push({ time: t, value: mean });
    upper.push({ time: t, value: mean + mult * sd });
    lower.push({ time: t, value: mean - mult * sd });
  }
  return { upper, basis, lower };
}

export function vwap(candles) {
  const out = [];
  let cumPV = 0, cumV = 0;
  for (const c of candles) {
    const tp = (c.high + c.low + c.close) / 3;
    const v = c.volume || 1;
    cumPV += tp * v;
    cumV += v;
    out.push({ time: c.time, value: cumPV / cumV });
  }
  return out;
}

export function rsi(candles, period = 14) {
  const out = [];
  let gain = 0, loss = 0;
  for (let i = 1; i < candles.length; i++) {
    const diff = candles[i].close - candles[i - 1].close;
    const g = Math.max(diff, 0), l = Math.max(-diff, 0);
    if (i <= period) {
      gain += g; loss += l;
      if (i === period) {
        gain /= period; loss /= period;
        out.push({ time: candles[i].time, value: 100 - 100 / (1 + gain / (loss || 1e-9)) });
      }
    } else {
      gain = (gain * (period - 1) + g) / period;
      loss = (loss * (period - 1) + l) / period;
      out.push({ time: candles[i].time, value: 100 - 100 / (1 + gain / (loss || 1e-9)) });
    }
  }
  return out;
}

function emaSeries(values, period) {
  const k = 2 / (period + 1);
  let prev = null;
  return values.map((v) => {
    prev = prev == null ? v.value : v.value * k + prev * (1 - k);
    return { time: v.time, value: prev };
  });
}

export function macd(candles, fast = 12, slow = 26, signalP = 9) {
  const ef = ema(candles, fast);
  const es = ema(candles, slow);
  const map = new Map(ef.map((d) => [d.time, d.value]));
  const macdLine = [];
  for (const d of es) {
    if (map.has(d.time)) macdLine.push({ time: d.time, value: map.get(d.time) - d.value });
  }
  const signal = emaSeries(macdLine, signalP);
  const sigMap = new Map(signal.map((d) => [d.time, d.value]));
  const hist = macdLine
    .filter((d) => sigMap.has(d.time))
    .map((d) => ({ time: d.time, value: d.value - sigMap.get(d.time),
                   color: d.value - sigMap.get(d.time) >= 0 ? "rgba(0,230,118,0.5)" : "rgba(255,59,48,0.5)" }));
  return { macdLine, signal, hist };
}
