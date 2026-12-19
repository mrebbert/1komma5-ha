"""DataUpdateCoordinator for the 1KOMMA5° integration."""

from __future__ import annotations

import asyncio
import datetime
import logging
from dataclasses import dataclass, field
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from onekommafive.errors import ApiError
from onekommafive.ev_charger import EVCharger
from onekommafive.models import (
    ActiveChargingSession,
    Asset,
    ChargingMode,
    EmsSettings,
    EnergyData,
    EvChargingHistory,
    HeartbeatPrices,
    LiveOverview,
    MarketPrices,
    Notification,
    OptimizationEvent,
    SiteSystemInfo,
    Wallbox,
)
from onekommafive.models import WeatherData as SdkWeatherData
from onekommafive.system import System

from .const import (
    DOMAIN,
    ENERGY_UPDATE_INTERVAL_SECONDS,
    EVENT_NEGATIVE_PRICE_ENDED,
    EVENT_NEGATIVE_PRICE_STARTED,
    EVENT_NOTIFICATION,
    EVENT_OPTIMIZATION_DECISION,
    HEARTBEAT_PRICES_UPDATE_INTERVAL_SECONDS,
    LIVE_UPDATE_INTERVAL_SECONDS,
    NOTIFICATION_UPDATE_INTERVAL_SECONDS,
    OPTIMIZATION_UPDATE_INTERVAL_SECONDS,
    PRICE_UPDATE_INTERVAL_SECONDS,
    SYSTEM_STATUS_UPDATE_INTERVAL_SECONDS,
    WEATHER_UPDATE_INTERVAL_SECONDS,
)
from .helpers import (
    aggregate_optimization_events,
    build_forecast,
    compose_all_in_prices,
    get_current_price,
    split_prices_by_date,
    supports_charging_sessions,
)

_LOGGER = logging.getLogger(__name__)

# How long the per-vehicle monthly charging totals stay cached.
MONTHLY_SUMMARIES_REFRESH = datetime.timedelta(hours=1)
# How long the per-vehicle detail profiles (SoC, support flag) stay cached.
EV_DETAILS_REFRESH = datetime.timedelta(hours=1)


@dataclass
class LiveData:
    """Container for live data fetched from the API."""

    live_overview: LiveOverview
    ev_chargers: list[EVCharger]
    ems_settings: EmsSettings | None
    # Wallbox inventory with live ``assigned_ev_id`` — piggy-backs the 30-sec
    # live cadence so app-side assignment changes surface in HA within one
    # tick instead of waiting for the 5-min system-status coordinator.
    wallboxes: list[Wallbox]
    # Charging modes the vendor currently offers for this site (enabled ones
    # only). Empty until the first successful fetch; the select then falls
    # back to the default modes.
    charging_modes: list[ChargingMode] = field(default_factory=list)
    # Running charging sessions of the vehicles whose gateway records
    # sessions (SMARTCAR); empty when none charges or none is supported.
    active_sessions: list[ActiveChargingSession] = field(default_factory=list)
    # Per-month charging totals keyed by vehicle id, refreshed hourly.
    monthly_summaries: dict[str, EvChargingHistory] = field(default_factory=dict)
    # Single-vehicle profiles keyed by vehicle id. Only these carry the live
    # SoC and the authoritative session-support flag; the list does not.
    ev_details: dict[str, EVCharger] = field(default_factory=dict)

    def ev_detail(self, ev: EVCharger) -> EVCharger:
        """Return the detail profile of ``ev``, or ``ev`` itself without one."""
        return self.ev_details.get(ev.id(), ev)


@dataclass
class PriceData:
    """Container for market price data fetched from the API."""

    market_prices: MarketPrices
    current_price: float | None
    forecast: list[dict[str, Any]]  # sorted list of {start, end, price} dicts
    all_in_prices: dict[str, float] | None = None  # full price dict for dynamic lookups
    # §14a-Modul-3 per-slot grid fee, today + tomorrow merged. Empty dict on
    # Modul-1 sites — compose_all_in_prices then falls back on the SDK's
    # grid_cost_dynamic_markup scalar, which keeps those sites bit-identical.
    enwg14a_grid_fee: dict[str, float] = field(default_factory=dict)
    enwg14a_grid_fee_with_vat: dict[str, float] = field(default_factory=dict)
    negative_price_slots_today: int = 0
    negative_price_slots_tomorrow: int | None = None
    today_average_price: float | None = None
    today_lowest_price: float | None = None
    today_highest_price: float | None = None
    tomorrow_average_price: float | None = None
    tomorrow_lowest_price: float | None = None
    tomorrow_highest_price: float | None = None
    # Local date the ``market_prices`` day totals refer to; drives last_reset
    # of the vendor day-total sensors so a pre-midnight payload keeps
    # yesterday's cycle instead of opening today's with a stale value.
    day: datetime.date | None = None


@dataclass
class WeatherData:
    """Container for weather data fetched from the API."""

    weather: SdkWeatherData


@dataclass
class EnergyTodayData:
    """Container for today's aggregated energy data fetched from the API."""

    energy: EnergyData  # daily running totals, reset at midnight


@dataclass
class SystemStatusData:
    """Container for site status + asset inventory + active feature flags."""

    site_status: str | None  # "CONNECTED" / "DISCONNECTED" / None
    assets: list[Asset]
    active_features: list[str]  # [] when customer_id unknown or fetch failed
    # first-wins-per-type view; convenience for the common single-asset lookup
    assets_by_type: dict[str, Asset]
    # full list per asset type; needed wherever more than one asset of a type
    # may realistically appear (currently EV_CHARGER for multi-wallbox setups)
    assets_by_type_list: dict[str, list[Asset]]
    # Authoritative §14a-EnWG enrolment readout (SDK v1.1.8+); None when the
    # `/api/v1/sites/{id}/system-info` fetch fails. The nested `enwg14a_module`
    # is None for sites that are not enrolled.
    system_info: SiteSystemInfo | None = None


@dataclass
class NotificationsData:
    """Container for the latest batch of cloud notifications."""

    notifications: list[Notification]


@dataclass
class OptimizationData:
    """Container for optimization event data fetched from the API."""

    events: list[OptimizationEvent]
    event_count: int
    total_cost: float | None
    energy_bought: float | None
    energy_sold: float | None
    last_event: OptimizationEvent | None


# EPEX publishes day-ahead prices at 12:00 UTC. Until tomorrow's slots arrive,
# the price coordinator re-polls at this cadence instead of hourly.
_EPEX_PUBLICATION_HOUR_UTC = 12
_TOMORROW_RETRY_INTERVAL_SECONDS = 600


class OneKomma5BaseCoordinator[T](DataUpdateCoordinator[T]):
    """Base coordinator handling executor dispatch and error wrapping.

    Subclasses configure themselves declaratively via class vars:
    - ``_coordinator_name`` — DataUpdateCoordinator's ``name``
    - ``_interval_seconds`` — refresh interval in seconds
    - ``_data_label`` — used in UpdateFailed messages
    - ``_fetch()`` — sync fetch returning the typed data container
    """

    _data_label: str = "data"
    _coordinator_name: str = "1KOMMA5°"
    _interval_seconds: int = 60
    # Hard ceiling on a single fetch. ``asyncio.timeout`` cooperatively cancels
    # the coroutine when the SDK stalls; without it a hung request would keep
    # the coordinator stuck since DataUpdateCoordinator imposes no timeout.
    _fetch_timeout_seconds: float = 30.0
    # Retry cadence while no data has loaded yet. A transient upstream error on
    # the first fetch would otherwise leave an hourly coordinator's entities
    # unavailable until the next full interval.
    _retry_interval_seconds: int = 300

    def __init__(self, hass: HomeAssistant, system: System) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            name=self._coordinator_name,
            update_interval=datetime.timedelta(seconds=self._interval_seconds),
        )
        self._system = system

    async def _async_update_data(self) -> T:
        """Fetch data; retry sooner than the regular interval until data exists."""
        regular = datetime.timedelta(seconds=self._interval_seconds)
        try:
            data = await self._fetch_wrapped()
        except UpdateFailed:
            if self.data is None:
                retry = datetime.timedelta(seconds=self._retry_interval_seconds)
                self.update_interval = min(regular, retry)
            raise
        self.update_interval = regular
        await self._on_data(data)
        return data

    async def _fetch_wrapped(self) -> T:
        """Await the async SDK fetch, wrapping errors and timeouts as UpdateFailed."""
        try:
            async with asyncio.timeout(self._fetch_timeout_seconds):
                data = await self._fetch()
        except TimeoutError as err:
            secs = self._fetch_timeout_seconds
            raise UpdateFailed(
                f"Timeout after {secs:g}s fetching {self._data_label}"
            ) from err
        except ApiError as err:
            raise UpdateFailed(f"API error fetching {self._data_label}: {err}") from err
        except Exception as err:
            raise UpdateFailed(f"Error fetching {self._data_label}: {err}") from err
        return data

    async def _fetch(self) -> T:
        """Async fetch implementation. Override in subclasses."""
        raise NotImplementedError

    async def _on_data(self, data: T) -> None:
        """Post-fetch hook for side effects (repair issues, bus events, persistence)."""


class OneKomma5LiveCoordinator(OneKomma5BaseCoordinator[LiveData]):
    """Coordinator for live energy data, EV charger state, and EMS settings."""

    _data_label = "live data"
    _coordinator_name = "1KOMMA5° Live"
    _interval_seconds = LIVE_UPDATE_INTERVAL_SECONDS

    # Threshold picked to ride out a couple of transient API blips before
    # bothering the user with a Repair Issue.
    _EMS_FAILURE_THRESHOLD = 5
    _EMS_ISSUE_ID = "ems_settings_unavailable"

    def __init__(
        self,
        hass: HomeAssistant,
        system: System,
        is_1k5: bool = False,
        entry_id: str | None = None,
    ) -> None:
        super().__init__(hass, system)
        self._ems_failure_count = 0
        self._ems_issue_active = False
        # 1K5-backend installs have no GridX EMS endpoint (permanent 30401),
        # so the fetch and the repair-issue path both skip on 1K5.
        self._ems_repair_disabled = is_1k5
        # One-shot flag so we clear a stale Repair from a previous GRIDX
        # run exactly once when a 1K5 install first reloads.
        self._ems_stale_cleanup_done = False
        # Config entry id, needed for the dynamic-devices reload when the
        # wallbox inventory changes between refreshes.
        self._entry_id = entry_id
        # Baseline captured after the first successful fetch; a later mismatch
        # triggers exactly one reload. Reload rebuilds the coordinator, so the
        # baseline resets naturally.
        self._known_wallbox_ids: frozenset[str] | None = None
        # The offered modes change rarely, so one successful fetch suffices.
        self._charging_modes: list[ChargingMode] = []
        # Monthly summaries change slowly: refetch at most once per hour and
        # keep the last result when a refresh fails.
        self._monthly_summaries: dict[str, EvChargingHistory] = {}
        self._monthly_summaries_at: datetime.datetime | None = None
        # Detail profiles: fetched when a vehicle first shows up, then hourly.
        self._ev_details: dict[str, EVCharger] = {}
        self._ev_details_at: datetime.datetime | None = None
        self._ev_details_tried: set[str] = set()

    async def _fetch_ev_details(
        self, ev_chargers: list[EVCharger]
    ) -> dict[str, EVCharger]:
        """Return the single-vehicle profiles, refreshed at most hourly.

        A vehicle seen for the first time is fetched at once. A failed fetch
        keeps the previous profile; without one the list entry stands in.
        """
        now = datetime.datetime.now(datetime.UTC)
        new_ids = {ev.id() for ev in ev_chargers} - self._ev_details_tried
        stale = (
            self._ev_details_at is None
            or now - self._ev_details_at >= EV_DETAILS_REFRESH
        )
        if not (stale or new_ids):
            return self._ev_details
        details: dict[str, EVCharger] = {}
        for ev in ev_chargers:
            try:
                details[ev.id()] = await self._system.get_ev_charger_by_id(ev.id())
            except Exception as err:
                _LOGGER.debug("EV detail fetch failed: %s", err)
                if ev.id() in self._ev_details:
                    details[ev.id()] = self._ev_details[ev.id()]
            self._ev_details_tried.add(ev.id())
        self._ev_details = details
        self._ev_details_at = now
        return details

    @staticmethod
    def _session_evs(
        ev_chargers: list[EVCharger], details: dict[str, EVCharger]
    ) -> list[EVCharger]:
        """Return the vehicles whose gateway records charging sessions.

        The detail profile decides when there is one; the list entry has no
        authoritative flag.
        """
        return [
            ev
            for ev in ev_chargers
            if supports_charging_sessions(details.get(ev.id(), ev))
        ]

    async def _fetch_active_sessions(
        self, ev_chargers: list[EVCharger], details: dict[str, EVCharger]
    ) -> list[ActiveChargingSession]:
        """Return the running sessions, or an empty list on any failure."""
        if not self._session_evs(ev_chargers, details):
            return []
        try:
            return list(await self._system.get_active_ev_charging_sessions() or [])
        except Exception as err:
            _LOGGER.debug("Active EV charging sessions fetch failed: %s", err)
            return []

    async def _fetch_monthly_summaries(
        self, ev_chargers: list[EVCharger], details: dict[str, EVCharger]
    ) -> dict[str, EvChargingHistory]:
        """Return the per-vehicle monthly totals, refreshed at most hourly."""
        evs = self._session_evs(ev_chargers, details)
        if not evs:
            return {}
        now = datetime.datetime.now(datetime.UTC)
        stale = (
            self._monthly_summaries_at is None
            or now - self._monthly_summaries_at >= MONTHLY_SUMMARIES_REFRESH
        )
        if not stale:
            return self._monthly_summaries
        summaries: dict[str, EvChargingHistory] = {}
        for ev in evs:
            try:
                summaries[ev.id()] = await ev.get_monthly_summaries()
            except Exception as err:
                _LOGGER.debug("EV monthly summaries fetch failed: %s", err)
                if ev.id() in self._monthly_summaries:
                    summaries[ev.id()] = self._monthly_summaries[ev.id()]
        self._monthly_summaries = summaries
        self._monthly_summaries_at = now
        return summaries

    async def _fetch_charging_modes(self) -> list[ChargingMode]:
        """Return the modes the site offers, retrying on later ticks if empty."""
        if not self._charging_modes:
            try:
                self._charging_modes = list(
                    await self._system.get_displayed_ev_charging_modes() or []
                )
            except Exception as err:
                _LOGGER.debug("Displayed EV charging modes fetch failed: %s", err)
        return self._charging_modes

    async def _fetch(self) -> LiveData:
        """Fetch all live data via the async SDK."""
        live_overview = await self._system.get_live_overview()
        ev_chargers = await self._system.get_ev_chargers()
        if self._ems_repair_disabled:
            # Known to fail on 1K5; skip the round-trip.
            ems_settings = None
        else:
            try:
                ems_settings = await self._system.get_ems_settings()
            except Exception:
                _LOGGER.debug(
                    "EMS settings not available (no DeviceGateway?), skipping"
                )
                ems_settings = None
        # A wallbox-endpoint blip must not kill the live loop — degrade to an
        # empty list so the assignment select renders `unknown` instead of the
        # entity dropping to `unavailable`.
        try:
            wallboxes = list(await self._system.get_wallboxes() or [])
        except Exception as err:
            _LOGGER.debug("Wallbox inventory fetch failed: %s", err)
            wallboxes = []
        ev_details = await self._fetch_ev_details(ev_chargers)
        return LiveData(
            live_overview=live_overview,
            ev_chargers=ev_chargers,
            ems_settings=ems_settings,
            wallboxes=wallboxes,
            charging_modes=await self._fetch_charging_modes(),
            active_sessions=await self._fetch_active_sessions(ev_chargers, ev_details),
            monthly_summaries=await self._fetch_monthly_summaries(
                ev_chargers, ev_details
            ),
            ev_details=ev_details,
        )

    async def _on_data(self, data: LiveData) -> None:
        """Post-fetch hook: EMS repair-issue tracking + wallbox-inventory reload."""
        self._update_ems_repair_issue(data.ems_settings is not None)
        self._maybe_reload_on_wallbox_change(data)

    def _maybe_reload_on_wallbox_change(self, data: LiveData) -> None:
        """Reload the config entry when the wallbox inventory drifts.

        HA does not surface new hardware without reloading the config entry:
        sub-devices are pre-registered in ``async_setup_entry`` and platform
        entities enumerate the wallbox list once at setup. Comparing the
        current id-set against the last observed one keeps that inexpensive
        for the steady state, and issues one reload when a physical wallbox
        appears or disappears.
        """
        if self._entry_id is None:
            return
        current: frozenset[str] = frozenset(
            wb.id for wb in data.wallboxes if wb.id is not None
        )
        if self._known_wallbox_ids is None:
            self._known_wallbox_ids = current
            return
        if current == self._known_wallbox_ids:
            return
        _LOGGER.info(
            "Wallbox inventory changed (%s → %s), reloading entry",
            sorted(self._known_wallbox_ids),
            sorted(current),
        )
        self._known_wallbox_ids = current
        self.hass.async_create_task(
            self.hass.config_entries.async_reload(self._entry_id),
            name="onekommafive_reload_on_wallbox_change",
        )

    def _update_ems_repair_issue(self, ems_available: bool) -> None:
        """Track consecutive EMS failures and create / delete the repair issue."""
        if self._ems_repair_disabled:
            # Clear any stale Repair from a previous GRIDX run exactly once,
            # then stay dormant. async_delete_issue is idempotent when the
            # issue no longer exists.
            if not self._ems_stale_cleanup_done:
                ir.async_delete_issue(self.hass, DOMAIN, self._EMS_ISSUE_ID)
                self._ems_stale_cleanup_done = True
            return
        if ems_available:
            self._ems_failure_count = 0
            if self._ems_issue_active:
                ir.async_delete_issue(self.hass, DOMAIN, self._EMS_ISSUE_ID)
                self._ems_issue_active = False
            return
        self._ems_failure_count += 1
        if (
            self._ems_failure_count >= self._EMS_FAILURE_THRESHOLD
            and not self._ems_issue_active
        ):
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                self._EMS_ISSUE_ID,
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key=self._EMS_ISSUE_ID,
            )
            self._ems_issue_active = True


def _price_statistics(
    all_in_prices: dict[str, float], today: datetime.date
) -> dict[str, Any]:
    """Compute today + tomorrow price summaries from the composed all-in dict.

    Both days feed from the same per-slot source so Modul-3-variable prices
    and Modul-1 static ones share one aggregation path. Modul-1 sites get
    bit-identical averages to the SDK scalars because the composed dict is
    the SDK dict (±float jitter).
    """
    today_prices, tomorrow_prices = split_prices_by_date(
        all_in_prices, today, today + datetime.timedelta(days=1)
    )
    stats: dict[str, Any] = {
        "negative_price_slots_today": sum(1 for p in today_prices if p < 0),
        "negative_price_slots_tomorrow": None,
        "today_average": None,
        "today_lowest": None,
        "today_highest": None,
        "tomorrow_average": None,
        "tomorrow_lowest": None,
        "tomorrow_highest": None,
    }
    if today_prices:
        stats["today_average"] = sum(today_prices) / len(today_prices)
        stats["today_lowest"] = min(today_prices)
        stats["today_highest"] = max(today_prices)
    if tomorrow_prices:
        stats["negative_price_slots_tomorrow"] = sum(
            1 for p in tomorrow_prices if p < 0
        )
        stats["tomorrow_average"] = sum(tomorrow_prices) / len(tomorrow_prices)
        stats["tomorrow_lowest"] = min(tomorrow_prices)
        stats["tomorrow_highest"] = max(tomorrow_prices)
    return stats


def _fixed_grid_components_with_vat(market_prices: MarketPrices) -> float:
    """Sum the four static grid-cost components (VAT-inclusive, EUR/kWh).

    Excludes the dynamic markup — that one is swapped slot-by-slot in
    :func:`compose_all_in_prices`. ``None`` components (older API payloads)
    contribute 0.0.
    """
    vat_mult = 1.0 + float(market_prices.vat)
    net = sum(
        v or 0.0
        for v in (
            market_prices.grid_cost_energy_tax,
            market_prices.grid_cost_purchasing,
            market_prices.grid_cost_fixed_tariff,
            market_prices.grid_cost_feed_in_remuneration_adj,
        )
    )
    return net * vat_mult


def _dynamic_markup_with_vat(market_prices: MarketPrices) -> float | None:
    """VAT-inclusive scalar dynamic markup — Modul-1 fallback value."""
    if market_prices.grid_cost_dynamic_markup is None:
        return None
    return market_prices.grid_cost_dynamic_markup * (1.0 + float(market_prices.vat))


class OneKomma5PriceCoordinator(OneKomma5BaseCoordinator[PriceData]):
    """Coordinator for electricity market price data."""

    _data_label = "price data"
    _coordinator_name = "1KOMMA5° Prices"
    _interval_seconds = PRICE_UPDATE_INTERVAL_SECONDS

    # None on the first refresh primes the tracker without firing an event.
    _last_active_was_negative: bool | None = None

    async def _fetch(self) -> PriceData:
        """Fetch price data via the async SDK.

        Always fetches today and tomorrow so the forecast covers up to 30 hours
        (e.g. 16:00 today → 23:59 tomorrow).  Tomorrow's prices may not yet be
        available early in the day — the second API call is silently skipped in
        that case.
        """
        now = datetime.datetime.now()
        (
            market_prices,
            prices_with_vat,
            prices_with_grid_costs_and_vat,
            enwg14a_grid_fee,
            enwg14a_grid_fee_with_vat,
        ) = await self._fetch_today_and_tomorrow(now)
        # The SDK's own ``prices_with_grid_costs_and_vat`` is the backend-
        # authoritative abzurechnende Zahl: it includes every component the
        # vendor actually bills. ``enwg14a_grid_fee`` is a Modul-3 forecast
        # that the backend reports but does not yet bill — so we expose it
        # on its own sensor and never add it on top of the SDK's all-in.
        all_in_prices = (
            prices_with_grid_costs_and_vat
            if prices_with_grid_costs_and_vat
            else compose_all_in_prices(
                prices_with_vat,
                enwg14a_grid_fee_with_vat=enwg14a_grid_fee_with_vat,
                grid_cost_fixed_components_with_vat=_fixed_grid_components_with_vat(
                    market_prices
                ),
                grid_cost_dynamic_markup_with_vat=_dynamic_markup_with_vat(
                    market_prices
                ),
            )
        )
        current_price = get_current_price(all_in_prices)
        forecast = build_forecast(all_in_prices, horizon_hours=30)
        stats = _price_statistics(all_in_prices, now.date())

        return PriceData(
            market_prices=market_prices,
            current_price=current_price,
            forecast=forecast,
            all_in_prices=all_in_prices,
            enwg14a_grid_fee=enwg14a_grid_fee,
            enwg14a_grid_fee_with_vat=enwg14a_grid_fee_with_vat,
            negative_price_slots_today=stats["negative_price_slots_today"],
            negative_price_slots_tomorrow=stats["negative_price_slots_tomorrow"],
            today_average_price=stats["today_average"],
            today_lowest_price=stats["today_lowest"],
            today_highest_price=stats["today_highest"],
            tomorrow_average_price=stats["tomorrow_average"],
            tomorrow_lowest_price=stats["tomorrow_lowest"],
            tomorrow_highest_price=stats["tomorrow_highest"],
            day=now.date(),
        )

    async def _fetch_today_and_tomorrow(
        self, now: datetime.datetime
    ) -> tuple[
        MarketPrices,
        dict[str, float],
        dict[str, float],
        dict[str, float],
        dict[str, float],
    ]:
        """Fetch today's price slots plus tomorrow's (gated on EPEX publication).

        EPEX publishes day-ahead prices at 12:00 UTC (13:00 CET winter / 14:00
        CEST summer). The 1KOMMA5° ``/charts/market-prices`` endpoint is BigQuery-
        backed with a 100-second rolling JobService.query quota shared across
        all clients of the same account, so firing a guaranteed-empty tomorrow
        request before noon UTC just chips at the quota and raises the chance
        of 403 "Exceeded rate limits" bursts when the hourly refresh lines up
        with user activity. Skip it until EPEX has published.

        Returns the today :class:`MarketPrices` plus four merged today+tomorrow
        dicts: VAT-inclusive spot prices, the SDK's own all-in dict (what
        1KOMMA5° actually bills), and the two §14a grid-fee preview series
        (net + VAT-inclusive). The caller prefers the SDK dict as the billed
        number and keeps the composition on hand only as a fallback.
        """
        today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        today_end = now.replace(hour=23, minute=59, second=59, microsecond=0)
        market_prices = await self._system.get_prices(
            today_start, today_end, resolution="15m"
        )
        prices_with_vat: dict[str, float] = dict(market_prices.prices_with_vat)
        prices_with_grid_costs_and_vat: dict[str, float] = dict(
            market_prices.prices_with_grid_costs_and_vat
        )
        enwg14a_grid_fee: dict[str, float] = dict(market_prices.enwg14a_grid_fee)
        enwg14a_grid_fee_with_vat: dict[str, float] = dict(
            market_prices.enwg14a_grid_fee_with_vat
        )

        utc_now = datetime.datetime.now(datetime.UTC)
        if utc_now.hour < _EPEX_PUBLICATION_HOUR_UTC:
            # EPEX day-ahead publication is 12:00 UTC; skip the empty call.
            return (
                market_prices,
                prices_with_vat,
                prices_with_grid_costs_and_vat,
                enwg14a_grid_fee,
                enwg14a_grid_fee_with_vat,
            )

        tomorrow_start = (now + datetime.timedelta(days=1)).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        tomorrow_end = tomorrow_start.replace(hour=23, minute=59, second=59)
        try:
            tomorrow_prices = await self._system.get_prices(
                tomorrow_start, tomorrow_end, resolution="15m"
            )
            prices_with_vat.update(tomorrow_prices.prices_with_vat)
            prices_with_grid_costs_and_vat.update(
                tomorrow_prices.prices_with_grid_costs_and_vat
            )
            enwg14a_grid_fee.update(tomorrow_prices.enwg14a_grid_fee)
            enwg14a_grid_fee_with_vat.update(tomorrow_prices.enwg14a_grid_fee_with_vat)
        except Exception as err:
            _LOGGER.debug("Tomorrow's prices not yet available: %s", err)
        return (
            market_prices,
            prices_with_vat,
            prices_with_grid_costs_and_vat,
            enwg14a_grid_fee,
            enwg14a_grid_fee_with_vat,
        )

    async def _on_data(self, data: PriceData) -> None:
        """Fire negative-price events; poll sooner while tomorrow's prices are due."""
        self._fire_negative_price_edge_events(data)
        # EPEX has published from 12:00 UTC on. A tomorrow fetch that failed or
        # came back empty would otherwise wait for the next hourly refresh.
        if (
            data.tomorrow_average_price is None
            and datetime.datetime.now(datetime.UTC).hour >= _EPEX_PUBLICATION_HOUR_UTC
        ):
            self.update_interval = datetime.timedelta(
                seconds=_TOMORROW_RETRY_INTERVAL_SECONDS
            )

    def _fire_negative_price_edge_events(self, data: PriceData) -> None:
        """Fire negative-price edge events (granularity = refresh interval)."""
        if data.current_price is None:
            return
        is_negative_now = data.current_price <= 0
        previous = self._last_active_was_negative
        self._last_active_was_negative = is_negative_now

        if previous is None or previous == is_negative_now:
            return

        payload = {
            "system_id": self._system.id(),
            "price": data.current_price,
            "negative_price_slots_remaining": data.negative_price_slots_today,
        }
        event_type = (
            EVENT_NEGATIVE_PRICE_STARTED
            if is_negative_now
            else EVENT_NEGATIVE_PRICE_ENDED
        )
        _LOGGER.debug("Firing %s: %s", event_type, payload)
        self.hass.bus.async_fire(event_type, payload)


class OneKomma5OptimizationCoordinator(OneKomma5BaseCoordinator[OptimizationData]):
    """Coordinator for AI optimization event data."""

    _data_label = "optimization data"
    _coordinator_name = "1KOMMA5° Optimizations"
    _interval_seconds = OPTIMIZATION_UPDATE_INTERVAL_SECONDS

    # None on the first refresh primes without firing (no N-event replay at startup).
    _last_fired_from_time: str | None = None

    async def _fetch(self) -> OptimizationData:
        """Fetch today's optimization events via the async SDK."""
        now = datetime.datetime.now()
        today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        today_end = now.replace(hour=23, minute=59, second=59, microsecond=0)

        result = await self._system.get_optimizations(today_start, today_end)
        agg = aggregate_optimization_events(result.events)
        return OptimizationData(events=result.events, **agg)

    async def _on_data(self, data: OptimizationData) -> None:
        """Fire HA bus events for newly observed decisions."""
        self._fire_new_decision_events(data.events)

    def _fire_new_decision_events(self, events: list[OptimizationEvent]) -> None:
        """Fire onekommafive_optimization_decision for each event newer than last seen.

        On the very first refresh after Home Assistant starts, only the most
        recent decision is fired (so the user gets immediate confirmation the
        wiring works without replaying every event from earlier in the day).
        Subsequent refreshes fire one event per new decision.
        """
        if not events:
            _LOGGER.debug("No optimization events from API; nothing to fire")
            return

        sorted_events = sorted(events, key=lambda e: e.from_time or e.timestamp)
        latest_from_time = sorted_events[-1].from_time or sorted_events[-1].timestamp

        if self._last_fired_from_time is None:
            events_to_fire = [sorted_events[-1]]
            _LOGGER.debug(
                "First refresh: one event for latest decision (from_time=%s)",
                latest_from_time,
            )
        else:
            events_to_fire = [
                e
                for e in sorted_events
                if (e.from_time or e.timestamp) > self._last_fired_from_time
            ]
            _LOGGER.debug(
                "Refresh — %d/%d events newer than last_fired_from_time=%s will fire",
                len(events_to_fire),
                len(sorted_events),
                self._last_fired_from_time,
            )

        for event in events_to_fire:
            payload = {
                "system_id": self._system.id(),
                "asset": event.asset,
                "decision": event.decision,
                "from": event.from_time,
                "to": event.to_time,
                "end": getattr(event, "end_time", None) or event.to_time,
                "slot_count": getattr(event, "slot_count", 1),
                "market_price": event.market_price,
                "market_price_currency": event.market_price_currency,
                "state_of_charge": event.state_of_charge,
            }
            _LOGGER.debug("Firing %s: %s", EVENT_OPTIMIZATION_DECISION, payload)
            self.hass.bus.async_fire(EVENT_OPTIMIZATION_DECISION, payload)

        self._last_fired_from_time = latest_from_time


class OneKomma5WeatherCoordinator(OneKomma5BaseCoordinator[WeatherData]):
    """Coordinator for weather forecast data."""

    _data_label = "weather data"
    _coordinator_name = "1KOMMA5° Weather"
    _interval_seconds = WEATHER_UPDATE_INTERVAL_SECONDS

    async def _fetch(self) -> WeatherData:
        """Fetch weather data via the async SDK."""
        return WeatherData(weather=await self._system.get_weather())


class OneKomma5EnergyCoordinator(OneKomma5BaseCoordinator[EnergyTodayData]):
    """Coordinator for today's aggregated energy data (incl. cloud savings)."""

    _data_label = "energy data"
    _coordinator_name = "1KOMMA5° Energy"
    _interval_seconds = ENERGY_UPDATE_INTERVAL_SECONDS

    async def _fetch(self) -> EnergyTodayData:
        """Fetch today's energy aggregation via the async SDK."""
        return EnergyTodayData(energy=await self._system.get_energy_today())


class OneKomma5HeartbeatPricesCoordinator(OneKomma5BaseCoordinator[HeartbeatPrices]):
    """Coordinator for the Heartbeat prices endpoint (§14a Modul 1 carrier)."""

    _data_label = "heartbeat prices"
    _coordinator_name = "1KOMMA5° Heartbeat Prices"
    _interval_seconds = HEARTBEAT_PRICES_UPDATE_INTERVAL_SECONDS

    async def _fetch(self) -> HeartbeatPrices:
        """Fetch the five aggregation windows via the async SDK."""
        return await self._system.get_heartbeat_prices()


class OneKomma5SystemStatusCoordinator(OneKomma5BaseCoordinator[SystemStatusData]):
    """Coordinator for site connectivity, asset inventory and active features.

    Combines two endpoints in one refresh:

    - ``get_status_and_assets()`` provides the site connectivity state and the
      list of devices known to the 1KOMMA5° cloud, each with their own
      ``connection_status``.
    - ``get_active_features(customer_id)`` returns the customer's enabled
      feature flags (``DYNAMIC_TARIFF``, ``SMART_CHARGING``, ...). The
      customer_id is captured once at setup from ``get_details()`` — if that
      failed (None passed in) we skip the features call and return an empty
      list rather than failing the whole refresh.
    """

    _data_label = "system status data"
    _coordinator_name = "1KOMMA5° System Status"
    _interval_seconds = SYSTEM_STATUS_UPDATE_INTERVAL_SECONDS

    def __init__(
        self, hass: HomeAssistant, system: System, customer_id: str | None
    ) -> None:
        super().__init__(hass, system)
        self._customer_id = customer_id

    async def _fetch(self) -> SystemStatusData:
        site = await self._system.get_status_and_assets()
        features: list[str] = []
        if self._customer_id:
            try:
                features = list(
                    await self._system.get_active_features(self._customer_id)
                )
            except Exception as err:
                _LOGGER.debug("Active features fetch failed: %s", err)
        system_info: SiteSystemInfo | None = None
        try:
            system_info = await self._system.get_system_info()
        except Exception as err:
            _LOGGER.debug("Site system-info fetch failed: %s", err)
        assets: list[Asset] = list(site.assets or [])
        assets_by_type_list: dict[str, list[Asset]] = {}
        for asset in assets:
            asset_type = getattr(asset, "type", None)
            if not asset_type:
                continue
            assets_by_type_list.setdefault(asset_type, []).append(asset)
        # First-wins view keeps existing callers (device-info anchoring, single-
        # asset lookups) working; multi-asset callers reach for the *_list map.
        assets_by_type = {t: bucket[0] for t, bucket in assets_by_type_list.items()}
        return SystemStatusData(
            site_status=site.status,
            assets=assets,
            active_features=features,
            assets_by_type=assets_by_type,
            assets_by_type_list=assets_by_type_list,
            system_info=system_info,
        )


class OneKomma5NotificationsCoordinator(OneKomma5BaseCoordinator[NotificationsData]):
    """Coordinator for 1KOMMA5° cloud notifications.

    Polls ``system.get_notifications()`` every 5 minutes. For each notification
    with ``created_at`` strictly greater than the last-persisted timestamp,
    fires an ``EVENT_NOTIFICATION`` bus event and updates the sentinel.

    First refresh after a fresh install primes silently (no replay of history)
    — same rationale as ``EVENT_NEGATIVE_PRICE_*``. Sentinel persists across
    HA restarts via ``homeassistant.helpers.storage.Store`` under
    ``.storage/onekommafive.notifications.<entry_id>``.
    """

    _data_label = "notifications data"
    _coordinator_name = "1KOMMA5° Notifications"
    _interval_seconds = NOTIFICATION_UPDATE_INTERVAL_SECONDS

    _STORAGE_VERSION = 1
    _STORAGE_KEY_FIELD = "last_seen_created_at"

    def __init__(self, hass: HomeAssistant, system: System, entry_id: str) -> None:
        super().__init__(hass, system)
        self._store: Store[dict[str, Any]] = Store(
            hass, self._STORAGE_VERSION, f"{DOMAIN}.notifications.{entry_id}"
        )
        self._last_seen_created_at: str | None = None
        self._hydrated = False

    async def _fetch(self) -> NotificationsData:
        """Fetch the latest notifications batch via the async SDK."""
        result = await self._system.get_notifications()
        return NotificationsData(notifications=list(result.notifications or []))

    async def _on_data(self, data: NotificationsData) -> None:
        """Hydrate the Store on first call, then fire events + persist state."""
        await self._fire_and_persist(data.notifications)

    async def _fire_and_persist(self, notifications: list[Notification]) -> None:
        """Fire one bus event per newly-observed notification, then persist state.

        First-ever run (Store empty): compute max(created_at) over the current
        batch, save it, fire nothing. Prevents a "welcome to HA" flood.
        """
        if not self._hydrated:
            stored = await self._store.async_load() or {}
            self._last_seen_created_at = stored.get(self._STORAGE_KEY_FIELD)
            self._hydrated = True

        valid: list[tuple[Notification, str]] = [
            (n, n.created_at) for n in notifications if n.created_at is not None
        ]
        if not valid:
            return

        max_seen = max(created_at for _, created_at in valid)

        if self._last_seen_created_at is None:
            # Prime silently on first run — save the horizon, emit nothing.
            self._last_seen_created_at = max_seen
            await self._store.async_save({self._STORAGE_KEY_FIELD: max_seen})
            _LOGGER.debug(
                "Notifications coordinator primed at %s (no events fired)", max_seen
            )
            return

        cutoff = self._last_seen_created_at
        new_items = [(n, ts) for n, ts in valid if ts > cutoff]
        if not new_items:
            return

        # Fire oldest-first so listeners see notifications in temporal order.
        for n, _ in sorted(new_items, key=lambda pair: pair[1]):
            payload = {
                "system_id": self._system.id(),
                "notification_id": n.id,
                "type": n.type,
                "title": n.title,
                "body": n.body,
                "locale": n.locale,
                "created_at": n.created_at,
                "meta": n.meta,
            }
            _LOGGER.debug("Firing %s: %s", EVENT_NOTIFICATION, payload)
            self.hass.bus.async_fire(EVENT_NOTIFICATION, payload)

        self._last_seen_created_at = max_seen
        await self._store.async_save({self._STORAGE_KEY_FIELD: max_seen})
