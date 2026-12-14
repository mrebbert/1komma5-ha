"""Account and system metadata sensors: age, features, subscriptions, backend."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from onekommafive.models import (
        Subscription,
        SubscriptionEligibility,
    )


from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import EntityCategory
from homeassistant.util import dt as dt_util

from ..entity import (
    OneKomma5SystemStatusEntity,
)
from .base import currency_per_kwh

_LOGGER = logging.getLogger(__name__)


class OneKomma5SystemAgeDaysSensor(OneKomma5SystemStatusEntity, SensorEntity):
    """Days since the earliest measurement on this 1KOMMA5° system.

    Derived from `SystemDetails.earliest_measurement` (ISO date `YYYY-MM-DD`).
    The value is rebuilt on every coordinator update (15 min) so it advances
    by 1 within minutes of midnight without a special timer.
    """

    _attr_translation_key = "system_age_days"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = "d"
    _attr_icon = "mdi:calendar-clock"

    def __init__(
        self,
        coordinator: Any,
        system_id: str,
        system_name: str,
        details: Any | None,
    ) -> None:
        super().__init__(coordinator, system_id, system_name, "system_age_days")
        self._details = details

    @property
    def native_value(self) -> int | None:
        if self._details is None:
            return None
        earliest = getattr(self._details, "earliest_measurement", None)
        if not earliest:
            return None
        try:
            start = datetime.fromisoformat(earliest).date()
        except ValueError:
            _LOGGER.debug("Invalid earliest_measurement: %r", earliest)
            return None
        delta = (dt_util.now().date() - start).days
        return max(delta, 0)


class OneKomma5ActiveFeaturesSensor(OneKomma5SystemStatusEntity, SensorEntity):
    """Diagnostic sensor exposing the customer's enabled feature flags.

    State is the number of active features; the full list lives in the
    ``features`` attribute. Hidden from the main device card by default
    via ``entity_category=DIAGNOSTIC``.
    """

    _attr_translation_key = "active_features"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:feature-search-outline"

    def __init__(self, coordinator: Any, system_id: str, system_name: str) -> None:
        super().__init__(coordinator, system_id, system_name, "active_features")

    @property
    def native_value(self) -> int | None:
        if self.coordinator.data is None:
            return None
        return len(self.coordinator.data.active_features)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.coordinator.data is None:
            return None
        return {"features": list(self.coordinator.data.active_features)}


class OneKomma5DynamicPulsePriceGuaranteeSensor(
    OneKomma5SystemStatusEntity, SensorEntity
):
    """DP price-guarantee (currency/kWh), static value from get_subscriptions.

    Interpretation is undocumented by the SDK: magnitude empirically matches
    the flat grid-cost component of the all-in price, not a max total price.
    Compare with current_electricity_price attributes before wiring automations.
    """

    _attr_translation_key = "dynamic_pulse_price_guarantee"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 4
    _attr_icon = "mdi:shield-check-outline"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self,
        coordinator: Any,
        system_id: str,
        system_name: str,
        value_eur_per_kwh: float,
        version: str | None,
        *,
        currency: str = "EUR",
    ) -> None:
        super().__init__(
            coordinator, system_id, system_name, "dynamic_pulse_price_guarantee"
        )
        self._attr_native_unit_of_measurement = currency_per_kwh(currency)
        self._value = value_eur_per_kwh
        self._version = version

    @property
    def native_value(self) -> float:
        return self._value

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self._version is None:
            return None
        return {"version": self._version}


# Fields of a Subscription that are safe to surface on the active-subscriptions
# sensor's attribute dict. All other fields (id, site_id, customer_id,
# electricity_contract_number, market_location_id, terms_and_conditions_url,
# raw) stay out, they are PII or carry the full raw CRM record.


_SUBSCRIPTION_PII_SAFE_FIELDS: tuple[str, ...] = (
    "type",
    "status",
    "start_date",
    "end_date",
    "signed_date",
    "notice_period_number",
    "notice_period_interval",
    "renewal",
    "billing_frequency",
    "price_eur",
    "currency",
    "payment_method",
    "country_code",
)

# Fields of an AgreedTerm revision that are safe to surface alongside the
# contract. ``id`` and ``product_subscription_id`` are UUIDs that re-identify
# the contract/revision pair and stay out; ``terms_and_conditions`` carries
# document links and stays with the raw record.


_AGREED_TERM_PII_SAFE_FIELDS: tuple[str, ...] = (
    "revision",
    "reason",
    "price_amount_minor",
    "price_currency",
    "billing_frequency",
    "renewal",
    "notice_period_interval",
    "notice_period_number",
    "effective_from",
    "effective_until",
)


def _agreed_terms_pii_safe(sub: Subscription) -> list[dict[str, Any]]:
    """Return the PII-safe revision list for a Subscription.

    Older backend responses predate the field and :attr:`Subscription.agreed_terms`
    is then an empty list, which this helper surfaces as ``[]`` on the attribute
    so dashboards stay consistent.
    """
    return [
        {field: getattr(term, field) for field in _AGREED_TERM_PII_SAFE_FIELDS}
        for term in getattr(sub, "agreed_terms", []) or []
    ]


def _next_price_change(subscriptions: list[Subscription]) -> dict[str, Any] | None:
    """Earliest future price revision across all ACTIVE contracts.

    Returns ``None`` when no ACTIVE contract carries a revision whose
    ``effective_from`` lies after now. On a tie the earliest wins; when the
    chosen revision has no predecessor (rare, backend only publishes the
    current revision) the ``current_price_*`` fields are ``None``.
    """
    now = dt_util.utcnow()
    best: tuple[datetime, Subscription, Any] | None = None
    for sub in subscriptions:
        if sub.status != "ACTIVE":
            continue
        for term in getattr(sub, "agreed_terms", []) or []:
            raw = term.effective_from
            if not raw:
                continue
            try:
                parsed = dt_util.parse_datetime(raw)
            except (TypeError, ValueError):
                parsed = None
            if parsed is None or parsed <= now:
                continue
            if best is None or parsed < best[0]:
                best = (parsed, sub, term)
    if best is None:
        return None
    effective, sub, term = best
    predecessors = [
        t
        for t in (sub.agreed_terms or [])
        if t.effective_from
        and (parsed := dt_util.parse_datetime(t.effective_from)) is not None
        and parsed <= now
    ]
    predecessors.sort(key=lambda t: t.effective_from or "")
    current = predecessors[-1] if predecessors else None
    return {
        "effective_from": effective,
        "subscription_type": sub.type,
        "next_price_amount_minor": term.price_amount_minor,
        "next_price_currency": term.price_currency,
        "next_billing_frequency": term.billing_frequency,
        "current_price_amount_minor": current.price_amount_minor if current else None,
        "current_price_currency": current.price_currency if current else None,
    }


class OneKomma5ActiveSubscriptionsSensor(OneKomma5SystemStatusEntity, SensorEntity):
    """Diagnostic sensor: number of active contracts; PII-safe contract list.

    State is the count of subscriptions with ``status == "ACTIVE"``. The full
    PII-redacted contract list sits on the ``contracts`` attribute for
    dashboards. Setup-time captured, subscriptions change on contract events,
    not during normal runtime.
    """

    _attr_translation_key = "active_subscriptions"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:file-document-check-outline"

    def __init__(
        self,
        coordinator: Any,
        system_id: str,
        system_name: str,
        subscriptions: list[Subscription],
    ) -> None:
        super().__init__(coordinator, system_id, system_name, "active_subscriptions")
        self._subscriptions = subscriptions

    @property
    def native_value(self) -> int:
        return sum(1 for s in self._subscriptions if s.status == "ACTIVE")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "contracts": [
                {
                    **{
                        field: getattr(sub, field)
                        for field in _SUBSCRIPTION_PII_SAFE_FIELDS
                    },
                    "agreed_terms": _agreed_terms_pii_safe(sub),
                }
                for sub in self._subscriptions
            ]
        }


class OneKomma5SubscriptionEligibilitySensor(OneKomma5SystemStatusEntity, SensorEntity):
    """Diagnostic sensor: 1KOMMA5°Care add-on eligibility.

    State is the number of add-ons the account qualifies for. Attributes list
    the eligible product types and the gated ones with the CRM-provided reason.
    """

    _attr_translation_key = "subscription_eligibility"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:gift-outline"

    def __init__(
        self,
        coordinator: Any,
        system_id: str,
        system_name: str,
        eligibility: list[SubscriptionEligibility],
    ) -> None:
        super().__init__(
            coordinator, system_id, system_name, "subscription_eligibility"
        )
        self._eligibility = eligibility

    @property
    def native_value(self) -> int:
        return sum(1 for item in self._eligibility if item.eligible)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "eligible": [item.type for item in self._eligibility if item.eligible],
            "ineligible": [
                {"type": item.type, "reason": item.reason}
                for item in self._eligibility
                if not item.eligible
            ],
        }


class OneKomma5NextPriceChangeSensor(OneKomma5SystemStatusEntity, SensorEntity):
    """Diagnostic sensor: next planned subscription price change.

    State is the ISO-timestamp of the earliest future ``effective_from`` across
    all ACTIVE contract revisions, or ``None`` when no future revision exists.
    The attribute dict carries the subscription type, the next price (minor
    units + currency + billing frequency) and the current revision's price for
    comparison. Setup-time captured, same lifecycle as ``active_subscriptions``.
    """

    _attr_translation_key = "next_subscription_price_change"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_icon = "mdi:cash-clock"

    def __init__(
        self,
        coordinator: Any,
        system_id: str,
        system_name: str,
        subscriptions: list[Subscription],
    ) -> None:
        super().__init__(
            coordinator, system_id, system_name, "next_subscription_price_change"
        )
        self._subscriptions = subscriptions

    @property
    def native_value(self) -> datetime | None:
        info = _next_price_change(self._subscriptions)
        return info["effective_from"] if info else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        info = _next_price_change(self._subscriptions)
        if not info:
            return {}
        return {
            "subscription_type": info["subscription_type"],
            "next_price_amount_minor": info["next_price_amount_minor"],
            "next_price_currency": info["next_price_currency"],
            "next_billing_frequency": info["next_billing_frequency"],
            "current_price_amount_minor": info["current_price_amount_minor"],
            "current_price_currency": info["current_price_currency"],
        }


# ENUM option keys for the EMP backend sensor. Lowercase + ASCII-only to
# satisfy hassfest's translation-key pattern [a-z0-9-_]+; translations map
# each key to the display-cased label ("gridx" → "GridX", "1k5" → "1KOMMA5°").


_EMP_BACKEND_OPTIONS: tuple[str, ...] = ("gridx", "1k5", "unknown")


class OneKomma5EmpBackendSensor(OneKomma5SystemStatusEntity, SensorEntity):
    """Diagnostic ENUM sensor exposing the account's EMP backend ("gridx" / "1k5")."""

    _attr_translation_key = "emp_backend"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = list(_EMP_BACKEND_OPTIONS)
    _attr_icon = "mdi:server-outline"

    def __init__(
        self,
        coordinator: Any,
        system_id: str,
        system_name: str,
        emp_type: str | None,
    ) -> None:
        super().__init__(coordinator, system_id, system_name, "emp_backend")
        key = (emp_type or "").lower()
        self._emp_type = key if key in _EMP_BACKEND_OPTIONS else "unknown"

    @property
    def native_value(self) -> str:
        return self._emp_type


# ENUM option keys for the authoritative §14a-EnWG enrolment sensor. The SDK
# returns the raw slug (`"module-1"` observed, `"module-3"` hypothesis) with a
# hyphen; hassfest's translation-key pattern [a-z0-9-_]+ accepts both, but HA
# ENUM options conventionally use underscores, and we keep the mapping tight.
