"""Bar-based backtest engine. Deliberately simple, aggressively honest.

Honesty rules (the whole point of this file):
  * A signal computed on bar t is filled at the OPEN of bar t+1. Never same-bar.
  * Every position change pays taker fee + slippage on the notional traded.
  * Funding is applied to open positions at each 8h funding timestamp.
  * No strategy sees any column it wouldn't have had in real time.

Positions are a target fraction of equity in [-1, 1] (no leverage in v1).
"""
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

TAKER_FEE = 0.0005   # 5 bps, Binance USDT-M standard taker
SLIPPAGE = 0.0002    # 2 bps assumed impact for small size on liquid perps


@dataclass
class Result:
    equity: pd.Series
    position: pd.Series
    n_trades: int
    fees_paid: float
    funding_paid: float

    def summary(self) -> dict:
        eq = self.equity
        rets = eq.pct_change().dropna()
        years = max((eq.index[-1] - eq.index[0]).total_seconds() / (365.25 * 86400), 1e-9)
        total = eq.iloc[-1] / eq.iloc[0] - 1
        cagr = (1 + total) ** (1 / years) - 1
        # annualization from bar frequency
        bars_per_year = len(rets) / years
        vol = rets.std() * np.sqrt(bars_per_year)
        sharpe = (rets.mean() * bars_per_year) / vol if vol > 0 else 0.0
        dd = (eq / eq.cummax() - 1).min()
        return {
            "total_return": round(total, 4),
            "cagr": round(cagr, 4),
            "sharpe": round(float(sharpe), 2),
            "max_drawdown": round(float(dd), 4),
            "n_trades": self.n_trades,
            "fees_paid_frac": round(self.fees_paid, 4),
            "funding_frac": round(self.funding_paid, 4),
        }


def run(bars: pd.DataFrame, target_pos: pd.Series, funding: pd.Series | None = None,
        fee: float = TAKER_FEE, slip: float = SLIPPAGE) -> Result:
    """bars: index=ts, cols open/high/low/close. target_pos: signal series on bar close,
    values in [-1,1]; index must be a subset of bars.index. funding: rate series indexed
    by funding timestamps (positive = longs pay shorts)."""
    df = bars.copy()
    # signal known at close of bar t -> acted on at open of bar t+1
    df["target"] = target_pos.reindex(df.index).ffill().fillna(0.0).shift(1)
    df["target"] = df["target"].fillna(0.0)

    opens = df["open"].to_numpy()
    closes = df["close"].to_numpy()
    targets = df["target"].to_numpy()
    ts = df.index

    fund_map = {}
    if funding is not None:
        fund_map = {t: r for t, r in funding.items()}

    equity = np.empty(len(df))
    cash_eq = 1.0          # equity in quote terms
    pos_frac = 0.0         # current fraction of equity long/short
    units = 0.0            # coin units held (signed)
    fees = funding_paid = 0.0
    n_trades = 0

    for i in range(len(df)):
        o, c, tgt = opens[i], closes[i], targets[i]
        # rebalance at the open
        cur_val = cash_eq + units * o if i > 0 else cash_eq
        want_units = tgt * cur_val / o
        delta = want_units - units
        if abs(delta) * o > cur_val * 1e-6:
            cost = abs(delta) * o * (fee + slip)
            cash_eq -= delta * o + cost
            units = want_units
            fees += cost
            n_trades += 1
        # funding events inside this bar (approx: applied on bar close price)
        t = ts[i]
        if fund_map and (t.hour % 8 == 0) and t.minute == 0:
            r = fund_map.get(t)
            if r is not None and units != 0.0:
                pay = units * c * r  # positive units (long) pay when r > 0
                cash_eq -= pay
                funding_paid += pay
        equity[i] = cash_eq + units * c
        pos_frac = tgt

    eq = pd.Series(equity, index=ts, name="equity")
    return Result(equity=eq, position=df["target"], n_trades=n_trades,
                  fees_paid=fees, funding_paid=funding_paid)


def walk_forward_splits(index: pd.DatetimeIndex, n_folds: int = 5, min_train_frac: float = 0.3):
    """Expanding-window folds: train on [0, a), test on [a, b). The final holdout
    (last fold) should be touched exactly once, by the finished strategy."""
    n = len(index)
    first_test = int(n * min_train_frac)
    fold_size = (n - first_test) // n_folds
    for k in range(n_folds):
        a = first_test + k * fold_size
        b = a + fold_size if k < n_folds - 1 else n
        yield index[:a], index[a:b]
