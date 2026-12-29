from __future__ import annotations

import asyncio
import importlib
import json
import os
import random
import re
import shlex
import sys

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, ROUND_DOWN
from pathlib import Path
from typing import Any, Dict, Optional, Set, Tuple


DEFAULT_SYMBOLS: tuple[str, ...] = ("HYPE", "SOL", "BTC", "ETH")

SUPPORTED_SYMBOLS: Set[str] = {
    "DOGE", "SUI", "HYPE", "SOL", "BTC", "ETH", "ZEC", "GOLD"
}

MARKET_ID_MAP: Dict[str, int] = {
    "BTC": 2,
    "ETH": 3,
    "SOL": 4,
    "DOGE": 6,
    "HYPE": 7,
    "ZEC": 8,
    "SUI": 9,
    "GOLD": 10,
}

PAIR_CONTROL_FILE = Path(__file__).resolve().parent / "pair-control.json"


def _now_str() -> str:
    return datetime.now().strftime("%H:%M:%S")


def _short_err(exc: Exception) -> str:
    raw = " ".join(str(exc).splitlines()).strip()
    if not raw:
        return exc.__class__.__name__

    m = re.search(
        r"(chain error\s+\S+\s*\([^)]+\))",
        raw,
        re.IGNORECASE,
    )
    if m:
        return m.group(1)

    head = raw.split(":", 1)[0].strip()
    return head[:62].rstrip() + "..." if len(head) > 65 else head


def _load_dotenv_if_present() -> None:
    env_path = Path(__file__).resolve().parent / ".env"

    if not env_path.is_file():
        return

    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()

        if not line or line.startswith("#") or "=" not in line:
            continue

        if line.startswith("export "):
            line = line[7:].strip()

        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip().strip("'").strip('"')

        if k and v and k not in os.environ:
            os.environ[k] = v


def _load_sdk_components() -> tuple[Any, Any, Any, Any, Any, Any]:
    here = Path(__file__).resolve().parent

    search_paths = [
        str(here),
        str(here / "deepx-python-sdk" / "src"),
        str(here / "deepx-python-sdk"),
        str(here.parent / "deepx-python-sdk" / "src"),
        str(here.parent / "deepx-python-sdk"),
        str(here.parent / "deepx-research" / "deepx-python-sdk" / "src"),
        str(here.parent / "deepx-research" / "deepx-python-sdk"),
        "/data/data/com.termux/files/home/deepx-python-sdk/src",
        "/data/data/com.termux/files/home/deepx-python-sdk",
    ]

    for p in reversed(search_paths):
        if Path(p).exists() and p not in sys.path:
            sys.path.insert(0, p)

    for base in ("", "deepx_sdk.", "deepx.", "sdk."):
        try:
            client_mod = importlib.import_module(f"{base}client")
            units_mod = importlib.import_module(f"{base}units")
            api_mod = importlib.import_module(f"{base}api")
            api_client_cls = getattr(api_mod, "ApiClient", None)
            if api_client_cls is None:
                continue

            return (
                client_mod.ChainClient,
                api_client_cls,
                units_mod.from_base_unit,
                units_mod.from_quote_unit,
                units_mod.to_base_unit,
                units_mod.to_quote_unit,
            )

        except ImportError:
            continue

    raise ImportError(
        "DeepX SDK পাওয়া যায়নি। deepx-python-sdk installation চেক করুন।"
    )


_load_dotenv_if_present()

(
    ChainClient,
    ApiClient,
    from_base_unit,
    from_quote_unit,
    to_base_unit,
    to_quote_unit,
) = _load_sdk_components()


@dataclass
class BotConfig:
    substrate_ws: str = field(
        default_factory=lambda: os.getenv(
            "SUBSTRATE_WS",
            os.getenv("WS_URL", ""),
        )
    )

    evm_rpc_url: str = field(
        default_factory=lambda: os.getenv(
            "EVM_RPC_URL",
            os.getenv("RPC_URL", ""),
        )
    )

    private_key: str = field(
        default_factory=lambda: os.getenv("PRIVATE_KEY", "")
    )

    subaccount: str = field(
        default_factory=lambda: os.getenv(
            "SUBACCOUNT",
            os.getenv("SUBACCOUNT_ADDRESS", ""),
        )
    )

    net: Optional[str] = field(
        default_factory=lambda: os.getenv("NET") or None
    )

    min_notional_usdc: Decimal = field(
        default_factory=lambda: Decimal(
            os.getenv("MIN_NOTIONAL_USDC", "2250")
        )
    )

    max_notional_usdc: Decimal = field(
        default_factory=lambda: Decimal(
            os.getenv("MAX_NOTIONAL_USDC", "2500")
        )
    )

    default_is_long: bool = True

    quote_decimals: int = field(
        default_factory=lambda: int(
            os.getenv("QUOTE_DECIMALS", "6")
        )
    )

    poll_interval_sec: float = field(
        default_factory=lambda: float(
            os.getenv("POLL_INTERVAL_SEC", "0.25")
        )
    )

    auto_restart_loop: bool = field(
        default_factory=lambda: os.getenv(
            "AUTO_RESTART_LOOP",
            "true",
        ).strip().lower() in {"1", "true", "yes", "on"}
    )


@dataclass
class MarketSpecCache:
    symbol: str
    market_id: int
    base_decimals: int
    min_order_size_raw: int
    tick_size_raw: int
    step_size_raw: int


@dataclass
class TrackedOrder:
    order_id: int
    is_long: bool
    is_close_order: bool
    target_price_raw: int
    remaining_size_raw: int


class PerpAutonomousBot:

    def __init__(self, cfg: BotConfig) -> None:
        self.cfg = cfg

        if cfg.min_notional_usdc <= 0:
            raise ValueError("MIN_NOTIONAL_USDC must be positive")

        if cfg.max_notional_usdc < cfg.min_notional_usdc:
            raise ValueError(
                "MAX_NOTIONAL_USDC cannot be lower than MIN_NOTIONAL_USDC"
            )

        self.client = ChainClient(
            substrate_ws=cfg.substrate_ws,
            evm_rpc_url=cfg.evm_rpc_url,
            private_key=cfg.private_key,
            subaccount=cfg.subaccount,
            net=cfg.net,
        )
        self.account_api = ApiClient(net=cfg.net, private_key=cfg.private_key)
        self.equity: Optional[Decimal] = None
        self._mode = "UNKNOWN"
        self._mode_lock = asyncio.Lock()
        self._low_side_map: Dict[str, bool] = {"SOL": True, "BTC": True, "ETH": False, "GOLD": False}

        self._specs: Dict[str, MarketSpecCache] = {}
        self._enabled: Set[str] = set()
        self._tasks: Dict[str, asyncio.Task] = {}
        self._tracked: Dict[str, TrackedOrder] = {}
        self._entry_price_raw: Dict[str, int] = {}
        self._open_side_map: Dict[str, bool] = {}

        self._stop = asyncio.Event()
        self._equity_task: Optional[asyncio.Task] = None
        self._ctrl_lock = asyncio.Lock()
        self._io_lock = asyncio.Lock()

    @staticmethod
    def _extract_equity(payload: Any) -> Decimal:
        if isinstance(payload, dict) and "data" in payload:
            payload = payload["data"]
        if not isinstance(payload, dict):
            raise ValueError("Portfolio response is not an object")
        for key in ("accountEquity", "account_equity", "equity"):
            if payload.get(key) not in (None, ""):
                return Decimal(str(payload[key]))
        aliases = {
            "deposits": ("deposits", "totalDeposits", "depositValue"),
            "borrows": ("borrows", "totalBorrows", "borrowValue"),
            "unsettled_pnl": ("unsettledPnl", "unsettled_pnl", "unrealizedPnl"),
            "funding": ("funding", "fundingPayment", "pendingFunding"),
        }
        found: Dict[str, Decimal] = {}
        for target, keys in aliases.items():
            key = next((k for k in keys if k in payload and payload[k] is not None), None)
            if key is None:
                raise ValueError(f"Portfolio lacks explicit accountEquity and required {target} field")
            found[target] = Decimal(str(payload[key]))
        return found["deposits"] - found["borrows"] + found["unsettled_pnl"] + found["funding"]

    def _effective_mode(self) -> str:
        if self.equity is None:
            return "WAIT"
        return "LOW" if self.equity < Decimal("500") else "HIGH"

    def _effective_symbols(self) -> Set[str]:
        if self._effective_mode() == "LOW":
            return {"SOL", "BTC", "ETH", "GOLD"}
        return set(self._enabled)

    async def _equity_loop(self) -> None:
        while not self._stop.is_set():
            try:
                response = await asyncio.to_thread(
                    self.account_api.v1.account.subaccount_portfolio,
                    address=self.cfg.subaccount,
                )
                new_equity = self._extract_equity(response)
                if new_equity < 0:
                    raise ValueError("Negative account equity returned")
                old_mode = self._mode
                self.equity = new_equity
                self._mode = self._effective_mode()
                await self._emit(f"EQUITY|{_now_str()}|{new_equity}|{self._mode}")
                if self._mode != old_mode:
                    await self._emit(f"{_now_str()} | Equity Mode | {self._mode} | Equity ${new_equity}")
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                await self.log_error("ACCOUNT", exc)
                # Keep the last valid equity/mode during a transient API failure.
            await asyncio.sleep(5.0)

    def _mode_price_raw(self, mark_raw: int, sym: str, is_long: bool, is_close: bool) -> int:
        spec = self._get_spec(sym)
        tick = max(1, spec.tick_size_raw)
        if is_long:
            mark_tick = (int(mark_raw) // tick) * tick
            return max(tick, mark_tick - (tick if is_close else 2 * tick))
        mark_tick = ((int(mark_raw) + tick - 1) // tick) * tick
        return mark_tick + (tick if is_close else 2 * tick)

    def _next_initial_side(self, sym: str) -> bool:
        sym = sym.upper()
        if sym not in SUPPORTED_SYMBOLS:
            raise ValueError(f"Unsupported symbol: {sym}")
        return self._open_side_map.setdefault(sym, bool(random.getrandbits(1)))

    async def _emit(self, line: str) -> None:
        async with self._io_lock:
            if line.startswith("EQUITY|"):
                try:
                    parts = line.split("|", 3)
                    state = {"updated": parts[1], "equity": float(parts[2]), "mode": parts[3].upper()}
                    Path("equity_state.json").write_text(json.dumps(state), encoding="utf-8")
                except (IndexError, ValueError, OSError):
                    pass
            print(line, flush=True)

    async def log_open(
        self,
        sym: str,
        is_long: bool,
        price_raw: int,
        size_raw: int,
    ) -> None:
        side = "LONG" if is_long else "SHORT"
        spec = self._get_spec(sym)
        quantity = from_base_unit(int(size_raw), spec.base_decimals)
        price = from_quote_unit(int(price_raw), self.cfg.quote_decimals)
        notional = quantity * price
        await self._emit(
            f"OPEN|{_now_str()}|{self._effective_mode()}|{side}|{sym}|{price}|{notional:.2f}|{quantity}"
        )

    async def log_close(
        self,
        sym: str,
        is_long: bool,
        price_raw: int,
        size_raw: int,
    ) -> None:
        side = "LONG" if is_long else "SHORT"
        spec = self._get_spec(sym)
        quantity = from_base_unit(int(size_raw), spec.base_decimals)
        price = from_quote_unit(int(price_raw), self.cfg.quote_decimals)
        notional = quantity * price
        await self._emit(
            f"CLOSE|{_now_str()}|{self._effective_mode()}|{side}|{sym}|{price}|{notional:.2f}|{quantity}"
        )

    async def log_modify(
        self,
        sym: str,
        is_long: bool,
        price_raw: int,
        size_raw: int,
    ) -> None:
        side = "LONG" if is_long else "SHORT"
        spec = self._get_spec(sym)
        quantity = from_base_unit(int(size_raw), spec.base_decimals)
        price = from_quote_unit(int(price_raw), self.cfg.quote_decimals)
        notional = quantity * price
        await self._emit(
            f"MODIFY|{_now_str()}|{self._effective_mode()}|{side}|{sym}|{price}|{notional:.2f}|{quantity}"
        )

    async def log_error(
        self,
        sym: str,
        exc: Exception,
    ) -> None:
        await self._emit(
            f"ERROR|{_now_str()}|{_short_err(exc)}"
        )

    def _resolve_mid(self, symbol: str) -> int:
        sym = symbol.upper()

        if sym in MARKET_ID_MAP:
            return MARKET_ID_MAP[sym]

        return int(
            self.client._resolve_perp_market_id(
                market_id=None,
                symbol=sym,
            )
        )

    def _get_spec(self, symbol: str) -> MarketSpecCache:
        sym = symbol.upper()

        if sym in self._specs:
            return self._specs[sym]

        mid = self._resolve_mid(sym)

        info = self.client.perp_market.perp_markets(
            market_id=mid
        )

        spec = info.order_spec

        cached = MarketSpecCache(
            symbol=sym,
            market_id=mid,
            base_decimals=int(info.base_decimal),
            min_order_size_raw=int(spec.min_order_size),
            tick_size_raw=int(spec.tick_size),
            step_size_raw=int(spec.step_size),
        )

        self._specs[sym] = cached

        return cached

    def _snap_size_raw(
        self,
        raw_size: int,
        spec: MarketSpecCache,
    ) -> int:
        step = max(1, spec.step_size_raw)

        snapped = (
            max(0, int(raw_size)) // step
        ) * step

        return max(snapped, spec.min_order_size_raw)

    def _snap_price_raw(
        self,
        raw_price: int,
        spec: MarketSpecCache,
        is_long: bool,
    ) -> int:
        tick = max(1, spec.tick_size_raw)
        p = max(1, int(raw_price))

        if is_long:
            return (p // tick) * tick

        return ((p + tick - 1) // tick) * tick

    def _fetch_orderbook_ticks(
        self,
        market_id: int,
        fallback_mark_raw: int,
    ) -> Tuple[int, int]:

        pm = self.client.perp_market

        for method_name in (
            "orderbook",
            "order_book",
            "get_orderbook",
            "depth",
            "l2_book",
        ):

            fn = getattr(pm, method_name, None)

            if not callable(fn):
                continue

            try:
                book = fn(market_id=market_id)

                bids = getattr(book, "bids", None) or (
                    book.get("bids")
                    if isinstance(book, dict)
                    else None
                )

                asks = getattr(book, "asks", None) or (
                    book.get("asks")
                    if isinstance(book, dict)
                    else None
                )

                best_bid = None
                best_ask = None

                if bids:
                    top_b = bids[0]

                    best_bid = (
                        top_b[0]
                        if isinstance(top_b, (list, tuple))
                        else getattr(top_b, "price", None)
                    )

                if asks:
                    top_a = asks[0]

                    best_ask = (
                        top_a[0]
                        if isinstance(top_a, (list, tuple))
                        else getattr(top_a, "price", None)
                    )

                if best_bid is not None and best_ask is not None:
                    b_raw = int(best_bid)
                    a_raw = int(best_ask)

                    if b_raw > 0 and a_raw > 0:
                        return b_raw, a_raw

            except Exception:
                continue

        return fallback_mark_raw, fallback_mark_raw

    def _tick1_price_raw(
        self,
        *,
        sym: str,
        best_bid_raw: int,
        best_ask_raw: int,
        is_long: bool,
        is_close_order: bool,
        entry_price_raw: Optional[int] = None,
    ) -> int:
        """
        Place one extra tick beyond the current same-side top of book.
        Long: one tick below best bid. Short: one tick above best ask.
        This keeps a small passive buffer without moving far from the market.
        """
        spec = self._get_spec(sym)
        tick = max(1, spec.tick_size_raw)

        if is_long:
            anchor = best_bid_raw if best_bid_raw > 0 else best_ask_raw
            snapped = self._snap_price_raw(anchor, spec, is_long=True)
            price_raw = max(tick, snapped - tick)

            # Keep at least one tick below the ask if the book is valid.
            if best_ask_raw > 0 and price_raw >= best_ask_raw:
                price_raw = max(
                    tick,
                    self._snap_price_raw(
                        best_ask_raw - tick,
                        spec,
                        is_long=True,
                    ),
                )
        else:
            anchor = best_ask_raw if best_ask_raw > 0 else best_bid_raw
            snapped = self._snap_price_raw(anchor, spec, is_long=False)
            price_raw = snapped + tick

            # Keep at least one tick above the bid if the book is valid.
            if best_bid_raw > 0 and price_raw <= best_bid_raw:
                price_raw = self._snap_price_raw(
                    best_bid_raw + tick,
                    spec,
                    is_long=False,
                )

        return int(price_raw)

    def _random_entry_notional(self) -> Decimal:
        low = int(self.cfg.min_notional_usdc * 100)
        high = int(self.cfg.max_notional_usdc * 100)
        if high < low:
            raise ValueError("Invalid notional range")
        cents = random.randint(low, high)
        return Decimal(cents) / Decimal(100)

    def _open_size_raw(
        self,
        mark_price_raw: int,
        sym: str,
    ) -> int:

        spec = self._get_spec(sym)

        mark_dec = from_quote_unit(
            mark_price_raw,
            self.cfg.quote_decimals,
        )

        if mark_dec <= 0:
            return spec.min_order_size_raw

        if self._effective_mode() == "LOW":
            if self.equity is None:
                raise ValueError("Equity unavailable; refusing new entry")
            notional = self.equity * Decimal(25) * Decimal("0.90") / Decimal(4)
        else:
            notional = self._random_entry_notional()

        b_scale = Decimal(10) ** -spec.base_decimals

        base_qty = (
            notional / mark_dec
        ).quantize(
            b_scale,
            rounding=ROUND_DOWN,
        )

        return self._snap_size_raw(
            to_base_unit(
                base_qty,
                spec.base_decimals,
            ),
            spec,
        )

    @staticmethod
    def _extract_order_id(
        res: Any,
        fallback: Optional[int] = None,
    ) -> Optional[int]:

        for attr in ("order_id", "new_order_id", "id"):

            val = getattr(res, attr, None)

            if val is not None:
                return int(val)

        ev = getattr(res, "event", None)

        if isinstance(ev, dict):

            for k in ("order_id", "new_order_id", "orderId"):

                if ev.get(k) is not None:
                    return int(ev[k])

        return fallback

    def _fetch_order_detail(
        self,
        order_id: int,
    ) -> Optional[Any]:

        try:
            return self.client.perp_market.order_info(
                user=self.cfg.subaccount,
                order_id=int(order_id),
            )

        except Exception:
            return None

    def _read_snapshot(self, sym: str):

        spec = self._get_spec(sym)

        mark_raw = int(
            self.client.perp_market.mark_price_for(
                market_id=spec.market_id
            )
        )

        best_bid_raw, best_ask_raw = self._fetch_orderbook_ticks(
            spec.market_id,
            mark_raw,
        )

        positions = self.client.perp_market.user_perp_positions(
            user=self.cfg.subaccount,
            market_ids=[spec.market_id],
        )

        active_orders = [
            o
            for o in self.client.perp_market.user_active_orders(
                user=self.cfg.subaccount
            )
            if int(getattr(o, "market_id", -1)) == spec.market_id
        ]

        active_pos: Optional[tuple[int, bool, int]] = None

        for p in positions:

            raw_amt = int(
                getattr(p, "base_asset_amount", 0)
            )

            if raw_amt != 0:

                is_long_attr = getattr(p, "is_long", None)

                pos_is_long = (
                    bool(is_long_attr)
                    if is_long_attr is not None
                    else raw_amt > 0
                )

                entry_raw = 0

                for attr in (
                    "entry_price",
                    "avg_entry_price",
                    "open_price",
                ):

                    val = getattr(p, attr, None)

                    if val is not None and int(val) > 0:
                        entry_raw = int(val)
                        break

                active_pos = (
                    abs(raw_amt),
                    pos_is_long,
                    entry_raw,
                )

                break

        return (
            spec,
            mark_raw,
            best_bid_raw,
            best_ask_raw,
            active_pos,
            active_orders,
        )

    async def _submit_limit_maker(
        self,
        *,
        sym: str,
        market_id: int,
        is_long: bool,
        size_raw: int,
        price_raw: int,
        is_close_order: bool,
    ) -> None:

        if int(size_raw) <= 0:
            return

        res = await asyncio.to_thread(
            self.client.perp_market.place_perp_order_limit,
            market_id=market_id,
            is_long=is_long,
            size=int(size_raw),
            price=int(price_raw),
            take_profit=None,
            stop_loss=None,
            reduce_only=bool(is_close_order and self._effective_mode() == "LOW"),
            post_only=0 if self._effective_mode() == "LOW" else 1,
        )

        oid = self._extract_order_id(res)

        if oid is not None:

            self._tracked[sym] = TrackedOrder(
                oid,
                is_long,
                is_close_order,
                int(price_raw),
                int(size_raw),
            )

        if is_close_order:

            await self.log_close(
                sym,
                is_long,
                int(price_raw),
                int(size_raw),
            )

        else:

            self._entry_price_raw[sym] = int(price_raw)

            await self.log_open(
                sym,
                is_long,
                int(price_raw),
                int(size_raw),
            )
            if self._effective_mode() == "LOW":
                self._low_side_map[sym] = not is_long

    async def _atomic_modify_maker(
        self,
        *,
        sym: str,
        market_id: int,
        order_id: int,
        is_long: bool,
        new_price_raw: int,
        remaining_size_raw: int,
        is_close_order: bool,
    ) -> None:

        if int(remaining_size_raw) <= 0:
            return

        try:

            res = await asyncio.to_thread(
                self.client.perp_market.modify_order,
                market_id=market_id,
                order_id=int(order_id),
                is_long=is_long,
                price=int(new_price_raw),
                size=int(remaining_size_raw),
                new_total_quantity=None,
                take_profit=None,
                stop_loss=None,
                reduce_only=bool(is_close_order and self._effective_mode() == "LOW"),
                post_only=0 if self._effective_mode() == "LOW" else 1,
            )

        except Exception as exc:

            if (
                "OrderNotFound" in str(exc)
                or "22_13" in str(exc)
            ):

                self._tracked.pop(sym, None)
                return

            raise

        new_oid = self._extract_order_id(
            res,
            fallback=int(order_id),
        )

        self._tracked[sym] = TrackedOrder(
            int(new_oid),
            is_long,
            is_close_order,
            int(new_price_raw),
            int(remaining_size_raw),
        )

        await self.log_modify(
            sym,
            is_long,
            int(new_price_raw),
            int(remaining_size_raw),
        )

    async def _cancel_order(
        self,
        sym: str,
        market_id: int,
        order_id: int,
    ) -> None:

        try:

            await asyncio.to_thread(
                self.client.perp_market.cancel_order,
                market_id=market_id,
                order_id=int(order_id),
            )

        except Exception as exc:

            if (
                "OrderNotFound" not in str(exc)
                and "22_13" not in str(exc)
            ):
                raise

        finally:
            self._tracked.pop(sym, None)

    async def _symbol_loop(self, sym: str) -> None:

        while not self._stop.is_set():

            try:

                (
                    spec,
                    mark_raw,
                    best_bid_raw,
                    best_ask_raw,
                    active_pos,
                    active_orders,
                ) = await asyncio.to_thread(
                    self._read_snapshot,
                    sym,
                )

                if active_pos is not None:

                    if self._effective_mode() == "LOW":
                        entry_remainders = [o for o in active_orders if bool(getattr(o, "is_long", False)) == bool(active_pos[1])]
                        if entry_remainders:
                            for pending_entry in entry_remainders:
                                await self._cancel_order(sym, spec.market_id, int(getattr(pending_entry, "order_id")))
                            await asyncio.sleep(self.cfg.poll_interval_sec)
                            continue
                        active_orders = [o for o in active_orders if bool(getattr(o, "is_long", False)) != bool(active_pos[1])]

                    (
                        pos_size_raw,
                        pos_is_long,
                        pos_entry_raw,
                    ) = active_pos

                    entry_raw = (
                        pos_entry_raw
                        if pos_entry_raw > 0
                        else self._entry_price_raw.get(sym, 0)
                    )

                    if entry_raw > 0:
                        self._entry_price_raw[sym] = entry_raw

                    close_is_long = not pos_is_long

                    expected_close_price = (
                        self._mode_price_raw(mark_raw, sym, close_is_long, True)
                        if self._effective_mode() == "LOW"
                        else self._tick1_price_raw(
                            sym=sym,
                            best_bid_raw=best_bid_raw,
                            best_ask_raw=best_ask_raw,
                            is_long=close_is_long,
                            is_close_order=True,
                            entry_price_raw=(entry_raw if entry_raw > 0 else None),
                        )
                    )

                    if active_orders:

                        order = active_orders[0]

                        oid = int(
                            getattr(order, "order_id")
                        )

                        detail = await asyncio.to_thread(
                            self._fetch_order_detail,
                            oid,
                        )

                        rem_raw = (
                            int(getattr(detail, "size_remain", 0))
                            if detail is not None
                            else pos_size_raw
                        )

                        target_rem = min(
                            pos_size_raw,
                            rem_raw,
                        )

                        prev = self._tracked.get(sym)

                        last_price = (
                            prev.target_price_raw
                            if prev and prev.is_close_order
                            else -1
                        )

                        if (
                            target_rem > 0
                            and expected_close_price != last_price
                        ):

                            await self._atomic_modify_maker(
                                sym=sym,
                                market_id=spec.market_id,
                                order_id=oid,
                                is_long=close_is_long,
                                new_price_raw=expected_close_price,
                                remaining_size_raw=target_rem,
                                is_close_order=True,
                            )

                    else:

                        await self._submit_limit_maker(
                            sym=sym,
                            market_id=spec.market_id,
                            is_long=close_is_long,
                            size_raw=pos_size_raw,
                            price_raw=expected_close_price,
                            is_close_order=True,
                        )

                else:

                    self._entry_price_raw.pop(sym, None)

                    mode = self._effective_mode()
                    if mode == "WAIT":
                        await asyncio.sleep(self.cfg.poll_interval_sec)
                        continue
                    allowed = sym in self._effective_symbols()
                    open_side = (
                        self._low_side_map.setdefault(sym, sym in {"SOL", "BTC"})
                        if mode == "LOW"
                        else self._next_initial_side(sym)
                    )

                    if active_orders:

                        if not allowed:
                            for stale in active_orders:
                                await self._cancel_order(sym, spec.market_id, int(getattr(stale, "order_id")))
                            await asyncio.sleep(self.cfg.poll_interval_sec)
                            continue

                        order = active_orders[0]
                        open_side = bool(getattr(order, "is_long", open_side))
                        if mode == "LOW":
                            self._low_side_map[sym] = not open_side

                        oid = int(
                            getattr(order, "order_id")
                        )

                        detail = await asyncio.to_thread(
                            self._fetch_order_detail,
                            oid,
                        )

                        if detail is None:

                            self._tracked.pop(sym, None)

                            await asyncio.sleep(
                                self.cfg.poll_interval_sec
                            )

                            continue

                        orig_raw = int(
                            getattr(detail, "size", 0)
                        )

                        rem_raw = int(
                            getattr(detail, "size_remain", 0)
                        )

                        filled_raw = int(
                            getattr(
                                detail,
                                "size_filled",
                                max(0, orig_raw - rem_raw),
                            )
                        )

                        if rem_raw <= 0:

                            self._tracked.pop(sym, None)

                            await asyncio.sleep(
                                self.cfg.poll_interval_sec
                            )

                            continue

                        desired_remaining = (
                            self._open_size_raw(mark_raw, sym)
                            if mode == "LOW" and filled_raw == 0
                            else rem_raw
                        )

                        expected_open_price = (
                            self._mode_price_raw(mark_raw, sym, open_side, False)
                            if mode == "LOW"
                            else self._tick1_price_raw(
                                sym=sym,
                                best_bid_raw=best_bid_raw,
                                best_ask_raw=best_ask_raw,
                                is_long=open_side,
                                is_close_order=False,
                            )
                        )

                        prev = self._tracked.get(sym)

                        last_price = (
                            prev.target_price_raw
                            if prev and not prev.is_close_order
                            else -1
                        )

                        if expected_open_price != last_price or desired_remaining != rem_raw:

                            if filled_raw > 0 and rem_raw > 0:

                                await self._cancel_order(
                                    sym,
                                    spec.market_id,
                                    oid,
                                )

                                continue

                            await self._atomic_modify_maker(
                                sym=sym,
                                market_id=spec.market_id,
                                order_id=oid,
                                is_long=open_side,
                                new_price_raw=expected_open_price,
                                remaining_size_raw=desired_remaining,
                                is_close_order=False,
                            )

                    else:

                        if not allowed:
                            await asyncio.sleep(self.cfg.poll_interval_sec)
                            continue

                        self._tracked.pop(sym, None)

                        open_sz = self._open_size_raw(
                            mark_raw,
                            sym,
                        )

                        open_pr = (
                            self._mode_price_raw(mark_raw, sym, open_side, False)
                            if mode == "LOW"
                            else self._tick1_price_raw(
                                sym=sym,
                                best_bid_raw=best_bid_raw,
                                best_ask_raw=best_ask_raw,
                                is_long=open_side,
                                is_close_order=False,
                            )
                        )

                        await self._submit_limit_maker(
                            sym=sym,
                            market_id=spec.market_id,
                            is_long=open_side,
                            size_raw=open_sz,
                            price_raw=open_pr,
                            is_close_order=False,
                        )

            except asyncio.CancelledError:
                break

            except Exception as exc:

                await self.log_error(sym, exc)

                if not self.cfg.auto_restart_loop:
                    break

            await asyncio.sleep(
                self.cfg.poll_interval_sec
            )

    async def _enable_locked(self, sym: str) -> None:

        self._enabled.add(sym)

        self._open_side_map.setdefault(sym, bool(random.getrandbits(1)))

        await asyncio.to_thread(
            self._get_spec,
            sym,
        )

        task = self._tasks.get(sym)
        if task is None or task.done():
            self._tasks[sym] = asyncio.create_task(
                self._symbol_loop(sym),
                name=f"perp-{sym}",
            )

    async def _disable_locked(self, sym: str) -> None:
        self._enabled.discard(sym)
        # Keep the market worker alive: it must continue managing and closing
        # existing positions even when new entries are disabled.

    async def enable_symbols(
        self,
        symbols: list[str],
    ) -> list[str]:

        msgs: list[str] = []

        async with self._ctrl_lock:

            for raw in symbols:

                sym = raw.strip().upper()

                if sym not in SUPPORTED_SYMBOLS:

                    msgs.append(
                        f"invalid symbol: {raw}"
                    )

                elif sym in self._enabled:

                    msgs.append(
                        f"{sym}: already running"
                    )

                else:

                    await self._enable_locked(sym)

                    msgs.append(
                        f"{sym}: enabled"
                    )

        return msgs

    async def disable_symbols(
        self,
        symbols: list[str],
    ) -> list[str]:

        msgs: list[str] = []

        async with self._ctrl_lock:

            for raw in symbols:

                sym = raw.strip().upper()

                if sym not in self._enabled:

                    msgs.append(
                        f"{sym}: already stopped"
                    )

                else:

                    await self._disable_locked(sym)

                    msgs.append(
                        f"{sym}: disabled"
                    )

        return msgs

    async def set_symbols(
        self,
        symbols: list[str],
    ) -> str:

        target = {
            s.strip().upper()
            for s in symbols
            if s.strip().upper() in SUPPORTED_SYMBOLS
        }

        async with self._ctrl_lock:

            # On the first startup, randomly distribute exactly half the
            # markets to Long and the remainder to Short (odd count rounds up).
            if not self._enabled and target:
                shuffled = list(target)
                random.shuffle(shuffled)
                long_count = (len(shuffled) + 1) // 2
                for index, market in enumerate(shuffled):
                    self._open_side_map[market] = index < long_count

            for sym in list(self._enabled - target):

                await self._disable_locked(sym)

            for sym in list(target - self._enabled):

                await self._enable_locked(sym)

        return self.status_text()

    def status_text(self) -> str:

        active = sorted(self._enabled)

        return (
            f"active ({len(active)}): "
            f"{', '.join(active) if active else 'none'}"
        )

    async def web_control_loop(self) -> None:
        """Apply pair selections written by the Render web control page."""
        last_target: Optional[tuple[str, ...]] = None
        while not self._stop.is_set():
            try:
                if PAIR_CONTROL_FILE.is_file():
                    raw = json.loads(PAIR_CONTROL_FILE.read_text(encoding="utf-8"))
                    requested = raw.get("enabled", []) if isinstance(raw, dict) else []
                    if isinstance(requested, list):
                        target = tuple(sorted({
                            str(item).strip().upper()
                            for item in requested
                            if str(item).strip().upper() in SUPPORTED_SYMBOLS
                        }))
                        if target != last_target:
                            await self.set_symbols(list(target))
                            await self._emit(
                                f"{_now_str()} | Pair Control | {self.status_text()}"
                            )
                            last_target = target
            except Exception as exc:
                await self.log_error("CONTROL", exc)
            await asyncio.sleep(1.0)

    async def terminal_loop(self) -> None:

        print(
            "Commands: enable <SYM...> | disable <SYM...> "
            "| set <SYM...> | status | quit",
            flush=True,
        )

        loop = asyncio.get_running_loop()

        while not self._stop.is_set():

            try:

                line = await loop.run_in_executor(
                    None,
                    sys.stdin.readline,
                )

            except Exception:

                await asyncio.sleep(2.0)
                continue

            if not line:

                await asyncio.sleep(5.0)
                continue

            parts = shlex.split(line.strip())

            if not parts:
                continue

            cmd, args = parts[0].lower(), parts[1:]

            if cmd in {"quit", "exit"}:

                self._stop.set()

                await self.set_symbols([])

                break

            elif cmd == "status":

                print(
                    self.status_text(),
                    flush=True,
                )

            elif cmd == "enable":

                for m in await self.enable_symbols(args):
                    print(m, flush=True)

            elif cmd == "disable":

                for m in await self.disable_symbols(args):
                    print(m, flush=True)

            elif cmd == "set":

                print(
                    await self.set_symbols(args),
                    flush=True,
                )

    async def run(
        self,
        initial_symbols: Optional[list[str]] = None,
    ) -> None:

        try:

            if initial_symbols:
                await self.set_symbols(initial_symbols)
            # Start all eight workers so disabled markets still manage exits.
            for sym in sorted(SUPPORTED_SYMBOLS):
                if sym not in self._tasks or self._tasks[sym].done():
                    await asyncio.to_thread(self._get_spec, sym)
                    self._tasks[sym] = asyncio.create_task(self._symbol_loop(sym), name=f"perp-{sym}")
            self._equity_task = asyncio.create_task(self._equity_loop(), name="account-equity-loop")

            control_task = asyncio.create_task(
                self.web_control_loop(), name="web-pair-control"
            )
            try:
                await self.terminal_loop()
            finally:
                control_task.cancel()
                try:
                    await control_task
                except asyncio.CancelledError:
                    pass

        finally:

            self._stop.set()
            for task in list(self._tasks.values()):
                if not task.done():
                    task.cancel()
            if self._equity_task is not None and not self._equity_task.done():
                self._equity_task.cancel()
            await asyncio.gather(*self._tasks.values(), *([self._equity_task] if self._equity_task else []), return_exceptions=True)
            self.client.close()


if __name__ == "__main__":

    cfg = BotConfig()

    bot = PerpAutonomousBot(cfg)

    raw_init = os.getenv(
        "INITIAL_SYMBOLS",
        ",".join(DEFAULT_SYMBOLS),
    )

    init_list = [
        s.strip().upper()
        for s in raw_init.split(",")
        if s.strip()
    ]

    asyncio.run(
        bot.run(init_list)
    )
