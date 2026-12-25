from dataclasses import dataclass, fields


@dataclass(frozen=True)
class Charges:
    brokerage: float
    stt: float
    exchange: float
    sebi: float
    stamp: float
    gst: float

    @property
    def total(self) -> float:
        return sum(getattr(self, f.name) for f in fields(self))


def intraday_charges(buy_value: float, sell_value: float, cfg: dict) -> Charges:
    """Charges for one intraday round trip: one buy order and one sell order.

    The same formula covers shorts, because STT is always on the sell side and
    stamp duty on the buy side, whichever comes first.
    """

    def brokerage_for(order_value: float) -> float:
        return min(cfg["brokerage_cap"], order_value * cfg["brokerage_pct"] / 100)

    turnover = buy_value + sell_value
    brokerage = brokerage_for(buy_value) + brokerage_for(sell_value)
    stt = sell_value * cfg["stt_sell_pct"] / 100
    exchange = turnover * cfg["exchange_pct"] / 100
    sebi = turnover * cfg["sebi_per_crore"] / 1e7
    stamp = buy_value * cfg["stamp_buy_pct"] / 100
    gst = (brokerage + exchange + sebi) * cfg["gst_pct"] / 100
    return Charges(brokerage, stt, exchange, sebi, stamp, gst)
