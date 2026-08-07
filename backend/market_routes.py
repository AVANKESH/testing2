from fastapi import APIRouter, Depends, HTTPException, Query
from exchanges.manager import manager, DEFAULT_CODE
from deps import get_current_user

router = APIRouter(prefix="/api/market", tags=["market"])


def venue(exchange: str = Query(DEFAULT_CODE)) -> str:
    """Validate the exchange query param against registered plugins (400 if unknown)
    instead of silently falling back to the default."""
    if exchange not in manager.codes():
        raise HTTPException(status_code=400, detail=f"Unknown exchange '{exchange}'")
    return exchange


@router.get("/exchanges")
async def exchanges(user=Depends(get_current_user)):
    return {"exchanges": manager.list(), "default": DEFAULT_CODE}


@router.get("/products")
async def products(exchange: str = Depends(venue), user=Depends(get_current_user)):
    return await manager.products(exchange)


@router.get("/ticker/{symbol}")
async def ticker(symbol: str, exchange: str = Depends(venue), user=Depends(get_current_user)):
    return await manager.ticker(exchange, symbol)


@router.get("/orderbook/{symbol}")
async def orderbook(symbol: str, depth: int = 15, exchange: str = Depends(venue), user=Depends(get_current_user)):
    return await manager.orderbook(exchange, symbol, depth)


@router.get("/trades/{symbol}")
async def trades(symbol: str, limit: int = 30, exchange: str = Depends(venue), user=Depends(get_current_user)):
    return await manager.trades(exchange, symbol, limit)


@router.get("/candles/{symbol}")
async def candles(symbol: str, resolution: str = "5m", count: int = 200, exchange: str = Depends(venue), user=Depends(get_current_user)):
    return await manager.candles(exchange, symbol, resolution, count)
