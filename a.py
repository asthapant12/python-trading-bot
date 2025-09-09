#!/usr/bin/env python3
"""
Binance Futures Testnet — Simplified Trading Bot (USDT-M)

Features
- Place MARKET and LIMIT orders (BUY/SELL) on USDT-M Futures Testnet
- Optional STOP-LIMIT order support (advanced)
- CLI input validation and helpful prompts
- Structured, reusable BasicBot class
- Logging of requests, responses, and errors (file + console)
- Uses python-binance (Community lib) against Futures Testnet base URL

Usage examples
--------------
# MARKET BUY 0.001 BTCUSDT
python basic_futures_bot.py --symbol BTCUSDT --side BUY --type market --qty 0.001 \
    --api-key YOUR_KEY --api-secret YOUR_SECRET

# LIMIT SELL 0.001 at 100000
python basic_futures_bot.py --symbol BTCUSDT --side SELL --type limit --qty 0.001 --price 100000 \
    --api-key YOUR_KEY --api-secret YOUR_SECRET

# STOP-LIMIT BUY: trigger (stop) at 95000, place limit at 95100
python basic_futures_bot.py --symbol BTCUSDT --side BUY --type stop_limit \
    --qty 0.001 --price 95100 --stop-price 95000 \
    --api-key YOUR_KEY --api-secret YOUR_SECRET

Notes
-----
- Create and enable API keys on Binance Futures TESTNET: https://testnet.binancefuture.com
- Ensure your API key has futures permissions.
- You can also pass API creds via env vars BINANCE_API_KEY / BINANCE_API_SECRET.
- By default, this script targets TESTNET. Use --testnet false to hit production (NOT recommended).

Requirements
------------
python-binance>=1.0.19
python-dateutil

Install: pip install python-binance python-dateutil
"""

import argparse
import json
import logging
import os
import sys
from datetime import datetime
from typing import Optional, Dict, Any

from binance import Client
from binance.exceptions import BinanceAPIException, BinanceOrderException

TESTNET_UM_FUTURES_BASE = "https://testnet.binancefuture.com"
FAPI_SUFFIX = "/fapi"  # UM Futures REST path


def setup_logging(verbosity: int = 1, log_file: str = "bot.log") -> None:
    """Configure console and file logging."""
    level = logging.WARNING if verbosity <= 0 else logging.INFO if verbosity == 1 else logging.DEBUG
    logger = logging.getLogger()
    logger.setLevel(level)

    # Console handler
    ch = logging.StreamHandler(sys.stdout)
    ch.setLevel(level)
    ch_fmt = logging.Formatter("[%(asctime)s] %(levelname)s - %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
    ch.setFormatter(ch_fmt)

    # File handler
    fh = logging.FileHandler(log_file)
    fh.setLevel(logging.DEBUG)
    fh_fmt = logging.Formatter(
        "[%(asctime)s] %(levelname)s %(name)s:%(lineno)d - %(message)s", datefmt="%Y-%m-%d %H:%M:%S"
    )
    fh.setFormatter(fh_fmt)

    logger.addHandler(ch)
    logger.addHandler(fh)


class BasicBot:
    def __init__(self, api_key: str, api_secret: str, testnet: bool = True, recv_window: int = 5000):
        """Initialize the client and point FUTURES_URL to testnet if requested."""
        self.client = Client(api_key, api_secret)
        self.client.RECV_WINDOW = recv_window

        # Point python-binance futures endpoints to TESTNET when requested
        if testnet:
            # python-binance uses this attribute for UM Futures base
            self.client.FUTURES_URL = TESTNET_UM_FUTURES_BASE + FAPI_SUFFIX
        
        # Log which base URL we're using
        logging.info("Futures Base URL: %s", getattr(self.client, "FUTURES_URL", "<unknown>"))

    # ------------------------- Utility & Validation ------------------------- #
    def exchange_info(self) -> Dict[str, Any]:
        logging.debug("Request: futures_exchange_info()")
        info = self.client.futures_exchange_info()
        logging.debug("Response: %s", json.dumps(info)[:2000])
        return info

    def symbol_exists(self, symbol: str) -> bool:
        try:
            info = self.exchange_info()
            syms = {s["symbol"] for s in info.get("symbols", [])}
            return symbol.upper() in syms
        except Exception as e:
            logging.warning("Could not verify symbol via exchangeInfo: %s", e)
            return True  # Fallback to optimistic validation

    def get_mark_price(self, symbol: str) -> Optional[float]:
        try:
            logging.debug("Request: futures_mark_price(%s)", symbol)
            data = self.client.futures_mark_price(symbol=symbol.upper())
            logging.debug("Response: %s", json.dumps(data))
            return float(data.get("markPrice"))
        except Exception as e:
            logging.error("Failed to fetch mark price: %s", e)
            return None

    # ----------------------------- Order Methods ---------------------------- #
    def place_market_order(self, symbol: str, side: str, qty: float, reduce_only: bool = False) -> Dict[str, Any]:
        params = {
            "symbol": symbol.upper(),
            "side": side.upper(),
            "type": "MARKET",
            "quantity": qty,
            "reduceOnly": reduce_only,
        }
        logging.info("Placing MARKET order: %s", params)
        try:
            resp = self.client.futures_create_order(**params)
            logging.debug("Order Response: %s", json.dumps(resp))
            return resp
        except (BinanceAPIException, BinanceOrderException) as e:
            logging.error("API Error: %s", e)
            raise
        except Exception as e:
            logging.exception("Unexpected error during market order")
            raise

    def place_limit_order(self, symbol: str, side: str, qty: float, price: float, tif: str = "GTC",
                          reduce_only: bool = False) -> Dict[str, Any]:
        params = {
            "symbol": symbol.upper(),
            "side": side.upper(),
            "type": "LIMIT",
            "timeInForce": tif,
            "quantity": qty,
            "price": price,
            "reduceOnly": reduce_only,
        }
        logging.info("Placing LIMIT order: %s", params)
        try:
            resp = self.client.futures_create_order(**params)
            logging.debug("Order Response: %s", json.dumps(resp))
            return resp
        except (BinanceAPIException, BinanceOrderException) as e:
            logging.error("API Error: %s", e)
            raise
        except Exception as e:
            logging.exception("Unexpected error during limit order")
            raise

    def place_stop_limit_order(self, symbol: str, side: str, qty: float, price: float, stop_price: float,
                               tif: str = "GTC", working_type: str = "CONTRACT_PRICE",
                               reduce_only: bool = False) -> Dict[str, Any]:
        """STOP-LIMIT on futures uses type=STOP or TAKE_PROFIT with price + stopPrice.
        This implements a STOP (trigger when price crosses stopPrice).
        """
        params = {
            "symbol": symbol.upper(),
            "side": side.upper(),
            "type": "STOP",
            "timeInForce": tif,
            "quantity": qty,
            "price": price,        # Limit price placed after trigger
            "stopPrice": stop_price,  # Trigger price
            "workingType": working_type,  # CONTRACT_PRICE or MARK_PRICE
            "reduceOnly": reduce_only,
        }
        logging.info("Placing STOP-LIMIT order: %s", params)
        try:
            resp = self.client.futures_create_order(**params)
            logging.debug("Order Response: %s", json.dumps(resp))
            return resp
        except (BinanceAPIException, BinanceOrderException) as e:
            logging.error("API Error: %s", e)
            raise
        except Exception as e:
            logging.exception("Unexpected error during stop-limit order")
            raise

    # ----------------------------- Misc Helpers ----------------------------- #
    def set_leverage(self, symbol: str, leverage: int) -> Dict[str, Any]:
        params = {"symbol": symbol.upper(), "leverage": leverage}
        logging.info("Setting leverage: %s", params)
        try:
            resp = self.client.futures_change_leverage(**params)
            logging.debug("Leverage Response: %s", json.dumps(resp))
            return resp
        except Exception as e:
            logging.error("Failed to set leverage: %s", e)
            raise

    def pretty_print_order(self, resp: Dict[str, Any]) -> str:
        """Summarize order result for CLI output."""
        keys = [
            ("orderId", "orderId"),
            ("clientOrderId", "clientOrderId"),
            ("symbol", "symbol"),
            ("side", "side"),
            ("type", "type"),
            ("status", "status"),
            ("origQty", "origQty"),
            ("price", "price"),
            ("avgPrice", "avgPrice"),
            ("cumQuote", "cumQuote"),
            ("reduceOnly", "reduceOnly"),
            ("updateTime", "updateTime"),
        ]
        lines = ["Order Result:"]
        for k, label in keys:
            val = resp.get(k)
            if k == "updateTime" and val:
                try:
                    ts = int(val) / 1000
                    val = datetime.utcfromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S UTC")
                except Exception:
                    pass
            lines.append(f"  {label:>12}: {val}")
        return "\n".join(lines)


# =============================== CLI Interface =============================== #

def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Simplified Binance USDT-M Futures Testnet Trading Bot"
    )
    p.add_argument("--symbol", required=True, help="Trading pair, e.g., BTCUSDT, ETHUSDT")
    p.add_argument("--side", required=True, choices=["BUY", "SELL", "buy", "sell"], help="Order side")
    p.add_argument("--type", dest="order_type", required=True,
                   choices=["market", "limit", "stop_limit"], help="Order type")
    p.add_argument("--qty", type=float, required=True, help="Order quantity in contract units")
    p.add_argument("--price", type=float, default=None, help="Limit price (required for limit/stop_limit)")
    p.add_argument("--stop-price", type=float, default=None, help="Stop trigger price (for stop_limit)")

    p.add_argument("--tif", default="GTC", choices=["GTC", "IOC", "FOK"], help="Time in Force for LIMIT/STOP-LIMIT")
    p.add_argument("--reduce-only", action="store_true", help="Use reduceOnly flag")

    p.add_argument("--leverage", type=int, default=None, help="Optional: set leverage before placing order")
    p.add_argument("--working-type", default="CONTRACT_PRICE", choices=["CONTRACT_PRICE", "MARK_PRICE"],
                   help="Stop condition reference for stop_limit")

    p.add_argument("--api-key", default=os.getenv("BINANCE_API_KEY"), help="API key (or set BINANCE_API_KEY)")
    p.add_argument("--api-secret", default=os.getenv("BINANCE_API_SECRET"), help="API secret (or set BINANCE_API_SECRET)")

    p.add_argument("--testnet", type=lambda s: s.lower() != "false", default=True,
                   help="Use testnet (default: true). Set to 'false' to disable.")
    p.add_argument("--recv-window", type=int, default=5000, help="recvWindow in ms")

    p.add_argument("--verbose", action="count", default=0, help="Increase verbosity (-v, -vv)")
    return p.parse_args()


def validate_args(args: argparse.Namespace) -> None:
    if not args.api_key or not args.api_secret:
        raise SystemExit("API credentials missing. Provide --api-key/--api-secret or set env vars.")

    if args.qty is None or args.qty <= 0:
        raise SystemExit("Quantity must be a positive number.")

    if args.order_type in ("limit", "stop_limit") and (args.price is None or args.price <= 0):
        raise SystemExit("--price is required and must be > 0 for limit/stop_limit orders.")

    if args.order_type == "stop_limit" and (args.stop_price is None or args.stop_price <= 0):
        raise SystemExit("--stop-price is required and must be > 0 for stop_limit orders.")


def main():
    args = parse_args()
    setup_logging(args.verbose)

    validate_args(args)

    bot = BasicBot(api_key=args.api_key, api_secret=args.api_secret, testnet=args.testnet,
                   recv_window=args.recv_window)

    symbol = args.symbol.upper()
    side = args.side.upper()

    if not bot.symbol_exists(symbol):
        raise SystemExit(f"Symbol {symbol} not found on exchange.")

    # Optional: set leverage if provided
    if args.leverage is not None:
        try:
            lev_resp = bot.set_leverage(symbol, args.leverage)
            logging.info("Leverage set response: %s", lev_resp)
        except Exception as e:
            logging.error("Leverage change failed: %s", e)
            # Continue; leverage isn't mandatory for order placement

    # Show current mark price for context
    mark = bot.get_mark_price(symbol)
    if mark is not None:
        logging.info("Current Mark Price for %s: %s", symbol, mark)

    try:
        if args.order_type == "market":
            resp = bot.place_market_order(symbol, side, args.qty, reduce_only=args.reduce_only)
        elif args.order_type == "limit":
            resp = bot.place_limit_order(symbol, side, args.qty, price=args.price, tif=args.tif,
                                         reduce_only=args.reduce_only)
        elif args.order_type == "stop_limit":
            resp = bot.place_stop_limit_order(symbol, side, args.qty, price=args.price,
                                              stop_price=args.stop_price, tif=args.tif,
                                              working_type=args.working_type,
                                              reduce_only=args.reduce_only)
        else:
            raise SystemExit(f"Unsupported order type: {args.order_type}")

        # Human-friendly output to stdout
        print("\n" + bot.pretty_print_order(resp) + "\n")

    except (BinanceAPIException, BinanceOrderException) as e:
        # Structured error output
        err_payload = getattr(e, "response", None)
        print("API Error placing order:\n", str(e))
        if err_payload:
            try:
                print("Response:", err_payload.json())
            except Exception:
                pass
        sys.exit(2)
    except Exception as e:
        logging.exception("Failure during order placement")
        print("Unexpected error:", e)
        sys.exit(3)


if __name__ == "__main__":
    main()
