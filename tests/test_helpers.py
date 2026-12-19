"""Tests for the pure helper functions."""

from __future__ import annotations

import datetime
from dataclasses import dataclass
from unittest.mock import patch

import pytest
from helpers import (  # type: ignore[import-not-found]
    active_optimization_event,
    aggregate_optimization_events,
    build_forecast,
    build_grid_fee_forecast,
    compose_all_in_prices,
    find_cheapest_window,
    find_most_expensive_window,
    get_current_price,
    resolve_currency,
    split_prices_by_date,
    supports_charging_sessions,
    trapezoidal_delta_kwh,
    weather_symbol_to_ha_condition,
)

UTC = datetime.UTC


def _at(
    year: int, month: int, day: int, hour: int = 0, minute: int = 0, second: int = 0
) -> datetime.datetime:
    return datetime.datetime(year, month, day, hour, minute, second, tzinfo=UTC)


# ----------------------------------------------------------------------------
# get_current_price
# ----------------------------------------------------------------------------


class TestGetCurrentPrice:
    def test_empty_dict_returns_none(self) -> None:
        assert get_current_price({}) is None

    def test_picks_smallest_end_time_after_now(self) -> None:
        # API timestamps are slot END times. At 10:36 UTC the active slot is
        # the one ending at 10:45 (i.e. delivery period 10:30–10:45).
        prices = {
            "2026-04-26T10:30:00Z": 0.20,
            "2026-04-26T10:45:00Z": 0.30,
            "2026-04-26T11:00:00Z": 0.40,
        }
        with patch("helpers.datetime") as mock_dt:
            mock_dt.datetime.now.return_value = _at(2026, 4, 26, 10, 36)
            mock_dt.datetime.fromisoformat = datetime.datetime.fromisoformat
            mock_dt.timezone = datetime.timezone
            assert get_current_price(prices) == 0.30

    def test_returns_none_when_all_slots_in_past(self) -> None:
        prices = {"2026-04-26T08:00:00Z": 0.20}
        with patch("helpers.datetime") as mock_dt:
            mock_dt.datetime.now.return_value = _at(2026, 4, 26, 12, 0)
            mock_dt.datetime.fromisoformat = datetime.datetime.fromisoformat
            mock_dt.timezone = datetime.timezone
            assert get_current_price(prices) is None

    def test_handles_negative_prices(self) -> None:
        prices = {"2026-04-26T10:45:00Z": -0.05}
        with patch("helpers.datetime") as mock_dt:
            mock_dt.datetime.now.return_value = _at(2026, 4, 26, 10, 30)
            mock_dt.datetime.fromisoformat = datetime.datetime.fromisoformat
            mock_dt.timezone = datetime.timezone
            assert get_current_price(prices) == -0.05

    def test_skips_unparsable_keys(self) -> None:
        prices = {
            "garbage": 9.99,
            "2026-04-26T10:45:00Z": 0.30,
        }
        with patch("helpers.datetime") as mock_dt:
            mock_dt.datetime.now.return_value = _at(2026, 4, 26, 10, 30)
            mock_dt.datetime.fromisoformat = datetime.datetime.fromisoformat
            mock_dt.timezone = datetime.timezone
            assert get_current_price(prices) == 0.30


# ----------------------------------------------------------------------------
# build_forecast
# ----------------------------------------------------------------------------


class TestBuildForecast:
    def test_empty_input(self) -> None:
        assert build_forecast({}, now=_at(2026, 4, 26, 10, 0)) == []

    def test_filters_past_slots(self) -> None:
        prices = {
            "2026-04-26T08:00:00Z": 0.10,  # ended 2 hours ago
            "2026-04-26T10:15:00Z": 0.20,  # active slot at now=10:00
        }
        result = build_forecast(prices, now=_at(2026, 4, 26, 10, 0))
        assert len(result) == 1
        assert result[0]["price"] == 0.20

    def test_respects_horizon(self) -> None:
        prices = {
            "2026-04-26T11:00:00Z": 0.10,
            "2026-04-26T15:00:00Z": 0.20,  # 5h in the future
        }
        result = build_forecast(prices, horizon_hours=2, now=_at(2026, 4, 26, 10, 0))
        prices_in_result = [s["price"] for s in result]
        assert 0.10 in prices_in_result
        assert 0.20 not in prices_in_result

    def test_derives_start_from_end(self) -> None:
        prices = {"2026-04-26T11:00:00Z": 0.10}
        result = build_forecast(prices, now=_at(2026, 4, 26, 10, 0))
        assert result[0]["end"] == "2026-04-26T11:00:00+00:00"
        assert result[0]["start"] == "2026-04-26T10:45:00+00:00"

    def test_sorted_by_start(self) -> None:
        prices = {
            "2026-04-26T13:00:00Z": 0.30,
            "2026-04-26T11:00:00Z": 0.10,
            "2026-04-26T12:00:00Z": 0.20,
        }
        result = build_forecast(prices, now=_at(2026, 4, 26, 10, 0))
        starts = [s["start"] for s in result]
        assert starts == sorted(starts)


# ----------------------------------------------------------------------------
# compose_all_in_prices
# ----------------------------------------------------------------------------


class TestComposeAllInPrices:
    """Modul-3-aware all-in price composition.

    Call-site convention: all four price inputs are VAT-inclusive EUR/kWh.
    """

    _VAT = 1.19
    _ENERGY_TAX = 0.0205  # typical German EnergieStG rate, net
    _PURCHASING = 0.015
    _FIXED_TARIFF = 0.0712
    _FEED_IN_ADJ = 0.0001
    _DYNAMIC_STATIC = 0.065  # Modul-1 flat markup, net

    @property
    def _fixed_net(self) -> float:
        return (
            self._ENERGY_TAX + self._PURCHASING + self._FIXED_TARIFF + self._FEED_IN_ADJ
        )

    @property
    def _fixed_with_vat(self) -> float:
        return self._fixed_net * self._VAT

    @property
    def _dynamic_static_with_vat(self) -> float:
        return self._DYNAMIC_STATIC * self._VAT

    def test_modul1_fallback_matches_scalar_markup(self) -> None:
        """Modul-1 site (empty grid-fee dict) → every slot uses the scalar."""
        prices_with_vat = {
            "2026-04-26T10:00:00Z": 0.30 * self._VAT,
            "2026-04-26T10:15:00Z": 0.25 * self._VAT,
        }
        out = compose_all_in_prices(
            prices_with_vat,
            enwg14a_grid_fee_with_vat={},
            grid_cost_fixed_components_with_vat=self._fixed_with_vat,
            grid_cost_dynamic_markup_with_vat=self._dynamic_static_with_vat,
        )
        expected = {
            k: v + self._fixed_with_vat + self._dynamic_static_with_vat
            for k, v in prices_with_vat.items()
        }
        for k, v in expected.items():
            assert out[k] == pytest.approx(v, abs=1e-9)

    def test_modul3_dynamic_fee_varies_per_slot(self) -> None:
        """Modul-3 site (grid-fee dict filled) → HT/NT varies the all-in."""
        prices_with_vat = {
            "2026-04-26T10:00:00Z": 0.30 * self._VAT,
            "2026-04-26T22:00:00Z": 0.20 * self._VAT,
        }
        grid_fee_with_vat = {
            "2026-04-26T10:00:00Z": 0.08 * self._VAT,  # HT
            "2026-04-26T22:00:00Z": 0.03 * self._VAT,  # NT
        }
        out = compose_all_in_prices(
            prices_with_vat,
            enwg14a_grid_fee_with_vat=grid_fee_with_vat,
            grid_cost_fixed_components_with_vat=self._fixed_with_vat,
            grid_cost_dynamic_markup_with_vat=self._dynamic_static_with_vat,
        )
        ht_expected = (
            prices_with_vat["2026-04-26T10:00:00Z"]
            + self._fixed_with_vat
            + grid_fee_with_vat["2026-04-26T10:00:00Z"]
        )
        nt_expected = (
            prices_with_vat["2026-04-26T22:00:00Z"]
            + self._fixed_with_vat
            + grid_fee_with_vat["2026-04-26T22:00:00Z"]
        )
        assert out["2026-04-26T10:00:00Z"] == pytest.approx(ht_expected, abs=1e-9)
        assert out["2026-04-26T22:00:00Z"] == pytest.approx(nt_expected, abs=1e-9)
        # HT and NT must actually differ — the whole point of Modul 3.
        assert out["2026-04-26T10:00:00Z"] != pytest.approx(
            out["2026-04-26T22:00:00Z"], abs=1e-3
        )

    def test_modul3_slot_without_fee_falls_back_to_scalar(self) -> None:
        """A Modul-3 slot missing from the fee dict uses the static scalar."""
        prices_with_vat = {
            "2026-04-26T10:00:00Z": 0.30 * self._VAT,
            "2026-04-26T22:00:00Z": 0.20 * self._VAT,
        }
        grid_fee_with_vat = {"2026-04-26T10:00:00Z": 0.08 * self._VAT}
        out = compose_all_in_prices(
            prices_with_vat,
            enwg14a_grid_fee_with_vat=grid_fee_with_vat,
            grid_cost_fixed_components_with_vat=self._fixed_with_vat,
            grid_cost_dynamic_markup_with_vat=self._dynamic_static_with_vat,
        )
        covered = (
            prices_with_vat["2026-04-26T10:00:00Z"]
            + self._fixed_with_vat
            + grid_fee_with_vat["2026-04-26T10:00:00Z"]
        )
        fallback = (
            prices_with_vat["2026-04-26T22:00:00Z"]
            + self._fixed_with_vat
            + self._dynamic_static_with_vat
        )
        assert out["2026-04-26T10:00:00Z"] == pytest.approx(covered, abs=1e-9)
        assert out["2026-04-26T22:00:00Z"] == pytest.approx(fallback, abs=1e-9)

    def test_none_grid_fee_dict_falls_back_to_scalar(self) -> None:
        """``None`` for the fee dict is equivalent to an empty dict."""
        prices_with_vat = {"2026-04-26T10:00:00Z": 0.30 * self._VAT}
        out = compose_all_in_prices(
            prices_with_vat,
            enwg14a_grid_fee_with_vat=None,
            grid_cost_fixed_components_with_vat=self._fixed_with_vat,
            grid_cost_dynamic_markup_with_vat=self._dynamic_static_with_vat,
        )
        expected = (
            prices_with_vat["2026-04-26T10:00:00Z"]
            + self._fixed_with_vat
            + self._dynamic_static_with_vat
        )
        assert out["2026-04-26T10:00:00Z"] == pytest.approx(expected, abs=1e-9)

    def test_none_dynamic_markup_treated_as_zero(self) -> None:
        """A None scalar must not raise — treat as 0.0."""
        prices_with_vat = {"2026-04-26T10:00:00Z": 0.30 * self._VAT}
        out = compose_all_in_prices(
            prices_with_vat,
            enwg14a_grid_fee_with_vat={},
            grid_cost_fixed_components_with_vat=self._fixed_with_vat,
            grid_cost_dynamic_markup_with_vat=None,
        )
        expected = prices_with_vat["2026-04-26T10:00:00Z"] + self._fixed_with_vat + 0.0
        assert out["2026-04-26T10:00:00Z"] == pytest.approx(expected, abs=1e-9)

    def test_negative_spot_price_composes_cleanly(self) -> None:
        """Negative spot + positive grid fee stays composable (may still be negative)."""
        prices_with_vat = {"2026-04-26T13:00:00Z": -0.10 * self._VAT}
        grid_fee_with_vat = {"2026-04-26T13:00:00Z": 0.08 * self._VAT}
        out = compose_all_in_prices(
            prices_with_vat,
            enwg14a_grid_fee_with_vat=grid_fee_with_vat,
            grid_cost_fixed_components_with_vat=self._fixed_with_vat,
            grid_cost_dynamic_markup_with_vat=self._dynamic_static_with_vat,
        )
        expected = (
            prices_with_vat["2026-04-26T13:00:00Z"]
            + self._fixed_with_vat
            + grid_fee_with_vat["2026-04-26T13:00:00Z"]
        )
        assert out["2026-04-26T13:00:00Z"] == pytest.approx(expected, abs=1e-9)


# ----------------------------------------------------------------------------
# build_grid_fee_forecast
# ----------------------------------------------------------------------------


class TestBuildGridFeeForecast:
    def test_empty_input(self) -> None:
        assert build_grid_fee_forecast({}, {}, now=_at(2026, 4, 26, 10, 0)) == []

    def test_pairs_net_and_vat(self) -> None:
        net = {"2026-04-26T11:00:00Z": 0.08}
        with_vat = {"2026-04-26T11:00:00Z": 0.0952}
        result = build_grid_fee_forecast(net, with_vat, now=_at(2026, 4, 26, 10, 0))
        assert len(result) == 1
        assert result[0]["price"] == 0.08
        assert result[0]["price_with_vat"] == 0.0952

    def test_skips_slots_missing_from_vat_dict(self) -> None:
        net = {"2026-04-26T11:00:00Z": 0.08, "2026-04-26T11:15:00Z": 0.09}
        with_vat = {"2026-04-26T11:00:00Z": 0.0952}
        result = build_grid_fee_forecast(net, with_vat, now=_at(2026, 4, 26, 10, 0))
        assert len(result) == 1
        assert result[0]["end"].startswith("2026-04-26T11:00:00")

    def test_respects_horizon(self) -> None:
        net = {"2026-04-26T11:00:00Z": 0.08, "2026-04-26T15:00:00Z": 0.09}
        with_vat = {"2026-04-26T11:00:00Z": 0.0952, "2026-04-26T15:00:00Z": 0.1071}
        result = build_grid_fee_forecast(
            net, with_vat, horizon_hours=2, now=_at(2026, 4, 26, 10, 0)
        )
        ends = [s["end"] for s in result]
        assert len(ends) == 1
        assert ends[0].startswith("2026-04-26T11:00:00")

    def test_sorted_by_start(self) -> None:
        net = {
            "2026-04-26T13:00:00Z": 0.09,
            "2026-04-26T11:00:00Z": 0.07,
            "2026-04-26T12:00:00Z": 0.08,
        }
        with_vat = {k: v * 1.19 for k, v in net.items()}
        result = build_grid_fee_forecast(net, with_vat, now=_at(2026, 4, 26, 10, 0))
        starts = [s["start"] for s in result]
        assert starts == sorted(starts)


# ----------------------------------------------------------------------------
# split_prices_by_date
# ----------------------------------------------------------------------------


class TestSplitPricesByDate:
    def test_splits_correctly(self) -> None:
        prices = {
            "2026-04-26T10:00:00Z": 0.10,
            "2026-04-26T23:45:00Z": 0.20,
            "2026-04-27T00:15:00Z": 0.30,
            "2026-04-27T12:00:00Z": 0.40,
        }
        today, tomorrow = split_prices_by_date(
            prices, datetime.date(2026, 4, 26), datetime.date(2026, 4, 27)
        )
        assert sorted(today) == [0.10, 0.20]
        assert sorted(tomorrow) == [0.30, 0.40]

    def test_unknown_date_is_excluded(self) -> None:
        prices = {"2025-01-01T10:00:00Z": 0.10}
        today, tomorrow = split_prices_by_date(
            prices, datetime.date(2026, 4, 26), datetime.date(2026, 4, 27)
        )
        assert today == []
        assert tomorrow == []


# ----------------------------------------------------------------------------
# aggregate_optimization_events
# ----------------------------------------------------------------------------


@dataclass
class _StubEvent:
    total_cost: float | None = None
    energy_bought: float | None = None
    energy_sold: float | None = None
    from_time: str | None = None
    timestamp: str = ""


class TestAggregateOptimizationEvents:
    def test_empty_list(self) -> None:
        result = aggregate_optimization_events([])
        assert result == {
            "event_count": 0,
            "total_cost": None,
            "energy_bought": None,
            "energy_sold": None,
            "last_event": None,
        }

    def test_all_none_fields_aggregate_to_none(self) -> None:
        events = [_StubEvent(from_time="2026-04-26T10:00:00Z")]
        result = aggregate_optimization_events(events)
        assert result["event_count"] == 1
        assert result["total_cost"] is None
        assert result["energy_bought"] is None
        assert result["energy_sold"] is None
        assert result["last_event"] is events[0]

    def test_aggregates_present_values(self) -> None:
        events = [
            _StubEvent(
                total_cost=1.0,
                energy_bought=2.0,
                energy_sold=0.5,
                from_time="2026-04-26T09:00:00Z",
            ),
            _StubEvent(
                total_cost=2.0,
                energy_bought=3.0,
                energy_sold=None,
                from_time="2026-04-26T10:00:00Z",
            ),
        ]
        result = aggregate_optimization_events(events)
        assert result["event_count"] == 2
        assert result["total_cost"] == 3.0
        assert result["energy_bought"] == 5.0
        assert result["energy_sold"] == 0.5

    def test_last_event_is_latest_from_time(self) -> None:
        events = [
            _StubEvent(from_time="2026-04-26T08:00:00Z"),
            _StubEvent(from_time="2026-04-26T15:00:00Z"),
            _StubEvent(from_time="2026-04-26T11:00:00Z"),
        ]
        result = aggregate_optimization_events(events)
        assert result["last_event"].from_time == "2026-04-26T15:00:00Z"

    def test_event_count_sums_slot_counts(self) -> None:
        """SDK ≥ 0.4.2 aggregates same-decision slots into a single event with
        ``slot_count``; ``event_count`` must reflect the underlying 15-min-slot
        total, not the number of event objects.
        """

        @dataclass
        class _AggEvent:
            slot_count: int
            from_time: str | None = None
            timestamp: str = ""
            total_cost: float | None = None
            energy_bought: float | None = None
            energy_sold: float | None = None

        events = [
            _AggEvent(slot_count=4, from_time="2026-09-22T15:00:00Z"),
            _AggEvent(slot_count=1, from_time="2026-09-22T16:00:00Z"),
            _AggEvent(slot_count=2, from_time="2026-09-22T16:15:00Z"),
        ]
        result = aggregate_optimization_events(events)
        assert result["event_count"] == 7


# ----------------------------------------------------------------------------
# find_cheapest_window
# ----------------------------------------------------------------------------


def _slot(start: str, end: str, price: float) -> dict:
    return {"start": start, "end": end, "price": price}


class TestFindCheapestWindow:
    def test_returns_none_when_forecast_too_short(self) -> None:
        forecast = [
            _slot("2026-04-26T10:00:00+00:00", "2026-04-26T10:15:00+00:00", 0.1)
        ]
        assert find_cheapest_window(forecast, slot_count=4) is None

    def test_returns_none_for_zero_slot_count(self) -> None:
        forecast = [
            _slot("2026-04-26T10:00:00+00:00", "2026-04-26T10:15:00+00:00", 0.1)
        ]
        assert find_cheapest_window(forecast, slot_count=0) is None

    def test_finds_cheapest_two_slot_window(self) -> None:
        forecast = [
            _slot("2026-04-26T10:00:00+00:00", "2026-04-26T10:15:00+00:00", 0.30),
            _slot("2026-04-26T10:15:00+00:00", "2026-04-26T10:30:00+00:00", 0.10),
            _slot("2026-04-26T10:30:00+00:00", "2026-04-26T10:45:00+00:00", 0.05),
            _slot("2026-04-26T10:45:00+00:00", "2026-04-26T11:00:00+00:00", 0.40),
        ]
        result = find_cheapest_window(forecast, slot_count=2)
        assert result is not None
        # Cheapest 2-slot window is index 1+2: (0.10 + 0.05) / 2 = 0.075
        assert result["start"] == "2026-04-26T10:15:00+00:00"
        assert result["end"] == "2026-04-26T10:45:00+00:00"
        assert result["average_price"] == 0.075
        assert result["slot_count"] == 2

    def test_respects_earliest_start(self) -> None:
        forecast = [
            _slot("2026-04-26T10:00:00+00:00", "2026-04-26T10:15:00+00:00", 0.05),
            _slot("2026-04-26T10:15:00+00:00", "2026-04-26T10:30:00+00:00", 0.05),
            _slot("2026-04-26T10:30:00+00:00", "2026-04-26T10:45:00+00:00", 0.30),
            _slot("2026-04-26T10:45:00+00:00", "2026-04-26T11:00:00+00:00", 0.30),
        ]
        result = find_cheapest_window(
            forecast,
            slot_count=2,
            earliest_start=datetime.datetime(2026, 4, 26, 10, 30, tzinfo=UTC),
        )
        assert result is not None
        assert result["start"] == "2026-04-26T10:30:00+00:00"

    def test_respects_latest_end(self) -> None:
        forecast = [
            _slot("2026-04-26T10:00:00+00:00", "2026-04-26T10:15:00+00:00", 0.30),
            _slot("2026-04-26T10:15:00+00:00", "2026-04-26T10:30:00+00:00", 0.30),
            _slot("2026-04-26T10:30:00+00:00", "2026-04-26T10:45:00+00:00", 0.05),
            _slot("2026-04-26T10:45:00+00:00", "2026-04-26T11:00:00+00:00", 0.05),
        ]
        result = find_cheapest_window(
            forecast,
            slot_count=2,
            latest_end=datetime.datetime(2026, 4, 26, 10, 30, tzinfo=UTC),
        )
        assert result is not None
        assert result["end"] == "2026-04-26T10:30:00+00:00"

    def test_no_window_matches_constraints(self) -> None:
        forecast = [
            _slot("2026-04-26T10:00:00+00:00", "2026-04-26T10:15:00+00:00", 0.10),
        ]
        result = find_cheapest_window(
            forecast,
            slot_count=1,
            earliest_start=datetime.datetime(2026, 4, 26, 12, 0, tzinfo=UTC),
        )
        assert result is None

    def test_handles_negative_prices(self) -> None:
        forecast = [
            _slot("2026-04-26T10:00:00+00:00", "2026-04-26T10:15:00+00:00", 0.10),
            _slot("2026-04-26T10:15:00+00:00", "2026-04-26T10:30:00+00:00", -0.05),
        ]
        result = find_cheapest_window(forecast, slot_count=1)
        assert result is not None
        assert result["average_price"] == -0.05


# ----------------------------------------------------------------------------
# find_most_expensive_window
# ----------------------------------------------------------------------------


class TestFindMostExpensiveWindow:
    def test_returns_none_when_forecast_too_short(self) -> None:
        forecast = [
            _slot("2026-04-26T10:00:00+00:00", "2026-04-26T10:15:00+00:00", 0.1)
        ]
        assert find_most_expensive_window(forecast, slot_count=4) is None

    def test_finds_most_expensive_two_slot_window(self) -> None:
        forecast = [
            _slot("2026-04-26T10:00:00+00:00", "2026-04-26T10:15:00+00:00", 0.10),
            _slot("2026-04-26T10:15:00+00:00", "2026-04-26T10:30:00+00:00", 0.40),
            _slot("2026-04-26T10:30:00+00:00", "2026-04-26T10:45:00+00:00", 0.50),
            _slot("2026-04-26T10:45:00+00:00", "2026-04-26T11:00:00+00:00", 0.20),
        ]
        result = find_most_expensive_window(forecast, slot_count=2)
        assert result is not None
        # Most expensive 2-slot window is index 1+2: (0.40 + 0.50) / 2 = 0.45
        assert result["start"] == "2026-04-26T10:15:00+00:00"
        assert result["end"] == "2026-04-26T10:45:00+00:00"
        assert result["average_price"] == 0.45
        assert result["slot_count"] == 2

    def test_respects_earliest_start(self) -> None:
        forecast = [
            _slot("2026-04-26T10:00:00+00:00", "2026-04-26T10:15:00+00:00", 0.50),
            _slot("2026-04-26T10:15:00+00:00", "2026-04-26T10:30:00+00:00", 0.50),
            _slot("2026-04-26T10:30:00+00:00", "2026-04-26T10:45:00+00:00", 0.10),
            _slot("2026-04-26T10:45:00+00:00", "2026-04-26T11:00:00+00:00", 0.10),
        ]
        result = find_most_expensive_window(
            forecast,
            slot_count=2,
            earliest_start=datetime.datetime(2026, 4, 26, 10, 30, tzinfo=UTC),
        )
        assert result is not None
        assert result["start"] == "2026-04-26T10:30:00+00:00"
        assert result["average_price"] == 0.10  # only post-30 slots are eligible

    def test_handles_negative_prices(self) -> None:
        forecast = [
            _slot("2026-04-26T10:00:00+00:00", "2026-04-26T10:15:00+00:00", -0.05),
            _slot("2026-04-26T10:15:00+00:00", "2026-04-26T10:30:00+00:00", -0.10),
        ]
        result = find_most_expensive_window(forecast, slot_count=1)
        assert result is not None
        # Most expensive (least negative) is -0.05
        assert result["average_price"] == -0.05


# ----------------------------------------------------------------------------
# active_optimization_event
# ----------------------------------------------------------------------------


@dataclass
class _ActiveStubEvent:
    asset: str
    decision: str
    from_time: str | None
    to_time: str | None


class TestActiveOptimizationEvent:
    def test_returns_none_for_empty_list(self) -> None:
        assert active_optimization_event([], "BATTERY", _at(2026, 5, 8, 12, 0)) is None

    def test_finds_active_event_in_window(self) -> None:
        events = [
            _ActiveStubEvent(
                asset="BATTERY",
                decision="BATTERY_CHARGE_FROM_GRID",
                from_time="2026-05-08T12:00:00Z",
                to_time="2026-05-08T12:15:00Z",
            ),
        ]
        result = active_optimization_event(events, "BATTERY", _at(2026, 5, 8, 12, 7))
        assert result is events[0]

    def test_excludes_event_before_from_time(self) -> None:
        events = [
            _ActiveStubEvent(
                asset="BATTERY",
                decision="BATTERY_CHARGE_FROM_GRID",
                from_time="2026-05-08T12:00:00Z",
                to_time="2026-05-08T12:15:00Z",
            ),
        ]
        assert (
            active_optimization_event(events, "BATTERY", _at(2026, 5, 8, 11, 59))
            is None
        )

    def test_excludes_event_at_or_after_to_time(self) -> None:
        events = [
            _ActiveStubEvent(
                asset="BATTERY",
                decision="BATTERY_CHARGE_FROM_GRID",
                from_time="2026-05-08T12:00:00Z",
                to_time="2026-05-08T12:15:00Z",
            ),
        ]
        # to_time is exclusive
        assert (
            active_optimization_event(events, "BATTERY", _at(2026, 5, 8, 12, 15))
            is None
        )

    def test_filters_by_asset(self) -> None:
        events = [
            _ActiveStubEvent(
                asset="HEATPUMP",
                decision="HEATPUMP_RECOMMEND_ON",
                from_time="2026-05-08T12:00:00Z",
                to_time="2026-05-08T12:15:00Z",
            ),
        ]
        assert (
            active_optimization_event(events, "BATTERY", _at(2026, 5, 8, 12, 7)) is None
        )

    def test_skips_events_with_invalid_timestamps(self) -> None:
        events = [
            _ActiveStubEvent(
                asset="BATTERY", decision="X", from_time=None, to_time=None
            ),
            _ActiveStubEvent(
                asset="BATTERY",
                decision="X",
                from_time="garbage",
                to_time="2026-05-08T12:15:00Z",
            ),
            _ActiveStubEvent(
                asset="BATTERY",
                decision="BATTERY_NO_CHARGE",
                from_time="2026-05-08T12:00:00Z",
                to_time="2026-05-08T12:15:00Z",
            ),
        ]
        result = active_optimization_event(events, "BATTERY", _at(2026, 5, 8, 12, 5))
        assert result is events[2]

    def test_uses_end_time_over_to_time_for_multislot_events(self) -> None:
        """SDK ≥ 0.4.2 aggregates same-decision consecutive slots into one event;
        ``to_time`` describes only the first slot, ``end_time`` covers the full
        span. Active-window checks must respect ``end_time`` — otherwise a
        60-min event silently deactivates at the 15-min mark.
        """

        @dataclass
        class _AggEvent:
            asset: str
            decision: str
            from_time: str | None
            to_time: str | None
            end_time: str | None

        events = [
            _AggEvent(
                asset="BATTERY",
                decision="BATTERY_CHARGE_FROM_GRID",
                from_time="2026-09-22T12:00:00Z",
                to_time="2026-09-22T12:15:00Z",  # first slot only
                end_time="2026-09-22T13:00:00Z",  # full four-slot span
            ),
        ]
        # 45 minutes into the aggregated hour — must still match
        result = active_optimization_event(events, "BATTERY", _at(2026, 9, 22, 12, 45))
        assert result is events[0]


# ----------------------------------------------------------------------------
# trapezoidal_delta_kwh
# ----------------------------------------------------------------------------


class TestTrapezoidalDeltaKwh:
    def test_constant_1kw_for_1_hour_yields_1kwh(self) -> None:
        result = trapezoidal_delta_kwh(
            1000.0,
            _at(2026, 4, 26, 10, 0),
            1000.0,
            _at(2026, 4, 26, 11, 0),
        )
        assert result == pytest.approx(1.0)

    def test_returns_none_for_negative_average(self) -> None:
        result = trapezoidal_delta_kwh(
            -100.0,
            _at(2026, 4, 26, 10, 0),
            -100.0,
            _at(2026, 4, 26, 11, 0),
        )
        assert result is None

    def test_returns_none_for_zero_average(self) -> None:
        result = trapezoidal_delta_kwh(
            0.0,
            _at(2026, 4, 26, 10, 0),
            0.0,
            _at(2026, 4, 26, 11, 0),
        )
        assert result is None

    def test_averages_power_over_interval(self) -> None:
        # 0W → 1000W over 1 hour → avg 500W → 0.5 kWh
        result = trapezoidal_delta_kwh(
            0.0,
            _at(2026, 4, 26, 10, 0),
            1000.0,
            _at(2026, 4, 26, 11, 0),
        )
        assert result == pytest.approx(0.5)

    def test_30_second_sample_at_2kw(self) -> None:
        # 2000W constant for 30s → 2000 * (30/3600) / 1000 ≈ 0.01667 kWh
        result = trapezoidal_delta_kwh(
            2000.0,
            _at(2026, 4, 26, 10, 0, 0),
            2000.0,
            datetime.datetime(2026, 4, 26, 10, 0, 30, tzinfo=UTC),
        )
        assert result == pytest.approx(2000 * (30 / 3600) / 1000)


# ----------------------------------------------------------------------------
# weather_symbol_to_ha_condition
# ----------------------------------------------------------------------------


class TestWeatherSymbolToHaCondition:
    @pytest.mark.parametrize(
        "symbol_id,expected",
        [
            (1, "sunny"),
            (2, "sunny"),
            (3, "partlycloudy"),
            (4, "cloudy"),
            (5, "rainy"),
            (8, "rainy"),
            (15, "pouring"),
            (101, "clear-night"),
            (102, "clear-night"),
            (103, "partlycloudy"),
            (104, "cloudy"),
            (105, "rainy"),
            (108, "rainy"),
            (115, "pouring"),
        ],
    )
    def test_known_symbols_map_to_ha_conditions(
        self, symbol_id: int, expected: str
    ) -> None:
        assert weather_symbol_to_ha_condition(symbol_id) == expected

    def test_none_symbol_returns_none(self) -> None:
        assert weather_symbol_to_ha_condition(None) is None

    def test_unknown_symbol_returns_none(self) -> None:
        # 999 is not in our mapping; the WeatherEntity should fall back rather
        # than crash, so the helper returns None.
        assert weather_symbol_to_ha_condition(999) is None


class TestResolveCurrency:
    """Country code → ISO 4217 currency mapping for the seven 1KOMMA5° markets."""

    @pytest.mark.parametrize(
        ("country", "expected"),
        [
            ("DE", "EUR"),
            ("NL", "EUR"),
            ("FI", "EUR"),
            ("ES", "EUR"),
            ("DK", "DKK"),
            ("SE", "SEK"),
            ("AU", "AUD"),
            ("de", "EUR"),  # lowercase
            ("dk", "DKK"),
        ],
    )
    def test_known_countries_resolve(self, country: str, expected: str) -> None:
        assert resolve_currency(country) == expected

    def test_none_country_defaults_to_eur(self) -> None:
        assert resolve_currency(None) == "EUR"

    def test_empty_country_defaults_to_eur(self) -> None:
        assert resolve_currency("") == "EUR"

    def test_unknown_country_defaults_to_eur(self) -> None:
        # An install in a market we haven't mapped (e.g. CH) safely falls
        # back to EUR; eurozone neighbours are correct, others can be fixed
        # in the country map without an emergency release.
        assert resolve_currency("ZZ") == "EUR"


# ----------------------------------------------------------------------------
# sdk_version — importlib.metadata fall-through
# ----------------------------------------------------------------------------


class TestSdkVersion:
    def test_returns_none_when_package_missing(self) -> None:
        from importlib.metadata import PackageNotFoundError

        from helpers import sdk_version  # type: ignore[import-not-found]

        def _raise(_: str) -> None:
            raise PackageNotFoundError("onekommafive")

        with patch("importlib.metadata.version", side_effect=_raise):
            assert sdk_version() is None


# ----------------------------------------------------------------------------
# Naive-datetime + malformed-key branches
# ----------------------------------------------------------------------------


class TestNaiveTimestamps:
    def test_get_current_price_replaces_naive_tzinfo(self) -> None:
        """Keys without ``Z`` / offset produce naive datetimes; they get UTC-tagged."""
        prices = {"2026-04-26T10:45:00": 0.30}
        with patch("helpers.datetime") as mock_dt:
            mock_dt.datetime.now.return_value = _at(2026, 4, 26, 10, 36)
            mock_dt.datetime.fromisoformat = datetime.datetime.fromisoformat
            mock_dt.UTC = datetime.UTC
            mock_dt.timedelta = datetime.timedelta
            assert get_current_price(prices) == 0.30

    def test_build_forecast_handles_naive_and_invalid_keys(self) -> None:
        prices = {
            "2026-04-26T11:00:00": 0.30,  # naive → UTC-tagged
            "not-a-timestamp": 0.99,  # malformed → skipped
        }
        with patch("helpers.datetime") as mock_dt:
            mock_dt.datetime.now.return_value = _at(2026, 4, 26, 10, 36)
            mock_dt.datetime.fromisoformat = datetime.datetime.fromisoformat
            mock_dt.UTC = datetime.UTC
            mock_dt.timedelta = datetime.timedelta
            slots = build_forecast(prices, horizon_hours=24)
        assert len(slots) == 1
        assert slots[0]["price"] == 0.30

    def test_active_optimization_event_utc_tags_naive_from_and_end(self) -> None:
        """Naive ISO strings without ``Z`` still resolve to an active event."""

        @dataclass
        class _Ev:
            asset: str
            from_time: str
            end_time: str | None = None

        events = [
            _Ev(
                asset="BATTERY",
                from_time="2026-04-26T10:00:00",
                end_time="2026-04-26T11:00:00",
            )
        ]
        now = _at(2026, 4, 26, 10, 30)
        result = active_optimization_event(events, asset="BATTERY", now=now)
        assert result is events[0]


@pytest.mark.parametrize(
    ("flag", "gateway", "expected"),
    [
        (True, None, True),
        (True, "OTHER:1", True),
        (False, "SMARTCAR:abc", False),
        (None, "SMARTCAR:abc", True),
        (None, "GRIDX:abc", False),
        (None, None, False),
        ("yes", "SMARTCAR:abc", False),
    ],
)
def test_supports_charging_sessions(flag, gateway, expected) -> None:
    """The API flag wins; a missing flag falls back on the gateway kind."""
    from types import SimpleNamespace

    ev = SimpleNamespace(
        ev_charging_sessions_supported=lambda: flag, gateway_id=lambda: gateway
    )
    assert supports_charging_sessions(ev) is expected
