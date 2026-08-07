"""Unified (canonical) market-data model.

Every plugin normalizes its native exchange payloads into these dict shapes so the
trading engine, charts, risk and analytics layers stay exchange-agnostic. These are
intentionally plain dicts (not dataclasses) to remain backward-compatible with the
existing API responses that the frontend already consumes.

Schemas
-------
product   : {symbol, description, contract_type, tick_size, underlying}
ticker    : {source, symbol, price, change, high, low, volume, mark_price,
             index_price, oi, funding_rate, next_funding_time, ts}
orderbook : {source, symbol, bids:[[price,size]...], asks:[[price,size]...], ts}
trades    : {source, symbol, trades:[{price, size, side, ts}...]}
candles   : {source, symbol, resolution, candles:[{time,open,high,low,close,volume}...]}
"""
from datetime import datetime, timezone


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def ticker(source, symbol, price, **kw):
    return {
        "source": source, "symbol": symbol, "price": price,
        "change": kw.get("change"), "high": kw.get("high"), "low": kw.get("low"),
        "volume": kw.get("volume"),
        "mark_price": price if kw.get("mark_price") is None else kw.get("mark_price"),
        "index_price": kw.get("index_price"),
        "oi": kw.get("oi"), "funding_rate": kw.get("funding_rate"),
        "next_funding_time": kw.get("next_funding_time"),
        "ts": kw.get("ts") or now_iso(),
    }


def orderbook(source, symbol, bids, asks):
    return {"source": source, "symbol": symbol, "bids": bids, "asks": asks, "ts": now_iso()}


def trades(source, symbol, rows):
    return {"source": source, "symbol": symbol, "trades": rows}


def candles(source, symbol, resolution, rows):
    return {"source": source, "symbol": symbol, "resolution": resolution, "candles": rows}
