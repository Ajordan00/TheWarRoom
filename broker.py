"""
broker.py — Alpaca interface supporting notional fractional sells.
"""
import traceback
from typing import Optional
from agent_config import ALPACA_API_KEY, ALPACA_SECRET_KEY
from alpaca.trading.client import TradingClient
from alpaca.trading.requests import MarketOrderRequest, ClosePositionRequest
from alpaca.trading.enums import OrderSide, TimeInForce

_client: Optional[TradingClient] = None

def _get_client():
    global _client
    if _client is None:
        _client = TradingClient(api_key=ALPACA_API_KEY, secret_key=ALPACA_SECRET_KEY, paper=True)
    return _client

def submit_equity_order(ticker: str, side: str, notional_usd: float) -> dict:
    try:
        req = MarketOrderRequest(
            symbol=ticker,
            notional=round(notional_usd, 2),
            side=OrderSide.BUY if side.lower() == "buy" else OrderSide.SELL,
            time_in_force=TimeInForce.DAY
        )
        order = _get_client().submit_order(order_data=req)
        return {"order_id": str(order.id), "status": order.status}
    except Exception as e:
        return {"error": str(e)}

def submit_crypto_order(symbol: str, side: str, notional_usd: float) -> dict:
    try:
        # Alpaca Crypto expects 'BTC/USD' format
        sym = f"{symbol}/USD" if not symbol.endswith("USD") else symbol
        req = MarketOrderRequest(
            symbol=sym,
            notional=round(notional_usd, 2),
            side=OrderSide.BUY if side.lower() == "buy" else OrderSide.SELL,
            time_in_force=TimeInForce.GTC
        )
        order = _get_client().submit_order(order_data=req)
        return {"order_id": str(order.id), "status": order.status}
    except Exception as e:
        return {"error": str(e)}

def close_position(ticker: str, asset_class: str = "equity") -> dict:
    try:
        sym = f"{ticker}/USD" if asset_class == "crypto" else ticker
        order = _get_client().close_position(sym)
        return {"order_id": str(order.id), "status": "closing"}
    except Exception as e:
        return {"error": str(e)}

def get_open_positions() -> list[dict]:
    try:
        positions = _get_client().get_all_positions()
        res = []
        for p in positions:
            sym = str(p.symbol).replace("/USD", "")
            res.append({
                "ticker": sym,
                "asset_class": "crypto" if p.asset_class == "crypto" else "equity",
                "market_value": float(p.market_value),
                "unrealized_pnl_pct": float(p.unrealized_plpc) * 100,
                "qty": float(p.qty),
                "entry_price": float(p.avg_entry_price) if p.avg_entry_price else None,
            })
        return res
    except Exception:
        return []

def _get_drawdown_from_peak() -> Optional[float]:
    """Return drawdown-from-peak %. Returns None (unknown) on API failure so the
    caller can fail closed rather than treating an outage as zero drawdown."""
    try:
        # alpaca-py >= 0.30 takes a request object, not period/timeframe kwargs.
        from alpaca.trading.requests import GetPortfolioHistoryRequest
        req = GetPortfolioHistoryRequest(period="1M", timeframe="1D")
        history = _get_client().get_portfolio_history(history_filter=req)
        equities = [float(e) for e in history.equity if e is not None and float(e) > 0]
        if len(equities) < 2:
            return 0.0  # New account / no history — genuinely no drawdown.
        peak = max(equities)
        current = equities[-1]
        return max(0.0, (peak - current) / peak * 100)
    except Exception:
        return None

def _get_trades_today() -> int:
    try:
        from datetime import date, timezone, datetime as dt
        from alpaca.trading.requests import GetOrdersRequest
        from alpaca.trading.enums import QueryOrderStatus
        today_start = dt.combine(date.today(), dt.min.time()).replace(tzinfo=timezone.utc)
        # QueryOrderStatus only supports OPEN/CLOSED/ALL (there is no FILLED —
        # the old code raised AttributeError and silently returned 0 forever).
        # Fetch all of today's orders and count the ones that actually filled.
        req = GetOrdersRequest(status=QueryOrderStatus.ALL, after=today_start, limit=500)
        orders = _get_client().get_orders(filter=req)
        return sum(1 for o in (orders or []) if getattr(o, "filled_at", None) is not None)
    except Exception:
        return 0

def get_portfolio_state_for_safety_gate() -> dict:
    try:
        acct = _get_client().get_account()
        equity = float(acct.equity)
        drawdown = _get_drawdown_from_peak()
        if equity <= 0 or drawdown is None:
            # Account read succeeded but is unusable (zero equity) or the
            # drawdown/circuit-breaker input is unknown — mark state unreliable
            # so downstream logic fails closed instead of trading blind.
            return {"state_ok": False, "equity": equity, "cash": 0.0, "crypto_exposure_pct": 0.0}
        positions = get_open_positions()
        crypto_mv = sum(p["market_value"] for p in positions if p.get("asset_class") == "crypto")
        return {
            "state_ok": True,
            "equity": equity,
            "portfolio_value": equity,
            "cash": float(acct.cash),
            "cash_pct": (float(acct.cash) / equity * 100),
            "crypto_exposure_pct": (crypto_mv / equity * 100),
            "drawdown_from_peak_pct": drawdown,
            "trades_today": _get_trades_today(),
            "sector_weights": {},
        }
    except Exception:
        return {"state_ok": False, "equity": 0.0, "cash": 0.0, "crypto_exposure_pct": 0.0}

def cancel_all_orders():
    try: _get_client().cancel_orders()
    except Exception: pass
