from __future__ import annotations

import asyncio
import importlib
import json
import os
import random
import re
import shlex
import sys
import time

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, ROUND_DOWN
from pathlib import Path
from typing import Any, Dict, Optional, Set, Tuple


ORDER_SEQUENCE: tuple[tuple[str, bool], ...] = (
    ("BTC", True), ("ETH", False), ("SOL", True), ("DOGE", False),
    ("HYPE", True), ("ZEC", False), ("SUI", True), ("GOLD", False),
)
DEFAULT_SYMBOLS: tuple[str, ...] = tuple(sym for sym, _ in ORDER_SEQUENCE)
SUPPORTED_SYMBOLS: Set[str] = set(DEFAULT_SYMBOLS)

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
CYCLE_STATE_FILE = Path(__file__).resolve().parent / "cycle-state.json"


def _load_cycle_index() -> int:
    try:
        data = json.loads(CYCLE_STATE_FILE.read_text(encoding="utf-8"))
        index = int(data.get("next_index", 0)) if isinstance(data, dict) else 0
        return index % len(ORDER_SEQUENCE)
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return 0


def _save_cycle_index(index: int) -> None:
    tmp = CYCLE_STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps({"next_index": int(index) % len(ORDER_SEQUENCE)}), encoding="utf-8")
    os.replace(tmp, CYCLE_STATE_FILE)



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

    return raw[:240]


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


def _load_sdk_components() -> tuple[Any, Any, Any, Any, Any]:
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

            return (
                client_mod.ChainClient,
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

    min_notional_usdc: Decimal = Decimal("2000")
    max_notional_usdc: Decimal = Decimal("3000")
    cycle_interval_sec: float = 30.0
    position_hold_sec: float = 20.0

    default_is_long: bool = True

    quote_decimals: int = field(
        default_factory=lambda: int(
            os.getenv("QUOTE_DECIMALS", "6")
        )
    )

    poll_interval_sec: float = 0.10
    close_retry_interval_sec: float = 0.25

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
            wait_for_finalized=False,
        )
        # Read unified-account equity (not only free perp collateral) for sizing.
        api_module = importlib.import_module("deepx_sdk.api")
        self.api = api_module.ApiClient(net=cfg.net)

        self._specs: Dict[str, MarketSpecCache] = {}
        self._enabled: Set[str] = set()
        self._tasks: Dict[str, asyncio.Task] = {}
        self._tracked: Dict[str, TrackedOrder] = {}
        self._entry_price_raw: Dict[str, int] = {}
        self._open_side_map: Dict[str, bool] = {}
        self._next_entry_at: Dict[str, float] = {}
        self._next_close_at: Dict[str, float] = {}

        self._stop = asyncio.Event()
        self._ctrl_lock = asyncio.Lock()
        self._io_lock = asyncio.Lock()

    def _next_initial_side(self, sym: str) -> bool:
        sym = sym.upper()
        if sym not in SUPPORTED_SYMBOLS:
            raise ValueError(f"Unsupported symbol: {sym}")
        return self._open_side_map.setdefault(sym, bool(random.getrandbits(1)))

    async def _emit(self, line: str) -> None:
        async with self._io_lock:
            print(line, flush=True)

    async def log_open(
        self,
        sym: str,
        is_long: bool,
        price_raw: int,
    ) -> None:
        side = "Long" if is_long else "Short"

        price_str = str(
            from_quote_unit(price_raw, self.cfg.quote_decimals)
        )

        await self._emit(
            f"{_now_str()} | Open | {sym} | {side} | {price_str}"
        )

    async def log_close(
        self,
        sym: str,
        is_long: bool,
        price_raw: int,
    ) -> None:
        side = "Long" if is_long else "Short"

        price_str = str(
            from_quote_unit(price_raw, self.cfg.quote_decimals)
        )

        await self._emit(
            f"{_now_str()} | Close | {sym} | {side} | {price_str}"
        )

    async def log_modify(
        self,
        sym: str,
        is_long: bool,
        price_raw: int,
    ) -> None:
        side = "Long" if is_long else "Short"

        price_str = str(
            from_quote_unit(price_raw, self.cfg.quote_decimals)
        )

        await self._emit(
            f"{_now_str()} | Modify | {sym} | {side} | {price_str}"
        )

    async def log_error(
        self,
        sym: str,
        exc: Exception,
    ) -> None:
        await self._emit(
            f"{_now_str()} | Error | {sym} | {_short_err(exc)}"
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

    def _random_entry_notional(self) -> Decimal:
        low = int(self.cfg.min_notional_usdc * 100)
        high = int(self.cfg.max_notional_usdc * 100)
        if high < low:
            raise ValueError("Invalid notional range")
        cents = random.randint(low, high)
        return Decimal(cents) / Decimal(100)

    def _account_equity_usdc(self) -> Decimal:
        """Calculate DeepX account equity from deposits, borrows and live perp PnL/funding.

        DeepX portfolio summaries expose totalDepositsUsd / totalBorrowsUsd;
        live perp position snapshots expose unrealizedPnl / fundingPayment.
        These are USD values, not risk-adjusted totalCollateral.
        """
        address = self.cfg.subaccount
        portfolio_response = self.api.v1.account.subaccount_portfolio(
            address=address,
            include=["balances"],
            auto_borrow=False,
        )

        def unwrap(value: Any) -> Any:
            # REST responses may wrap the payload in data/result/portfolio.
            current = value
            for _ in range(4):
                if not isinstance(current, dict):
                    break
                next_value = None
                for key in ("data", "result", "portfolio", "account"):
                    candidate = current.get(key)
                    if isinstance(candidate, (dict, list)):
                        next_value = candidate
                        break
                if next_value is None:
                    break
                current = next_value
            return current

        portfolio = unwrap(portfolio_response)
        if isinstance(portfolio, list):
            portfolio = next((x for x in portfolio if isinstance(x, dict)), None)
        if not isinstance(portfolio, dict):
            raise RuntimeError(
                f"Unexpected DeepX portfolio response type: {type(portfolio).__name__}"
            )

        def find_decimal(obj: Any, keys: tuple[str, ...]) -> Optional[Decimal]:
            if isinstance(obj, dict):
                for key in keys:
                    value = obj.get(key)
                    if value is not None and str(value).strip() != "":
                        try:
                            return Decimal(str(value))
                        except Exception as exc:
                            raise RuntimeError(
                                f"Invalid DeepX portfolio field {key}: {value!r}"
                            ) from exc
                for value in obj.values():
                    found = find_decimal(value, keys)
                    if found is not None:
                        return found
            elif isinstance(obj, list):
                for item in obj:
                    found = find_decimal(item, keys)
                    if found is not None:
                        return found
            return None

        deposits = find_decimal(
            portfolio, ("totalDepositsUsd", "totalDeposits", "total_deposits_usd")
        )
        borrows = find_decimal(
            portfolio, ("totalBorrowsUsd", "totalBorrows", "total_borrows_usd")
        )

        # Prefer an explicit net account value if this API version supplies it.
        explicit_equity = find_decimal(
            portfolio,
            ("netAccountValueUsd", "netAccountValue", "accountEquityUsd",
             "accountEquity", "account_equity", "equityUsd"),
        )
        if explicit_equity is not None:
            if explicit_equity <= 0:
                raise RuntimeError(
                    f"DeepX account equity is not positive: {explicit_equity}"
                )
            return explicit_equity

        if deposits is None or borrows is None:
            keys = list(portfolio.keys())
            raise RuntimeError(
                "DeepX portfolio response is missing totalDepositsUsd or "
                f"totalBorrowsUsd; received fields={keys}"
            )

        positions_response = self.api.v1.account.subaccount_perp_positions(
            address=address
        )
        positions = unwrap(positions_response)
        if isinstance(positions, dict):
            # Some API versions wrap the position array under a named collection.
            for key in ("positions", "items", "results"):
                if isinstance(positions.get(key), list):
                    positions = positions[key]
                    break
        if positions is None:
            positions = []
        if not isinstance(positions, list):
            raise RuntimeError(
                f"Unexpected DeepX positions response type: {type(positions).__name__}"
            )

        unsettled_pnl = Decimal("0")
        unsettled_funding = Decimal("0")
        for position in positions:
            if not isinstance(position, dict):
                continue
            pnl_value = position.get(
                "unrealizedPnl",
                position.get("unrealizedPnlUsd", position.get("unsettledPnl", "0")),
            )
            funding_value = position.get(
                "fundingPayment",
                position.get(
                    "unsettledFundingUsd",
                    position.get("unsettledFunding", "0"),
                ),
            )
            try:
                unsettled_pnl += Decimal(str(pnl_value or "0"))
                unsettled_funding += Decimal(str(funding_value or "0"))
            except Exception as exc:
                raise RuntimeError(
                    f"Invalid live position PnL/funding fields: {position!r}"
                ) from exc

        equity = deposits - borrows + unsettled_pnl + unsettled_funding
        if equity <= 0:
            raise RuntimeError(
                "Calculated DeepX account equity is not positive: "
                f"deposits={deposits}, borrows={borrows}, "
                f"unsettledPnl={unsettled_pnl}, funding={unsettled_funding}"
            )
        return equity

    def _open_size_raw(
        self,
        mark_price_raw: int,
        sym: str,
    ) -> int:
        """Size an entry from 95% of unified account equity and effective leverage.

        DeepX leverage values are scaled by 1,000 (e.g. 10x = 10,000).
        Equity is read in USDC from the subaccount portfolio API; the mark
        price and resulting quantity use the market's chain base units.
        """
        spec = self._get_spec(sym)
        if int(mark_price_raw) <= 0:
            raise ValueError(f"{sym}: invalid mark price")

        perp = self.client.perp_market
        equity_usdc = self._account_equity_usdc()
        equity_raw = int(
            (equity_usdc * (Decimal(10) ** self.cfg.quote_decimals))
            .to_integral_value(rounding=ROUND_DOWN)
        )
        leverage_scaled = int(
            perp.effective_leverage_for(
                market_id=spec.market_id,
                subaccount=self.cfg.subaccount,
            )
        )
        if equity_raw <= 0:
            raise ValueError("Subaccount total account equity is not positive")
        if leverage_scaled <= 0:
            raise ValueError(f"{sym}: effective leverage is zero")

        # Initial entry target = exactly 95% of total unified-account equity
        # as the margin budget, multiplied by DeepX's effective leverage.
        # Exchange risk limits can still reject an order; never silently
        # substitute a smaller percentage of the requested account equity.
        numerator = (
            Decimal(equity_raw)
            * Decimal("0.95")
            * Decimal(leverage_scaled)
            * (Decimal(10) ** spec.base_decimals)
        )
        denominator = Decimal(1000) * Decimal(int(mark_price_raw))
        raw_qty = int((numerator / denominator).to_integral_value(rounding=ROUND_DOWN))
        step = max(1, spec.step_size_raw)
        raw_qty = (raw_qty // step) * step
        if raw_qty < spec.min_order_size_raw:
            raise ValueError(
                f"{sym}: full-collateral size is below market minimum "
                f"({raw_qty} < {spec.min_order_size_raw})"
            )
        return raw_qty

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

    async def _submit_ioc_taker(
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
            self.client.perp_market.place_perp_order_ioc,
            market_id=market_id,
            is_long=is_long,
            size=int(size_raw),
            price=int(price_raw),
            reduce_only=is_close_order,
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

            self._next_close_at[sym] = (
                time.monotonic() + self.cfg.close_retry_interval_sec
            )

            await self.log_close(
                sym,
                is_long,
                int(price_raw),
            )

        else:

            self._entry_price_raw[sym] = int(price_raw)
            self._next_entry_at[sym] = time.monotonic() + self.cfg.cycle_interval_sec

            await self.log_open(
                sym,
                is_long,
                int(price_raw),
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

        while not self._stop.is_set() and sym in self._enabled:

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

                    if active_orders:
                        for order in active_orders:
                            await self._cancel_order(
                                sym,
                                spec.market_id,
                                int(getattr(order, "order_id")),
                            )
                        continue

                    if time.monotonic() < self._next_close_at.get(sym, 0.0):
                        await asyncio.sleep(self.cfg.poll_interval_sec)
                        continue

                    close_price = self._snap_price_raw(
                        mark_raw,
                        spec,
                        close_is_long,
                    )

                    await self._submit_ioc_taker(
                        sym=sym,
                        market_id=spec.market_id,
                        is_long=close_is_long,
                        size_raw=pos_size_raw,
                        price_raw=close_price,
                        is_close_order=True,
                    )

                else:

                    self._entry_price_raw.pop(sym, None)

                    open_side = self._next_initial_side(sym)

                    if active_orders:
                        for order in active_orders:
                            await self._cancel_order(
                                sym,
                                spec.market_id,
                                int(getattr(order, "order_id")),
                            )
                        continue

                    if time.monotonic() < self._next_entry_at.get(sym, 0.0):
                        await asyncio.sleep(
                            min(
                                self.cfg.poll_interval_sec,
                                max(0.0, self._next_entry_at[sym] - time.monotonic()),
                            )
                        )
                        continue

                    open_sz = self._open_size_raw(mark_raw, sym)

                    open_pr = self._snap_price_raw(
                        mark_raw,
                        spec,
                        open_side,
                    )

                    await self._submit_ioc_taker(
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
        side = dict(ORDER_SEQUENCE).get(sym)
        if side is not None:
            self._open_side_map[sym] = side
        await asyncio.to_thread(self._get_spec, sym)

    async def _disable_locked(self, sym: str) -> None:
        self._enabled.discard(sym)
        self._tracked.pop(sym, None)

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

            # Each market keeps its configured ORDER_SEQUENCE side.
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

    def _read_position_for_sequence(self, sym: str):
        spec = self._get_spec(sym)
        positions = self.client.perp_market.user_perp_positions(
            user=self.cfg.subaccount, market_ids=[spec.market_id]
        )
        for p in positions:
            amount = int(getattr(p, "base_asset_amount", 0))
            if amount:
                side_attr = getattr(p, "is_long", None)
                is_long = bool(side_attr) if side_attr is not None else amount > 0
                return abs(amount), is_long, int(getattr(p, "entry_price", 0) or 0)
        return 0, None, 0

    def _taker_price_raw(self, sym: str, is_buy: bool) -> int:
        spec = self._get_spec(sym)
        mark = int(self.client.perp_market.mark_price_for(market_id=spec.market_id))
        bid, ask = self._fetch_orderbook_ticks(spec.market_id, mark)
        # IOC buy crosses the ask; IOC sell crosses the bid.
        raw = ask if is_buy else bid
        tick = max(1, spec.tick_size_raw)
        if is_buy:
            return max(tick, ((int(raw) + tick - 1) // tick) * tick)
        return max(tick, (int(raw) // tick) * tick)

    def _find_sequence_limit_order(self, sym: str, is_long: bool):
        """Return active GTC order details, including fills on this order ID."""
        spec = self._get_spec(sym)
        orders = self.client.perp_market.user_active_orders(
            user=self.cfg.subaccount
        )
        for order in orders:
            if int(getattr(order, "market_id", -1)) != spec.market_id:
                continue
            order_id = int(getattr(order, "order_id"))
            try:
                detail = self.client.perp_market.order_info(user=self.cfg.subaccount, order_id=order_id)
            except Exception as exc:
                if self._chain_code(exc, "22_13") or "OrderNotFound" in str(exc):
                    continue
                raise
            if (
                bool(getattr(detail, "is_long", False)) == bool(is_long)
                and int(getattr(detail, "order_type", -1)) == 0
                and int(getattr(detail, "size_remain", 0)) > 0
            ):
                return (
                    order_id,
                    int(getattr(detail, "price", 0)),
                    int(getattr(detail, "size_remain", 0)),
                    int(getattr(detail, "size_filled", 0)),
                )
        return None

    @staticmethod
    def _chain_code(exc: Exception, code: str) -> bool:
        raw = str(exc)
        return code in raw or code.replace("_", "") in raw

    def _order_info_safe(self, order_id: int):
        try:
            return self.client.perp_market.order_info(
                user=self.cfg.subaccount, order_id=int(order_id)
            )
        except Exception as exc:
            if self._chain_code(exc, "22_13") or "OrderNotFound" in str(exc):
                return None
            raise

    async def _cancel_order_safe(self, market_id: int, order_id: int) -> bool:
        try:
            await asyncio.to_thread(self.client.perp_market.cancel_order,
                                    market_id=int(market_id), order_id=int(order_id))
            return True
        except Exception as exc:
            if self._chain_code(exc, "22_13") or "OrderNotFound" in str(exc):
                return False
            raise

    async def _modify_order_safe(self, *, sym: str, market_id: int, order_id: int,
                                 is_long: bool, price: int, new_total_quantity: int,
                                 reduce_only: bool):
        try:
            return await asyncio.to_thread(
                self.client.perp_market.modify_order,
                market_id=int(market_id), order_id=int(order_id),
                is_long=bool(is_long), price=int(price),
                new_total_quantity=int(new_total_quantity),
                order_type=0, post_only=0, reduce_only=bool(reduce_only),
            )
        except Exception as exc:
            if self._chain_code(exc, "22_13") or "OrderNotFound" in str(exc):
                await self._emit(f"{_now_str()} | Order Gone | {sym} | OrderID={order_id}; refresh state")
                return None
            if reduce_only and (self._chain_code(exc, "22_42") or "InvalidReduceOnlySize" in str(exc)):
                await self._cancel_order_safe(market_id, order_id)
                await self._emit(f"{_now_str()} | Close Resync | {sym} | stale reduce-only size; reread position")
                return None
            if not reduce_only and (self._chain_code(exc, "22_70") or "LeverageCapExceeded" in str(exc)):
                await self._emit(f"{_now_str()} | Size Rejected | {sym} | leverage cap during modify; shrink target")
                return "CAP"
            raise

    async def _maintain_sequence_limit(
        self,
        *,
        sym: str,
        market_id: int,
        is_long: bool,
        remaining_size: int,
        is_close: bool,
        allow_modify: bool = True,
    ) -> str:
        if remaining_size <= 0:
            return "complete"

        # Best ask for buys / best bid for sells: a marketable GTC limit.
        # post_only=0 permits the order to execute as Taker immediately.
        price = await asyncio.to_thread(
            self._taker_price_raw, sym, is_long
        )
        existing = await asyncio.to_thread(
            self._find_sequence_limit_order, sym, is_long
        )

        if existing is None:
            try:
                result = await asyncio.to_thread(
                    self.client.perp_market.place_perp_order,
                    market_id=market_id, is_long=is_long, size=int(remaining_size),
                    price=int(price), order_type=0, post_only=0, reduce_only=is_close,
                )
            except Exception as exc:
                if is_close and (self._chain_code(exc, "22_42") or "InvalidReduceOnlySize" in str(exc)):
                    await self._emit(f"{_now_str()} | Close Resync | {sym} | position changed before submit")
                    return "resync"
                if not is_close and (self._chain_code(exc, "22_70") or "LeverageCapExceeded" in str(exc)):
                    await self._emit(f"{_now_str()} | Size Rejected | {sym} | leverage cap; reduce entry size")
                    return "cap"
                raise
            order_id = self._extract_order_id(result)
            await self._emit(
                f"{_now_str()} | Submit | {sym} | "
                f"{'Close' if is_close else 'Open'} | "
                f"{'Long' if is_long else 'Short'} | {price}"
                + (f" | OrderID={order_id}" if order_id is not None else "")
            )
            return "placed"

        order_id, old_price, old_remaining, old_filled = existing
        # Modify only when price has moved. The SDK's new_total_quantity is
        # relative to THIS order ID, so include its fills plus the exact
        # currently-unfilled position/order remainder.
        if old_price != price:
            if not allow_modify:
                await self._cancel_order_safe(market_id, int(order_id))
                await self._emit(
                    f"{_now_str()} | Cancel Remainder | {sym} | "
                    f"{'Close' if is_close else 'Open'} | remaining={old_remaining}"
                )
                return "cancelled"

            result = await self._modify_order_safe(
                sym=sym, market_id=market_id, order_id=order_id,
                is_long=is_long, price=int(price),
                new_total_quantity=int(remaining_size + old_filled),
                reduce_only=is_close,
            )
            if result == "CAP":
                return "cap"
            if result is None:
                return "resync"
            new_id = self._extract_order_id(result, fallback=order_id)
            await self._emit(
                f"{_now_str()} | Modify | {sym} | "
                f"{'Close' if is_close else 'Open'} | "
                f"{'Long' if is_long else 'Short'} | {price}"
                + (f" | OrderID={new_id}" if new_id is not None else "")
            )
            return "modified"

        return "unchanged"

    async def _trade_sequence_pair(self, sym: str, is_long: bool) -> None:
        started = time.monotonic()
        spec = await asyncio.to_thread(self._get_spec, sym)
        mark = int(await asyncio.to_thread(
            self.client.perp_market.mark_price_for, market_id=spec.market_id
        ))
        target_size = await asyncio.to_thread(self._open_size_raw, mark, sym)
        await self._emit(
            f"{_now_str()} | Cycle | {sym} | {'LONG' if is_long else 'SHORT'} "
            f"| 95% total account equity size={target_size}"
        )

        # Entry: allow one price-drift modification only. If price moves away
        # again after that amendment, cancel only the still-unfilled remainder.
        entry_modified = False
        entry_abandoned = False
        while not self._stop.is_set():
            current_size, current_side, _ = await asyncio.to_thread(
                self._read_position_for_sequence, sym
            )
            if current_size >= target_size and current_side == is_long:
                break
            if current_size and current_side != is_long:
                raise RuntimeError(
                    f"{sym}: existing opposite-side position detected; refusing to add risk"
                )
            remaining = max(0, target_size - current_size)
            if remaining <= 0:
                break
            action = await self._maintain_sequence_limit(
                sym=sym,
                market_id=spec.market_id,
                is_long=is_long,
                remaining_size=remaining,
                is_close=False,
                allow_modify=not entry_modified,
            )
            if action == "modified":
                entry_modified = True
            elif action == "cancelled":
                entry_abandoned = True
                break
            elif action == "cap":
                raise RuntimeError(
                    f"{sym}: DeepX rejected the exact 95% total-equity entry size "
                    "under its live leverage/margin cap; refusing to silently resize"
                )
            await asyncio.sleep(self.cfg.poll_interval_sec)

        current_size, current_side, entry_price = await asyncio.to_thread(
            self._read_position_for_sequence, sym
        )
        if current_size <= 0 or current_side != is_long:
            if entry_abandoned:
                await self._emit(f"{_now_str()} | Entry Skipped | {sym} | no fill after one modify; moving to next symbol")
                return
            raise RuntimeError(f"{sym}: entry did not produce the requested position")
        await self.log_open(sym, is_long, entry_price or mark)

        # Hold for the configured interval after the full entry is confirmed.
        hold_until = time.monotonic() + self.cfg.position_hold_sec
        while not self._stop.is_set() and time.monotonic() < hold_until:
            await asyncio.sleep(min(0.1, max(0.0, hold_until - time.monotonic())))

        # Close: same GTC + post_only=0 behaviour, with price/remaining quantity
        # updated by modify_order until the position is confirmed flat.
        last_close_price = 0
        close_total_size: Optional[int] = None
        while not self._stop.is_set():
            current_size, current_side, _ = await asyncio.to_thread(
                self._read_position_for_sequence, sym
            )
            if current_size <= 0:
                break
            if current_side != is_long:
                raise RuntimeError(f"{sym}: position side changed during close")
            close_is_long = not is_long
            # Freeze the original close total once. On later partial fills,
            # modify_order receives this total so the SDK subtracts its own
            # already-filled amount and replaces only the exact remainder.
            if close_total_size is None:
                close_total_size = current_size
            last_close_price = await asyncio.to_thread(
                self._taker_price_raw, sym, close_is_long
            )
            await self._maintain_sequence_limit(
                sym=sym,
                market_id=spec.market_id,
                is_long=close_is_long,
                remaining_size=current_size,
                is_close=True,
            )
            await asyncio.sleep(self.cfg.close_retry_interval_sec)

        if last_close_price:
            await self.log_close(sym, is_long, last_close_price)

        # Aim for a 30-second pair slot; slow exchange fills can extend it.
        remaining_slot = self.cfg.cycle_interval_sec - (time.monotonic() - started)
        if remaining_slot > 0:
            await asyncio.sleep(remaining_slot)

    async def _recover_startup_state(self) -> int:
        """Close all pre-existing positions first, then reconcile orphan orders."""
        # Preserve the next symbol across worker restarts; recovered live state
        # below takes precedence and updates this cursor.
        resume_index = _load_cycle_index()
        recovered_positions = False
        recovered_orders: list[int] = []

        # Pass 1: scan and close every existing position before touching
        # standalone resting orders in any other market.
        for index, (sym, _) in enumerate(ORDER_SEQUENCE):
            if self._stop.is_set():
                break
            spec = await asyncio.to_thread(self._get_spec, sym)
            current_size, current_side, _ = await asyncio.to_thread(
                self._read_position_for_sequence, sym
            )
            if current_size <= 0 or current_side is None:
                continue

            recovered_positions = True
            close_side = not current_side
            await self._emit(
                f"{_now_str()} | Startup Recovery | {sym} | "
                f"Existing position={current_size} | "
                f"{'LONG' if current_side else 'SHORT'}"
            )
            active = await asyncio.to_thread(
                self.client.perp_market.user_active_orders,
                user=self.cfg.subaccount,
            )
            market_orders = [
                o for o in active
                if int(getattr(o, "market_id", -1)) == spec.market_id
            ]
            kept_close_order = False
            for order in market_orders:
                oid = int(getattr(order, "order_id"))
                detail = await asyncio.to_thread(self._order_info_safe, oid)
                if detail is None:
                    continue
                order_side = bool(getattr(detail, "is_long", False))
                is_reduce = bool(getattr(detail, "reduce_only", False))
                remain = int(getattr(detail, "size_remain", 0))
                filled = int(getattr(detail, "size_filled", 0))
                if order_side == close_side and is_reduce and remain > 0 and not kept_close_order:
                    # Amend the existing close order to the exact live position
                    # remainder (plus this order ID's fills, per SDK semantics).
                    price = await asyncio.to_thread(
                        self._taker_price_raw, sym, close_side
                    )
                    result = await self._modify_order_safe(
                        sym=sym, market_id=spec.market_id, order_id=oid,
                        is_long=close_side, price=int(price),
                        new_total_quantity=int(current_size + filled), reduce_only=True,
                    )
                    new_id = self._extract_order_id(result, fallback=oid)
                    await self._emit(
                        f"{_now_str()} | Startup Modify Close | {sym} | "
                        f"remaining={current_size}"
                        + (f" | OrderID={new_id}" if new_id is not None else "")
                    )
                    kept_close_order = True
                else:
                    await self._cancel_order_safe(spec.market_id, oid)

            last_price = 0
            while not self._stop.is_set():
                current_size, current_side, _ = await asyncio.to_thread(
                    self._read_position_for_sequence, sym
                )
                if current_size <= 0:
                    break
                if current_side != bool(not close_side):
                    raise RuntimeError(f"{sym}: side changed during startup recovery")
                last_price = await asyncio.to_thread(
                    self._taker_price_raw, sym, close_side
                )
                await self._maintain_sequence_limit(
                    sym=sym,
                    market_id=spec.market_id,
                    is_long=close_side,
                    remaining_size=current_size,
                    is_close=True,
                )
                await asyncio.sleep(self.cfg.close_retry_interval_sec)
            if last_price:
                await self.log_close(sym, bool(not close_side), last_price)

            # Remove any stale residual reduce-only order after flat confirmation.
            active = await asyncio.to_thread(
                self.client.perp_market.user_active_orders,
                user=self.cfg.subaccount,
            )
            for order in active:
                if int(getattr(order, "market_id", -1)) == spec.market_id:
                    await self._cancel_order_safe(spec.market_id, int(getattr(order, "order_id")))
            resume_index = (index + 1) % len(ORDER_SEQUENCE)

        # Pass 2: no pre-existing positions remain. Amend each orphan entry
        # order once at the live marketable price, then cancel only its remainder.
        for index, (sym, _) in enumerate(ORDER_SEQUENCE):
            if self._stop.is_set():
                break
            spec = await asyncio.to_thread(self._get_spec, sym)
            current_size, current_side, _ = await asyncio.to_thread(
                self._read_position_for_sequence, sym
            )
            if current_size > 0:
                # A fill may have arrived during the first pass; leave it for
                # the same exact-quantity recovery close path below.
                close_side = not bool(current_side)
                while not self._stop.is_set():
                    current_size, current_side, _ = await asyncio.to_thread(
                        self._read_position_for_sequence, sym
                    )
                    if current_size <= 0:
                        break
                    await self._maintain_sequence_limit(
                        sym=sym,
                        market_id=spec.market_id,
                        is_long=close_side,
                        remaining_size=current_size,
                        is_close=True,
                    )
                    await asyncio.sleep(self.cfg.close_retry_interval_sec)
                resume_index = (index + 1) % len(ORDER_SEQUENCE)
                continue

            active = await asyncio.to_thread(
                self.client.perp_market.user_active_orders,
                user=self.cfg.subaccount,
            )
            market_orders = [
                o for o in active
                if int(getattr(o, "market_id", -1)) == spec.market_id
            ]
            if not market_orders:
                continue

            amended_any = False
            for order in market_orders:
                oid = int(getattr(order, "order_id"))
                detail = await asyncio.to_thread(self._order_info_safe, oid)
                if detail is None:
                    continue
                remain = int(getattr(detail, "size_remain", 0))
                filled = int(getattr(detail, "size_filled", 0))
                order_side = bool(getattr(detail, "is_long", False))
                is_reduce = bool(getattr(detail, "reduce_only", False))
                if remain <= 0:
                    continue
                if is_reduce:
                    await asyncio.to_thread(
                        self.client.perp_market.cancel_order,
                        market_id=spec.market_id,
                        order_id=oid,
                    )
                    continue
                price = await asyncio.to_thread(
                    self._taker_price_raw, sym, order_side
                )
                result = await self._modify_order_safe(
                    sym=sym, market_id=spec.market_id, order_id=oid,
                    is_long=order_side, price=int(price),
                    new_total_quantity=int(remain + filled), reduce_only=False,
                )
                if result is None:
                    continue
                new_id = self._extract_order_id(result, fallback=oid)
                amended_any = True
                await self._emit(
                    f"{_now_str()} | Startup Modify | {sym} | "
                    f"{'LONG' if order_side else 'SHORT'} | {price}"
                    + (f" | OrderID={new_id}" if new_id is not None else "")
                )

            if amended_any:
                recovered_orders.append(index)
                await asyncio.sleep(self.cfg.poll_interval_sec)
                now_size, now_side, _ = await asyncio.to_thread(
                    self._read_position_for_sequence, sym
                )
                if now_size > 0 and now_side is not None:
                    # The startup order partially/fully filled. Cancel only
                    # remaining entry orders, then close exactly the live position.
                    active = await asyncio.to_thread(
                        self.client.perp_market.user_active_orders,
                        user=self.cfg.subaccount,
                    )
                    for pending in active:
                        if int(getattr(pending, "market_id", -1)) == spec.market_id:
                            await self._cancel_order_safe(spec.market_id, int(getattr(pending, "order_id")))
                    close_side = not now_side
                    last_price = 0
                    while not self._stop.is_set():
                        now_size, now_side, _ = await asyncio.to_thread(
                            self._read_position_for_sequence, sym
                        )
                        if now_size <= 0:
                            break
                        last_price = await asyncio.to_thread(
                            self._taker_price_raw, sym, close_side
                        )
                        await self._maintain_sequence_limit(
                            sym=sym,
                            market_id=spec.market_id,
                            is_long=close_side,
                            remaining_size=now_size,
                            is_close=True,
                        )
                        await asyncio.sleep(self.cfg.close_retry_interval_sec)
                    if last_price:
                        await self.log_close(sym, bool(not close_side), last_price)
                    resume_index = (index + 1) % len(ORDER_SEQUENCE)
                else:
                    # No fill: the required one-time amendment is complete;
                    # cancel all remaining quantities and retry this same coin.
                    active = await asyncio.to_thread(
                        self.client.perp_market.user_active_orders,
                        user=self.cfg.subaccount,
                    )
                    for pending in active:
                        if int(getattr(pending, "market_id", -1)) == spec.market_id:
                            await self._cancel_order_safe(spec.market_id, int(getattr(pending, "order_id")))
                    resume_index = index

        _save_cycle_index(resume_index)

        if recovered_positions or recovered_orders:
            await self._emit(
                f"{_now_str()} | Startup Recovery Complete | "
                f"Next={ORDER_SEQUENCE[resume_index][0]}"
            )
        else:
            await self._emit(
                f"{_now_str()} | Startup Scan | No positions or open orders"
            )
        return resume_index

    async def sequential_trading_loop(self, start_index: int = 0) -> None:
        # Resume after startup recovery; only advance after a pair is closed.
        index = start_index % len(ORDER_SEQUENCE)
        while not self._stop.is_set():
            sym, side = ORDER_SEQUENCE[index]
            if sym not in self._enabled:
                await asyncio.sleep(0.25)
                index = (index + 1) % len(ORDER_SEQUENCE)
                _save_cycle_index(index)
                continue
            try:
                await self._trade_sequence_pair(sym, side)
                index = (index + 1) % len(ORDER_SEQUENCE)
                _save_cycle_index(index)
                await self._emit(
                    f"{_now_str()} | Cycle Advance | {sym} complete | "
                    f"Next={ORDER_SEQUENCE[index][0]}"
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                await self.log_error(sym, exc)
                # Stay on this market. Never restart at BTC and never start a
                # second market while this market's sequence is unresolved.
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

            # Scan all eight markets before starting the normal cycle.
            # Existing exposure/orders are reconciled first; the returned
            # cursor determines which market runs next.
            start_index = await self._recover_startup_state()

            control_task = asyncio.create_task(
                self.web_control_loop(), name="web-pair-control"
            )
            trading_task = asyncio.create_task(
                self.sequential_trading_loop(start_index), name="sequential-trading"
            )
            try:
                await self.terminal_loop()
            finally:
                self._stop.set()
                for task in (control_task, trading_task):
                    task.cancel()
                for task in (control_task, trading_task):
                    try:
                        await task
                    except asyncio.CancelledError:
                        pass
        finally:
            self._stop.set()
            await self.set_symbols([])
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
