"""Multi-exchange architecture.

A pluggable, broker-agnostic layer:
- `base.ExchangePlugin`  — common interface every venue implements.
- `unified`              — canonical data-model schema (ticker/orderbook/trade/candle/product).
- `manager.ExchangeManager` — routes calls to plugins with retries, rate-limiting,
                              symbol mapping and error normalization.
- `registry`             — auto-discovers plugins dropped into `exchanges/plugins/`.

Adding a new exchange = drop one `exchanges/plugins/<name>_plugin.py` file that
subclasses `ExchangePlugin`. Nothing else in the app needs to change.
"""
from exchanges.manager import manager  # noqa: F401
