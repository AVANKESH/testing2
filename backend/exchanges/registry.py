"""Plugin auto-discovery.

Every module in `exchanges/plugins/` is imported and any concrete `ExchangePlugin`
subclass it defines is instantiated and registered by its `code`. This is the whole
plugin system — to add an exchange, drop a file in that folder.
"""
import importlib
import pkgutil
import logging

from exchanges.base import ExchangePlugin
from exchanges import plugins as _plugins_pkg

logger = logging.getLogger("quantdesk.exchanges")


def discover() -> dict:
    found = {}
    for _, modname, _ in pkgutil.iter_modules(_plugins_pkg.__path__):
        try:
            mod = importlib.import_module(f"exchanges.plugins.{modname}")
        except Exception as e:
            logger.error("plugin import failed %s: %s", modname, e)
            continue
        for attr in vars(mod).values():
            if (isinstance(attr, type) and issubclass(attr, ExchangePlugin)
                    and attr is not ExchangePlugin and not getattr(attr, "__abstractmethods__", None)):
                try:
                    inst = attr()
                    found[inst.code] = inst
                    logger.info("registered exchange plugin: %s (%s)", inst.code, inst.name)
                except Exception as e:
                    logger.error("plugin init failed %s: %s", attr, e)
    return found
