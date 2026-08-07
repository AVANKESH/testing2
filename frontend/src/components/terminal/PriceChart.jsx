import { useEffect, useRef, useState, useCallback } from "react";
import {
  createChart, CandlestickSeries, BarSeries, LineSeries, AreaSeries, HistogramSeries,
} from "lightweight-charts";
import { api } from "@/lib/api";
import { useExchange } from "@/context/ExchangeContext";
import { fmtPrice, fmt } from "@/lib/format";
import { toast } from "sonner";
import * as ind from "@/lib/indicators";
import {
  MagnifyingGlass, CornersOut, CornersIn, Camera, Play, Pause, SkipForward,
  Path, Minus, TrashSimple, ChartBar,
} from "@phosphor-icons/react";

const RES = ["1m", "3m", "5m", "15m", "30m", "1h", "4h", "1d", "1w"];
const TYPES = [["candles", "Candles"], ["heikin_ashi", "Heikin-Ashi"], ["bars", "Bars"], ["line", "Line"], ["area", "Area"]];
const LINE_COLORS = { tp: "#00E676", sl: "#FF3B30", limit: "#007AFF", stop: "#FF9F0A", oco: "#A1A1AA" };
const roundPx = (p) => (Math.abs(p) >= 1 ? Math.round(p * 100) / 100 : Math.round(p * 1e6) / 1e6);
const OVERLAYS = [["ema9", "EMA 9"], ["ema21", "EMA 21"], ["sma50", "SMA 50"], ["bb", "Bollinger"], ["vwap", "VWAP"]];

function loadPrefs() {
  try { return JSON.parse(localStorage.getItem("qd_chart_prefs")) || {}; } catch { return {}; }
}

export default function PriceChart({
  symbol, ticker, positions = [], orders = [], onSelectSymbol,
  onPickPrice, onModifyOrder, onQuickTrade, onClosePosition, onReverse, onCancelAll,
}) {
  const wrapRef = useRef(null);
  const chartRef = useRef(null);
  const mainRef = useRef(null);
  const volRef = useRef(null);
  const overlayRef = useRef({});
  const lowerRef = useRef({});
  const candlesRef = useRef([]);
  const linesRef = useRef([]);
  const previewRef = useRef(null);
  const dragRef = useRef(null);
  const justDragged = useRef(false);
  const hitRef = useRef([]);
  const posRef = useRef(positions);
  const ordersRef = useRef(orders);
  posRef.current = positions; ordersRef.current = orders;

  const prefs = loadPrefs();
  const { exchange } = useExchange();
  const [res, setRes] = useState(prefs.res || "5m");
  const [chartType, setChartType] = useState(prefs.chartType || "candles");
  const [overlays, setOverlays] = useState(prefs.overlays || { ema9: true, ema21: false, sma50: false, bb: false, vwap: true });
  const [lowerStudy, setLowerStudy] = useState(prefs.lowerStudy || "none");
  const [source, setSource] = useState("");
  const [qty, setQty] = useState("0.1");
  const [menu, setMenu] = useState(null);
  const [full, setFull] = useState(false);
  const [drawMode, setDrawMode] = useState(null);
  const drawModeRef = useRef(drawMode); drawModeRef.current = drawMode;
  const [drawings, setDrawings] = useState([]);
  const pendingRef = useRef(null);
  const [replay, setReplay] = useState({ on: false, idx: 0, playing: false, speed: 4 });
  const replayRef = useRef(replay); replayRef.current = replay;
  const [search, setSearch] = useState(null); // {q, list}

  const symOrders = orders.filter((o) => o.symbol === symbol && ["WORKING", "HELD", "ACK", "PENDING"].includes(o.status));
  const pos = positions.find((p) => p.symbol === symbol);

  // save prefs
  useEffect(() => {
    localStorage.setItem("qd_chart_prefs", JSON.stringify({ res, chartType, overlays, lowerStudy }));
  }, [res, chartType, overlays, lowerStudy]);

  const visibleCandles = () => {
    const c = candlesRef.current;
    return replayRef.current.on ? c.slice(0, Math.max(2, replayRef.current.idx)) : c;
  };

  // ---- build chart once ----
  useEffect(() => {
    const chart = createChart(wrapRef.current, {
      layout: { background: { color: "#121212" }, textColor: "#A1A1AA", fontFamily: "JetBrains Mono", attributionLogo: false },
      grid: { vertLines: { color: "rgba(255,255,255,0.05)" }, horzLines: { color: "rgba(255,255,255,0.05)" } },
      rightPriceScale: { borderColor: "rgba(255,255,255,0.1)" },
      timeScale: { borderColor: "rgba(255,255,255,0.1)", timeVisible: true, secondsVisible: false },
      crosshair: { mode: 0 }, localization: { locale: "en-US" }, autoSize: true,
    });
    const vol = chart.addSeries(HistogramSeries, { priceFormat: { type: "volume" }, priceScaleId: "vol" });
    chart.priceScale("vol").applyOptions({ scaleMargins: { top: 0.85, bottom: 0 } });
    chartRef.current = chart; volRef.current = vol;
    chart.subscribeClick(onChartClick);
    let raf;
    const loop = () => { syncDrawings(); raf = requestAnimationFrame(loop); };
    raf = requestAnimationFrame(loop);
    return () => {
      cancelAnimationFrame(raf);
      try { chart.remove(); } catch {}
      chartRef.current = null; mainRef.current = null; volRef.current = null;
      overlayRef.current = {}; lowerRef.current = {}; linesRef.current = []; previewRef.current = null;
    };
  }, []); // eslint-disable-line

  // ---- (re)create main series on chartType change ----
  const mainStyle = (t) => t === "line" ? { color: "#007AFF", lineWidth: 2 }
    : t === "area" ? { lineColor: "#007AFF", topColor: "rgba(0,122,255,0.4)", bottomColor: "rgba(0,122,255,0.02)", lineWidth: 2 }
    : { upColor: "#00E676", downColor: "#FF3B30", wickUpColor: "#00E676", wickDownColor: "#FF3B30", borderVisible: false };
  const mainDef = (t) => t === "bars" ? BarSeries : t === "line" ? LineSeries : t === "area" ? AreaSeries : CandlestickSeries;

  const applyMainData = useCallback(() => {
    if (!mainRef.current) return;
    const c = visibleCandles();
    if (chartType === "line" || chartType === "area") {
      mainRef.current.setData(c.map((x) => ({ time: x.time, value: x.close })));
    } else if (chartType === "heikin_ashi") {
      mainRef.current.setData(ind.heikinAshi(c));
    } else {
      mainRef.current.setData(c.map((x) => ({ time: x.time, open: x.open, high: x.high, low: x.low, close: x.close })));
    }
    volRef.current.setData(c.map((x) => ({ time: x.time, value: x.volume, color: x.close >= x.open ? "rgba(0,230,118,0.35)" : "rgba(255,59,48,0.35)" })));
  }, [chartType]);

  useEffect(() => {
    if (!chartRef.current) return;
    if (mainRef.current) { try { chartRef.current.removeSeries(mainRef.current); } catch {} }
    mainRef.current = chartRef.current.addSeries(mainDef(chartType), mainStyle(chartType));
    applyMainData();
    drawIndicators();
    rebuildTradeLines();
    chartRef.current.timeScale().fitContent();
  }, [chartType]); // eslint-disable-line

  // ---- load candles ----
  useEffect(() => {
    let alive = true;
    const load = async () => {
      try {
        const { data } = await api.candles(symbol, res);
        if (!alive) return;
        setSource(data.source);
        candlesRef.current = data.candles;
        if (!mainRef.current && chartRef.current) {
          mainRef.current = chartRef.current.addSeries(mainDef(chartType), mainStyle(chartType));
        }
        if (!replayRef.current.on) { applyMainData(); drawIndicators(); rebuildTradeLines(); chartRef.current.timeScale().fitContent(); }
      } catch {}
    };
    load();
    const id = setInterval(() => { if (!replayRef.current.on) load(); }, 8000);
    return () => { alive = false; clearInterval(id); };
  }, [symbol, res, exchange]); // eslint-disable-line

  // ---- indicators ----
  const drawIndicators = useCallback(() => {
    const chart = chartRef.current; if (!chart) return;
    Object.values(overlayRef.current).forEach((s) => { try { chart.removeSeries(s); } catch {} });
    Object.values(lowerRef.current).forEach((s) => { try { chart.removeSeries(s); } catch {} });
    overlayRef.current = {}; lowerRef.current = {};
    const c = visibleCandles(); if (c.length < 5) return;

    const addLine = (key, data, color, width = 1) => {
      const s = chart.addSeries(LineSeries, { color, lineWidth: width, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false });
      s.setData(data); overlayRef.current[key] = s;
    };
    if (overlays.ema9) addLine("ema9", ind.ema(c, 9), "#FFD166");
    if (overlays.ema21) addLine("ema21", ind.ema(c, 21), "#EF476F");
    if (overlays.sma50) addLine("sma50", ind.sma(c, 50), "#06D6A0");
    if (overlays.vwap) addLine("vwap", ind.vwap(c), "#A78BFA", 2);
    if (overlays.bb) {
      const bb = ind.bollinger(c, 20, 2);
      addLine("bbu", bb.upper, "rgba(120,160,255,0.6)");
      addLine("bbb", bb.basis, "rgba(120,160,255,0.35)");
      addLine("bbl", bb.lower, "rgba(120,160,255,0.6)");
    }

    volRef.current.applyOptions({ visible: lowerStudy === "none" });
    if (lowerStudy === "rsi") {
      const s = chart.addSeries(LineSeries, { color: "#00E5FF", lineWidth: 1, priceScaleId: "lower", lastValueVisible: true });
      chart.priceScale("lower").applyOptions({ scaleMargins: { top: 0.78, bottom: 0 } });
      s.setData(ind.rsi(c, 14)); lowerRef.current.rsi = s;
    } else if (lowerStudy === "macd") {
      const m = ind.macd(c);
      const h = chart.addSeries(HistogramSeries, { priceScaleId: "lower", lastValueVisible: false });
      chart.priceScale("lower").applyOptions({ scaleMargins: { top: 0.78, bottom: 0 } });
      h.setData(m.hist); lowerRef.current.hist = h;
      const ml = chart.addSeries(LineSeries, { color: "#00E5FF", lineWidth: 1, priceScaleId: "lower", lastValueVisible: false });
      ml.setData(m.macdLine); lowerRef.current.macd = ml;
      const sg = chart.addSeries(LineSeries, { color: "#FF9F0A", lineWidth: 1, priceScaleId: "lower", lastValueVisible: false });
      sg.setData(m.signal); lowerRef.current.sig = sg;
    }
  }, [overlays, lowerStudy]); // eslint-disable-line

  useEffect(() => { drawIndicators(); }, [overlays, lowerStudy]); // eslint-disable-line

  // ---- trade lines (position + orders) ----
  const rebuildTradeLines = useCallback(() => {
    const m = mainRef.current; if (!m || dragRef.current) return;
    linesRef.current.forEach((l) => { try { m.removePriceLine(l); } catch {} });
    linesRef.current = []; hitRef.current = [];
    const P = posRef.current.find((p) => p.symbol === symbol);
    if (P) {
      const col = P.signed_qty > 0 ? "#00E676" : "#FF3B30";
      linesRef.current.push(m.createPriceLine({ price: P.avg_entry, color: col, lineWidth: 2, axisLabelVisible: true,
        title: `${P.signed_qty > 0 ? "LONG" : "SHORT"} ${fmt(P.qty, 3)} · ${P.unrealized_pnl >= 0 ? "+" : ""}${fmt(P.unrealized_pnl, 2)}` }));
    }
    ordersRef.current.filter((o) => o.symbol === symbol && ["WORKING", "HELD", "ACK", "PENDING"].includes(o.status)).forEach((o) => {
      const field = ["stop_market", "stop_limit", "trailing_stop"].includes(o.type) ? "trigger_price" : "price";
      const price = o[field]; if (!price) return;
      const kind = o.role === "tp" ? "tp" : o.role === "sl" ? "sl" : o.type.startsWith("stop") ? "stop" : o.type === "oco" ? "oco" : "limit";
      const color = LINE_COLORS[kind] || "#007AFF";
      const title = `${o.role === "tp" ? "TP" : o.role === "sl" ? "SL" : o.side.toUpperCase()} ${o.type.replace("_", " ")} ${fmt(o.qty, 3)}`;
      const line = m.createPriceLine({ price, color, lineWidth: 1, lineStyle: o.role === "sl" ? 2 : 0, axisLabelVisible: true, title });
      linesRef.current.push(line);
      hitRef.current.push({ id: o.id, field, price, line, title });
    });
  }, [symbol]);

  useEffect(() => { rebuildTradeLines(); },
    [JSON.stringify(symOrders.map((o) => [o.id, o.price, o.trigger_price, o.qty, o.status])), pos && `${pos.avg_entry}:${pos.qty}:${pos.unrealized_pnl}`, symbol]); // eslint-disable-line

  // ---- click: price pick or drawing ----
  const onPickRef = useRef(onPickPrice); useEffect(() => { onPickRef.current = onPickPrice; }, [onPickPrice]);
  function onChartClick(param) {
    if (justDragged.current || !param.point || !mainRef.current) return;
    const price = mainRef.current.coordinateToPrice(param.point.y);
    if (price == null) return;
    const dm = drawModeRef.current;
    if (dm === "hline") {
      setDrawings((d) => [...d, { id: Date.now(), type: "hline", price: Number(price), time: param.time }]);
      setDrawMode(null); return;
    }
    if (dm === "trend") {
      if (!pendingRef.current) { pendingRef.current = { time: param.time, price: Number(price) }; toast.info("Click the second point"); return; }
      const p1 = pendingRef.current;
      const p2 = { time: param.time, price: Number(price) };
      pendingRef.current = null;
      setDrawings((d) => [...d, { id: Date.now(), type: "trend", p1, p2 }]);
      setDrawMode(null); return;
    }
    setPreview(price);
    onPickRef.current?.(roundPx(Number(price)));
  }
  const setPreview = (price) => {
    if (previewRef.current) mainRef.current.removePriceLine(previewRef.current);
    previewRef.current = mainRef.current.createPriceLine({ price: Number(price), color: "#fff", lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title: "pick" });
  };

  // ---- drawings SVG sync ----
  const [svgLines, setSvgLines] = useState([]);
  const syncDrawings = () => {
    const chart = chartRef.current, m = mainRef.current; if (!chart || !m) return;
    const ts = chart.timeScale();
    const out = [];
    for (const d of drawingsRef.current) {
      if (d.type === "hline") {
        const y = m.priceToCoordinate(d.price); if (y == null) continue;
        out.push({ id: d.id, x1: 0, y1: y, x2: wrapRef.current.clientWidth, y2: y, c: "#FFD166" });
      } else {
        const x1 = ts.timeToCoordinate(d.p1.time), y1 = m.priceToCoordinate(d.p1.price);
        const x2 = ts.timeToCoordinate(d.p2.time), y2 = m.priceToCoordinate(d.p2.price);
        if (x1 == null || x2 == null || y1 == null || y2 == null) continue;
        out.push({ id: d.id, x1, y1, x2, y2, c: "#00E5FF" });
      }
    }
    setSvgLines(out);
  };
  const drawingsRef = useRef(drawings); drawingsRef.current = drawings;

  // ---- drag-to-modify ----
  const yToPrice = (clientY) => mainRef.current.coordinateToPrice(clientY - wrapRef.current.getBoundingClientRect().top);
  const onPointerDown = (e) => {
    if (e.button !== 0 || drawMode || !mainRef.current) return;
    const y = e.clientY - wrapRef.current.getBoundingClientRect().top;
    let hit = null, best = 7;
    hitRef.current.forEach((h) => { const cy = mainRef.current.priceToCoordinate(h.price); if (cy != null && Math.abs(cy - y) < best) { best = Math.abs(cy - y); hit = h; } });
    if (!hit) return;
    dragRef.current = hit; chartRef.current.applyOptions({ handleScroll: false, handleScale: false }); wrapRef.current.style.cursor = "ns-resize";
  };
  const onPointerMove = (e) => { if (!dragRef.current) return; const p = yToPrice(e.clientY); if (p != null) dragRef.current.line.applyOptions({ price: Number(p), title: `${dragRef.current.title} → ${fmtPrice(Number(p))}` }); };
  const onPointerUp = async (e) => {
    if (!dragRef.current) return;
    const hit = dragRef.current; dragRef.current = null;
    chartRef.current.applyOptions({ handleScroll: true, handleScale: true }); wrapRef.current.style.cursor = "";
    justDragged.current = true; setTimeout(() => (justDragged.current = false), 250);
    const p = yToPrice(e.clientY); if (p == null) return;
    try { await onModifyOrder?.(hit.id, { [hit.field]: Number(p) }); toast.success(`Order moved to ${fmtPrice(Number(p))}`); } catch { toast.error("Modify failed"); }
  };

  // ---- replay ----
  useEffect(() => {
    if (!replay.on || !replay.playing) return;
    const id = setInterval(() => {
      setReplay((r) => {
        const nx = Math.min(r.idx + 1, candlesRef.current.length);
        if (nx >= candlesRef.current.length) return { ...r, idx: nx, playing: false };
        return { ...r, idx: nx };
      });
    }, Math.max(120, 1000 / replay.speed));
    return () => clearInterval(id);
  }, [replay.on, replay.playing, replay.speed]);
  useEffect(() => { if (replay.on) { applyMainData(); drawIndicators(); } }, [replay.idx, replay.on]); // eslint-disable-line

  const startReplay = () => setReplay({ on: true, idx: Math.floor(candlesRef.current.length * 0.5), playing: false, speed: 4 });
  const exitReplay = () => { setReplay({ on: false, idx: 0, playing: false, speed: 4 }); setTimeout(() => { applyMainData(); drawIndicators(); }, 0); };

  const screenshot = () => {
    try {
      const canvas = chartRef.current.takeScreenshot();
      const a = document.createElement("a");
      a.href = canvas.toDataURL("image/png"); a.download = `${symbol}_${res}.png`; a.click();
      toast.success("Chart screenshot saved");
    } catch { toast.error("Screenshot failed"); }
  };

  const openMenu = (e) => {
    e.preventDefault();
    const rect = wrapRef.current.getBoundingClientRect();
    const price = mainRef.current?.coordinateToPrice(e.clientY - rect.top);
    setMenu({ x: e.clientX - rect.left, y: e.clientY - rect.top, price: price ? Number(price) : null });
  };
  const quick = (side) => onQuickTrade?.(side, Number(qty));

  const doSearch = (q) => setSearch((s) => ({ ...(s || {}), q }));
  // fetch products once when the search panel opens; typing only filters client-side.
  // reset the cached list when the exchange changes so search reflects the active venue.
  useEffect(() => { setSearch((s) => (s && s.list ? { ...s, list: null } : s)); }, [exchange]); // eslint-disable-line
  useEffect(() => {
    if (!search || search.list) return;
    let alive = true;
    (async () => {
      try {
        const { data } = await api.products();
        if (alive) setSearch((s) => (s ? { ...s, list: data.products.map((p) => p.symbol) } : s));
      } catch {}
    })();
    return () => { alive = false; };
  }, [!!search, search?.list, exchange]); // eslint-disable-line
  const filtered = (search?.list || []).filter((s) => s.includes((search?.q || "").toUpperCase())).slice(0, 30);

  return (
    <div className={`panel flex flex-col ${full ? "fixed inset-0 z-50" : "h-full"}`} data-testid="chart-panel">
      <div className="panel-head px-3 py-2 flex items-center justify-between flex-wrap gap-2">
        <div className="flex items-center gap-3">
          <button onClick={() => setSearch(search ? null : { q: "", list: null })} data-testid="symbol-search-btn" className="flex items-center gap-1 font-bold tracking-tight text-sm hover:text-volt">
            {symbol} <MagnifyingGlass size={12} />
          </button>
          <span className="mono text-sm text-white">{fmtPrice(ticker?.price)}</span>
          <span className={`mono text-xs ${(ticker?.change ?? 0) >= 0 ? "text-buy" : "text-sell"}`}>{(ticker?.change ?? 0) >= 0 ? "+" : ""}{fmt(ticker?.change ?? 0, 2)}%</span>
          <span className="overline hidden md:inline">src: <span className={source === "delta" ? "text-buy" : "text-warn"}>{source === "delta" ? "DELTA" : "SIM"}</span></span>
        </div>
        <div className="flex items-center gap-1 flex-wrap">
          <select value={chartType} onChange={(e) => setChartType(e.target.value)} data-testid="chart-type-select" className="mono text-[11px] bg-black/40 border border-white/15 rounded-sm px-1 py-1">
            {TYPES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </select>
          <div className="flex items-center gap-0.5">
            {RES.map((r) => <button key={r} data-testid={`res-${r}`} onClick={() => setRes(r)} className={`mono text-[10px] px-1.5 py-1 rounded-sm ${res === r ? "bg-volt/20 text-volt" : "text-txtsec hover:bg-white/5"}`}>{r}</button>)}
          </div>
          <select value={lowerStudy} onChange={(e) => setLowerStudy(e.target.value)} data-testid="lower-study-select" className="mono text-[11px] bg-black/40 border border-white/15 rounded-sm px-1 py-1">
            <option value="none">No study</option><option value="rsi">RSI</option><option value="macd">MACD</option>
          </select>
          <div className="flex items-center gap-0.5" data-testid="overlay-toggles">
            {OVERLAYS.map(([k, l]) => (
              <button key={k} data-testid={`ov-${k}`} onClick={() => setOverlays((o) => ({ ...o, [k]: !o[k] }))}
                className={`mono text-[10px] px-1.5 py-1 rounded-sm ${overlays[k] ? "bg-volt/20 text-volt" : "text-txtmuted hover:bg-white/5"}`}>{l}</button>
            ))}
          </div>
          <div className="flex items-center gap-0.5 border-l border-white/10 pl-1">
            <button data-testid="draw-trend" onClick={() => setDrawMode(drawMode === "trend" ? null : "trend")} className={`p-1 rounded-sm ${drawMode === "trend" ? "bg-volt/20 text-volt" : "text-txtsec hover:bg-white/5"}`}><Path size={14} /></button>
            <button data-testid="draw-hline" onClick={() => setDrawMode(drawMode === "hline" ? null : "hline")} className={`p-1 rounded-sm ${drawMode === "hline" ? "bg-volt/20 text-volt" : "text-txtsec hover:bg-white/5"}`}><Minus size={14} /></button>
            <button data-testid="draw-clear" onClick={() => setDrawings([])} className="p-1 rounded-sm text-txtsec hover:bg-white/5"><TrashSimple size={14} /></button>
            {!replay.on
              ? <button data-testid="replay-start" onClick={startReplay} className="p-1 rounded-sm text-txtsec hover:bg-white/5"><ChartBar size={14} /></button>
              : <button data-testid="replay-exit" onClick={exitReplay} className="mono text-[10px] px-1.5 py-1 rounded-sm bg-warn/20 text-warn">EXIT</button>}
            <button data-testid="chart-screenshot" onClick={screenshot} className="p-1 rounded-sm text-txtsec hover:bg-white/5"><Camera size={14} /></button>
            <button data-testid="chart-fullscreen" onClick={() => setFull((f) => !f)} className="p-1 rounded-sm text-txtsec hover:bg-white/5">{full ? <CornersIn size={14} /> : <CornersOut size={14} />}</button>
          </div>
        </div>
      </div>

      <div className="relative flex-1 min-h-0" onContextMenu={openMenu} onClick={menu ? () => setMenu(null) : undefined}>
        {/* trade toolbar */}
        <div className="absolute z-20 top-2 left-2 flex items-center gap-1 bg-panel/90 border border-white/10 rounded-sm px-1.5 py-1 backdrop-blur" data-testid="chart-toolbar">
          <input value={qty} onChange={(e) => setQty(e.target.value)} data-testid="chart-qty" className="mono text-[11px] bg-black/50 border border-white/15 rounded-sm w-14 h-6 px-1 text-center" />
          <button data-testid="chart-buy" onClick={() => quick("buy")} className="mono text-[10px] font-bold px-2 h-6 rounded-sm bg-buy/90 text-black hover:bg-buy">BUY</button>
          <button data-testid="chart-sell" onClick={() => quick("sell")} className="mono text-[10px] font-bold px-2 h-6 rounded-sm bg-sell/90 text-white hover:bg-sell">SELL</button>
          {pos && <button data-testid="chart-flatten" onClick={() => onClosePosition?.(symbol, 1)} className="mono text-[10px] px-2 h-6 rounded-sm bg-white/10 hover:bg-white/20">FLAT</button>}
          {pos && <button data-testid="chart-reverse" onClick={() => onReverse?.(symbol)} className="mono text-[10px] px-2 h-6 rounded-sm bg-warn/20 text-warn hover:bg-warn/30">REV</button>}
          <button data-testid="chart-cancelall" onClick={() => onCancelAll?.(symbol)} className="mono text-[10px] px-2 h-6 rounded-sm bg-white/10 hover:bg-white/20">CXL</button>
        </div>

        {/* replay controls */}
        {replay.on && (
          <div className="absolute z-20 bottom-2 left-1/2 -translate-x-1/2 flex items-center gap-2 bg-panel/95 border border-white/10 rounded-sm px-3 py-1.5 backdrop-blur" data-testid="replay-controls">
            <button onClick={() => setReplay((r) => ({ ...r, playing: !r.playing }))} data-testid="replay-play">{replay.playing ? <Pause size={14} /> : <Play size={14} />}</button>
            <button onClick={() => setReplay((r) => ({ ...r, idx: Math.min(r.idx + 1, candlesRef.current.length) }))} data-testid="replay-step"><SkipForward size={14} /></button>
            <span className="mono text-[10px] text-txtsec">{replay.idx}/{candlesRef.current.length}</span>
            <select value={replay.speed} onChange={(e) => setReplay((r) => ({ ...r, speed: Number(e.target.value) }))} className="mono text-[10px] bg-black/40 border border-white/15 rounded-sm">
              {[1, 2, 4, 8, 16].map((s) => <option key={s} value={s}>{s}x</option>)}
            </select>
          </div>
        )}

        {/* symbol search */}
        {search && (
          <div className="absolute z-30 top-2 left-1/2 -translate-x-1/2 w-64 bg-panel border border-white/15 rounded-sm p-2 shadow-xl" data-testid="symbol-search">
            <input autoFocus value={search.q} onChange={(e) => doSearch(e.target.value)} placeholder="Search symbol…" data-testid="symbol-search-input" className="w-full mono text-xs bg-black/40 border border-white/15 rounded-sm h-8 px-2" />
            <div className="max-h-48 overflow-auto mt-1">
              {filtered.map((s) => <button key={s} data-testid={`sym-opt-${s}`} onClick={() => { onSelectSymbol?.(s); setSearch(null); }} className="w-full text-left mono text-xs px-2 py-1 hover:bg-white/10 rounded-sm">{s}</button>)}
            </div>
          </div>
        )}

        <div ref={wrapRef} className="absolute inset-0" data-testid="chart-canvas"
          onPointerDown={onPointerDown} onPointerMove={onPointerMove} onPointerUp={onPointerUp} onPointerLeave={onPointerUp} />

        <svg className="absolute inset-0 pointer-events-none z-10" data-testid="drawings-svg">
          {svgLines.map((l) => <line key={l.id} x1={l.x1} y1={l.y1} x2={l.x2} y2={l.y2} stroke={l.c} strokeWidth="1.5" strokeDasharray={l.x1 === 0 ? "4 3" : ""} />)}
        </svg>

        {menu && (
          <div className="absolute z-30 bg-panel border border-white/15 rounded-sm py-1 text-[11px] mono shadow-xl min-w-[160px]"
            style={{ left: Math.min(menu.x, (wrapRef.current?.clientWidth || 300) - 170), top: menu.y }} data-testid="chart-context-menu" onClick={(e) => e.stopPropagation()}>
            <div className="px-3 py-1 text-txtmuted border-b border-white/10">@ {fmtPrice(menu.price)}</div>
            <button className="w-full text-left px-3 py-1.5 hover:bg-buy/15 text-buy" onClick={() => { quick("buy"); setMenu(null); }}>Buy Market ({qty})</button>
            <button className="w-full text-left px-3 py-1.5 hover:bg-sell/15 text-sell" onClick={() => { quick("sell"); setMenu(null); }}>Sell Market ({qty})</button>
            <button className="w-full text-left px-3 py-1.5 hover:bg-white/10" onClick={() => { onPickPrice?.(roundPx(menu.price)); setPreview(menu.price); setMenu(null); }}>Set price in ticket</button>
            {pos && <div className="border-t border-white/10 my-1" />}
            {pos && [25, 50, 75, 100].map((p) => <button key={p} className="w-full text-left px-3 py-1.5 hover:bg-white/10" onClick={() => { onClosePosition?.(symbol, p / 100); setMenu(null); }}>Close {p}%</button>)}
            {pos && <button className="w-full text-left px-3 py-1.5 hover:bg-warn/15 text-warn" onClick={() => { onReverse?.(symbol); setMenu(null); }}>Reverse position</button>}
            <div className="border-t border-white/10 my-1" />
            <button className="w-full text-left px-3 py-1.5 hover:bg-white/10" onClick={() => { onCancelAll?.(symbol); setMenu(null); }}>Cancel all orders</button>
          </div>
        )}
      </div>
    </div>
  );
}
