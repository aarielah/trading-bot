"""Risk rules shared by the backtester and the live engine, so both behave the same way."""
import math


def stop_and_target(entry, atr, risk):
    """Returns (stop, target), or None when the trade would need a stop that is too wide."""
    if not (entry > 0 and atr > 0):
        return None
    distance = max(atr * risk["stop_atr_mult"], entry * risk["min_stop_pct"])
    if distance > entry * risk["max_stop_pct"]:
        return None
    return round(entry - distance, 2), round(entry + distance * risk["take_profit_r"], 2)


def position_size(equity, cash, exposure, entry, stop, risk):
    """Whole shares. The smallest of four limits wins: risk, position, exposure and cash."""
    per_share_risk = entry - stop
    if equity <= 0 or entry <= 0 or per_share_risk <= 0:
        return 0
    limits = [
        equity * min(risk["risk_per_trade"], 0.01) / per_share_risk,
        equity * risk["max_position_pct"] / entry,
        (equity * min(risk["max_total_exposure"], 1.0) - exposure) / entry,
        cash / entry,  # cash only: never borrow
    ]
    return max(0, math.floor(min(limits)))


def account_status(equity, previous_equity, peak_equity, risk):
    """'emergency' (shut down), 'daily_halt' (no new buys today) or 'ok'."""
    if equity <= 0 or (peak_equity > 0 and 1 - equity / peak_equity >= risk["max_drawdown"] - 1e-9):
        return "emergency"
    if previous_equity > 0 and equity / previous_equity - 1 <= -risk["daily_loss_limit"] + 1e-9:
        return "daily_halt"
    return "ok"


def trailing_stop(current_stop, highest_close, atr, risk):
    """A trailing stop only ever moves up."""
    if not atr > 0:
        return current_stop
    return max(current_stop, round(highest_close - risk["trail_atr_mult"] * atr, 2))
