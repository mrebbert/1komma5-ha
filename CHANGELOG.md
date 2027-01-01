# Changelog

All notable changes to this project will be documented in this file.
The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

## [0.1.92] - 2027-01-02

### Changed
- **Subscription data comes from the current 1KOMMA5° API endpoint.** The integration now requires onekommafive 1.10.0, which reads the customer's subscriptions from the v4 endpoint. Sensors and attributes stay the same.

## [0.1.91] - 2026-12-26

### Changed
- **"Vehicle plugged in" exists only for wallboxes that report a cable state.** Some wallboxes send none, so their sensor would stay unknown for good. A wallbox that starts reporting later gets the sensor without a reload. A sensor that already exists stays.

## [0.1.90] - 2026-12-19

### Added
- **Vehicle plugged in** (binary sensor per wallbox, device class plug). On while the API reports `PLUGGED_IN` for the wallbox; the raw value is an attribute.

### Fixed
- **The vehicle's own SoC and the session support flag were missing.** The vehicle list does not carry them. The integration now reads each vehicle's detail profile once at setup and then hourly. The charging-session sensors and the wallbox SoC sensor take their values from it.

### Changed
- **Requires `onekommafive` 1.9.0 or newer** (was 1.8.2).
- **Vehicle battery level and wallbox vehicle state of charge** use the SoC of the running session first and the last SoC the vehicle's gateway reported otherwise.
- **Diagnostics download:** each vehicle lists `detail_profile_loaded`, and its values come from the detail profile when it was fetched.

## [0.1.89] - 2026-12-19

### Fixed
- **Service `get_charging_sessions_for_month` rejected `YYYY-MM`.** The API wants a full date, and the library did not convert the month. The new library version does.
- **Charging-session sensors stayed missing when the API response left out the support flag.** A gateway id that starts with `SMARTCAR:` now counts as support in that case. A flag set to `false` still wins.

### Added
- **Vehicle details in the diagnostics download:** the support flag, whether the session sensors are enabled, the data source, the gateway kind, the vehicle's own SoC, and whether a wallbox lists the vehicle as assigned.

### Changed
- **Requires `onekommafive` 1.8.2 or newer** (was 1.8.1).

## [0.1.88] - 2026-12-19

### Added
- **Charging-session sensors per vehicle** for vehicles whose gateway records sessions (SMARTCAR, for example Tesla accounts): charging power, session energy, vehicle battery level, plug state, charging state, power source and estimated reach time. Vehicles on GridX get none.
- **Monthly charging totals per vehicle:** energy charged and charging cost for the current month. The cost sensor uses the currency the 1KOMMA5° API reports.
- **Service `onekommafive.get_charging_sessions_for_month`.** Returns a vehicle's completed sessions for one month with energy, cost, the split by PV, grid and battery, and data-quality notes.

### Changed
- **Vehicle state of charge per wallbox** falls back on the vehicle's own SoC from its gateway when the wallbox reports none. Accounts with an Enphase wallbox and a Tesla (issue #91) get a value this way.
- **Requires `onekommafive` 1.8.1 or newer** (was 1.6.2). The library now reads the active features and the price guarantee from the routes the 1KOMMA5° app uses, and it covers the charging sessions. Home Assistant installs it on the next restart.
- **Example dashboard.** The vehicle block in `dashboard/dashboard-showcase.yaml` used outdated entity names, so the Smart-Charge settings never showed. It now uses the current names and the placeholders `EV_1_ID`, `EV_2_ID`, and so on.

## [0.1.87] - 2026-12-16

### Changed
- **Readable entity IDs for the per-device sensors.** The vehicle state of charge and the per-wallbox and per-heat-pump power sensors carried the API's internal ID in their entity ID. New entities now use the device name instead, for example `sensor.<system>_garage_power` or `sensor.<system>_wallbox_vehicle_soc`. Existing entities keep their ID, and unique IDs stay unchanged.

## [0.1.86] - 2026-12-16

### Added
- **Vehicle state of charge per wallbox** (`wallbox_<id>_vehicle_soc`). It shows the charge level that the wallbox reads from the plugged-in vehicle. It stays `unknown` when the 1KOMMA5° API reports no value for your wallbox.

## [0.1.85] - 2026-12-11

A fix for the macOS login program. The integration itself is unchanged.

### Fixed
- **macOS login program failed with `CERTIFICATE_VERIFY_FAILED`.** After the sign-in, the program could not verify the certificate of the 1KOMMA5° server on Macs without a python.org Python. It now uses the operating system's certificates.

### Changed
- The guide explains step by step how to allow the unsigned login program on macOS and Windows.

## [0.1.84] - 2026-12-11

A login program for Windows and macOS that fetches the refresh token without Python or a terminal. The integration itself is unchanged.

### Added
- **Login program for the refresh token, no Python needed.** Releases carry a double-click program for Windows and macOS. It opens the installed Chrome or Edge for the 1KOMMA5° sign-in (including the captcha), copies the refresh token to the clipboard and links to the integration page in Home Assistant. German and English. The programs are unsigned, so Windows and macOS ask for confirmation at the first start. The `onekommafive-login` command keeps working and stays the way for Linux. Steps: `docs/refresh-token-import.md`.

## [0.1.83] - 2026-12-09

Refresh-token login for new setups while the vendor's login page shows a captcha, new day-total sensors from the 1KOMMA5° API, per-device power on multi-wallbox and multi-heat-pump sites, SDK 1.6.2, a Plotly-based dashboard chart and readiness for the Home Assistant 2026.12 device-info change.

### Added
- **Refresh-token login in the config flow.** 1KOMMA5°'s login page now shows a Cloudflare Turnstile captcha, so password login no longer works for new setups, and a setup that restarts has to be re-authenticated with a token. The initial, reauth and reconfigure steps start with a menu: log in with password (kept, but blocked by the captcha) or log in with a refresh token (recommended). A person signs in once in a real browser with the SDK's `onekommafive-login` command and pastes the printed token into Home Assistant. A running setup keeps refreshing until Home Assistant restarts. Steps: `docs/refresh-token-import.md`. Home Assistant stores the token in the config entry, keeps no password, redacts the token in diagnostics and deletes its token cache file when the integration is removed.
- **Today's electricity cost and feed-in revenue as computed by the 1KOMMA5° API.** Two new sensors, `electricity_cost_today_vendor` (gross incl. grid costs and VAT) and `feed_in_revenue_today_vendor`, read the day totals from the price response, so they cost no extra API call. Both reset at local midnight and refresh hourly. Attributes carry the other variants the API reports (without VAT, with VAT, with grid costs, with grid fees, incl. levies). Useful as a cross-check of the power-based `electricity_cost` sensor.
- **Live power per wallbox and per heat pump on sites with more than one.** `wallbox_<id>_power` sits on each wallbox sub-device, `heat_pump_<id>_power` on the heat-pump sub-device, named after the heat pump. Both read the per-device cards of the live overview, so they cost no extra API call. Sites with one wallbox or one heat pump get no new sensor, since the existing `ev_chargers_power` / `heat_pumps_power` already report that device.

### Changed
- **SDK pin bumped to `onekommafive>=1.6.2,<2`** (manifest + pyproject). The SDK follows the 1KOMMA5° API's December 2026 payload changes, including the new location of the grid-connection phase and per-phase current fields, and adds the public refresh-token login used above. No entity changes.
- **Dashboard: the 30-hour price-forecast chart uses the Plotly Graph Card (`custom:plotly-graph`) instead of `apexcharts-card`**, which was archived. Install "Plotly Graph Card" via HACS → Frontend; `apexcharts-card` is no longer needed. Bars are green / orange / red by thirds of the window's price range (cheapest third green) instead of fixed EUR thresholds, which coloured every bar red on all-in prices; a dotted line marks the current time and the title shows the current price.

### Fixed
- **No more DeviceInfo deprecation warnings on Home Assistant 2026.12.** Device info is now built in one call and passed to the device registry via `as_dict()` where available, instead of setting or unpacking keys. The old form stops working in Home Assistant 2027.12. Older Home Assistant versions keep working unchanged.
- **Release ZIP carries `hacs.json` at the top level** for the Home Assistant Marketplace, which reads it from the attached archive.

## [0.1.82] - 2026-11-26

The charging-mode select offers the modes the 1KOMMA5° API lists for your site.

### Changed
- **Charging modes come from the API.** The select reads the site's list of offered modes instead of a fixed list of three. Sites in an early registration stage, which offer `PROGRAM_CHARGE` instead of `SMART_CHARGE`, now show that mode and keep working. A mode the integration does not know yet stays selectable while it is active. If the list cannot be fetched, the select falls back to Smart, Quick and Solar Charge. Thanks to the author of discussion #83.
- **SDK pin bumped to `onekommafive>=1.5.0,<2`** (manifest + pyproject).

## [0.1.81] - 2026-11-18

Price sensors recover faster after a single failed fetch from the 1KOMMA5° API.

### Fixed
- **Price sensors stayed `unavailable` for up to an hour after a failed first fetch.** A coordinator without data now retries after 5 minutes instead of waiting for its regular interval; the regular interval resumes with the first successful fetch.
- **Tomorrow's prices could arrive an hour late.** From 12:00 UTC on, the price coordinator re-polls every 10 minutes until tomorrow's slots are present, then returns to the hourly cadence. A failed tomorrow fetch now logs its error at debug level.

## [0.1.80] - 2026-11-14 (armed)

Follows the SDK's switch of its default route to the vendor's BFF gateway `heartbeat-bff.1komma5grad.com`, the route the vendor's web app uses.

### Changed
- **Both `Client(...)` instances follow the SDK default.** SDK 1.4.0 routes through the BFF gateway by default, so the explicit `gateway="bff"` argument is gone. `ONEKOMMAFIVE_GATEWAY=direct` now reverts to the per-service hosts as documented; the explicit argument used to override it.
- **SDK pin bumped to `onekommafive>=1.4.0,<2`** (manifest + pyproject).

## [0.1.79] - 2026-11-15 (armed)

Follows the vendor's 2026-11 move of its web app to the single BFF gateway `heartbeat-bff.1komma5grad.com`. SDK 1.3.0 adds the opt-in route; this release picks it up for both the runtime and the config-flow validation client.

### Changed
- **API host routing is now the BFF gateway.** Both `Client(...)` instances pass `gateway="bff"`; the SDK rewrites `heartbeat.1komma5grad.com/api/vN/…` and `customer-identity.1komma5grad.com/api/vN/…` requests to `heartbeat-bff.1komma5grad.com/{heartbeat,customer-identity}/vN/…`. `ONEKOMMAFIVE_GATEWAY=direct` reverts to the per-service hosts without a code change if needed for triage.
- **SDK pin bumped to `onekommafive>=1.3.0,<2`** (manifest + pyproject).

## [0.1.78] - 2026-11-08 (armed)

Surfaces the new ``agreedTerms`` field that SDK 1.2.4 maps on customer subscriptions — the revision history of each contract's commercial terms, with the current revision marked by ``effective_until=None`` and any upcoming price change scheduled as a later revision.

### Added
- **New sensor `sensor.<sys>_next_subscription_price_change`.** Diagnostic timestamp on the system parent. State is the ISO-timestamp of the earliest future `effective_from` across all `ACTIVE` subscriptions, or `unknown` when no future revision exists. Attributes carry `subscription_type`, `next_price_amount_minor`/`next_price_currency`/`next_billing_frequency` for the upcoming revision and `current_price_amount_minor`/`current_price_currency` for the revision in force now.
- **`agreed_terms` projection on `sensor.<sys>_active_subscriptions`.** Each entry in the `contracts` attribute now carries an `agreed_terms` list with `revision`, `reason`, `price_amount_minor`, `price_currency`, `billing_frequency`, `renewal`, `notice_period_interval`/`notice_period_number`, `effective_from` and `effective_until`. Older backend responses return an empty list; the attribute mirrors that as `[]`.

### Changed
- **SDK pin bumped to `onekommafive>=1.2.4,<2`** (manifest + pyproject) for the `AgreedTerm` mapping.

## [0.1.77] - 2026-11-01 (armed)

Hotfix for a price-inflation regression introduced in v0.1.75 on Modul-1 sites that started receiving a §14a Modul-3 preview payload from the backend.

### Fixed
- **`sensor.<sys>_current_electricity_price` reads `prices_with_grid_costs_and_vat` directly again.** v0.1.75 composed the all-in price per-slot from `spot + fixed + enwg14a_grid_fee`, treating a non-empty `MarketPrices.enwg14a_grid_fee` as "Modul 3 live." Backend reality on Modul-1 sites: that dict is a flat Modul-3 preview that the vendor does **not** yet bill — the SDK's own `prices_with_grid_costs_and_vat` excludes it, matching the invoice. On an affected site v0.1.75 inflated the sensor by `enwg14a_grid_fee × (1 + VAT)` (`+0.085 €/kWh` for a 0.0717-net preview at VAT 0.19). The sensor now trusts the SDK dict verbatim; the composition stays only as a defensive fallback for empty-dict payloads.
- **`grid_cost_components.dynamic_markup` surfaces the billed scalar.** The breakdown attribute mirrored the per-slot preview in v0.1.75; it now reports `grid_cost_dynamic_markup` (the Scalar the vendor bills), and `grid_costs` reconciles against the SDK's net adder.

## [0.1.76] - 2026-10-29

Hotfix for a stale `device_class` on the §14a-Modul-3-grid-fee sensor that Home Assistant 2026.10 now rejects at setup.

### Fixed
- **`sensor.<sys>_enwg14a_grid_fee_current` no longer logs a config warning.** Dropped `device_class="monetary"` so HA 2026.10's new validator stops complaining about the `monetary` + `measurement` combination; the sensor keeps `state_class="measurement"` and `EUR/kWh` native unit, aligning with the sibling `current_electricity_price` sensor. No entity, `unique_id` or `entity_id` changes.

## [0.1.75] - 2026-10-29

Composable per-slot all-in prices so §14a Modul 3 (variable Netzentgelte HT/NT) feeds the price sensor, forecast, cheapest-window, cost accumulation and price-breakdown attributes correctly. Modul-1 sites are bit-identical to v0.1.74.

### Changed
- **Per-slot all-in composition in the price coordinator.** `all_in_prices` is now built as `(spot_with_vat + fixed_components_with_vat + per_slot_dynamic_with_vat)` with the dynamic component pulled from `MarketPrices.enwg14a_grid_fee` when populated (Modul 3) and falling back to the static scalar otherwise (Modul 1).
- **`dynamic_markup` attribute on `sensor.<sys>_current_electricity_price` tracks the active slot.** The grid-cost breakdown now reflects whatever HT/NT rate the active 15-min slot carries on Modul-3 sites.
- **Today's `average/lowest/highest_electricity_price` sensors now derive from the composed per-slot series** instead of the SDK scalars, matching the aggregation path tomorrow's sensors already use.

### Added
- **30 h forecast on `sensor.<sys>_enwg14a_grid_fee_current`.** `extra_state_attributes` now carries a `forecast` list of `{start, end, price, price_with_vat}` entries over the next 30 hours (Modul-3 sites only).
- **Tomorrow §14a-grid-fee series merged into `PriceData`.** `_fetch_today_and_tomorrow` merges tomorrow's `enwg14a_grid_fee` and `enwg14a_grid_fee_with_vat` alongside the spot price merge.

### Fixed
- **Cost accumulation on Modul-3 sites tracks HT/NT automatically** — `stable_electricity_price` reads the composed per-slot dict, and cost sensors multiply by `stable_price()` on every live tick.

## [0.1.74] - 2026-11-01 (armed)

Three focused improvements on top of v0.1.73: calendar hygiene after the skill-audit, defensive Recorder-error-handling, and a new automation blueprint for the EV departure time.

### Added
- **Blueprint `ev_departure_from_calendar.yaml`** — pushes the next relevant HA-calendar event into `time.<sys>_<ev>_ev_departure_time` twice daily (evening preplan + morning reconfirm). Dedicated-calendar or summary-keyword match mode, optional home-office suppression via exclude keyword, optional travel-time sensor override (waze/google/here), configurable fallback time for event-free days. One instance per vehicle.

### Changed
- `custom_components/onekommafive/calendar.py` cleanup after a two-skill audit (`python-quality-baseline` + `home-assistant-integration`): module and helper docstrings compressed to one line each (the DST-fall-back and slot-dominance background stays in release-notes/v0.1.73.md). Removed internal back-compat aliases `PROXY_CHEAP_SPEC_KEY` / `PROXY_EXPENSIVE_SPEC_KEY` (only ever existed inside the v0.1.73 development window). Dropped the unused `_LOGGER` module constant. Net: 52 fewer lines.
- Price-proxy summaries now localized in all seven HA locales (da, de, en, es, fi, nl, sv) via the standard HA translation framework instead of a hardcoded DE/EN dict. Users on da/es/fi/nl/sv see localized proxy summaries instead of the English fallback.

### Fixed
- AI-decisions calendar degrades gracefully when the Recorder lookup fails. A Recorder exception used to propagate out of `async_get_events` and drop the forward-looking proxy events as well; the method now catches, logs a WARNING with traceback, and returns an empty history — the proxy half of the window still renders.

## [0.1.73] - 2026-11-01 (armed)

New AI-decisions calendar entity plus a universal calendar-driven blueprint. Additive — no breaking changes.

### Added
- **`calendar.<sys>_ai_decisions_calendar`** — a Home Assistant calendar entity on the system parent device. Historical blocks come from the Recorder state history of the six `optimization_*` binary sensors; future blocks come from a price-derived proxy over the next 30 h (33/67 percentile classification). Lovelace calendar card, mobile app and `calendar.get_events` consume it natively.
- **Each `CalendarEvent` carries a stable `description` key** alongside the localized `summary` — `optimization_ev_grid_charge`, `optimization_battery_grid_charge`, …, `proxy_cheap`, `proxy_expensive`. Blueprints and automations match on `trigger.calendar_event.description` to stay language-independent.
- **New blueprint `ai_decision_calendar_trigger.yaml`** — universal trigger on the AI-decisions calendar. Pick one of the eight event classes, choose `start` or `end`, add an optional ±60 min offset, plug in any action.

### Behaviour notes
- Historical phases collapse to one event per contiguous 15-min run of the same winning decision. If multiple decision sensors are `on` concurrently (coordinator-refresh jitter), the decision with the most on-seconds in that slot wins.
- Historical blocks run up to the current UTC instant; price-proxy blocks start from it. No event spans the handover.
- The DST fall-back ambiguous local hour (one hour per year, Oktober) is deliberately skipped — HA's calendar is local-time only and cannot distinguish two instants that share a wall clock.
- Proxy blocks shorter than 30 min are dropped as noise.

### Changed
- `manifest.json` declares `recorder` in `after_dependencies` (needed for the historical-block lookup via `recorder.history.get_significant_states`).

## [0.1.72] - 2026-10-24

A new live §14a-Modul-3 grid-fee sensor plus a vendor-side rate-limit mitigation. Behaviour-only on existing entities; one new entity added.

### Added
- **`sensor.<sys>_enwg14a_grid_fee_current`** — live §14a-EnWG-Netzentgelt per kWh for the active 15-minute slot, exposed on the meter sub-device. Reads the new `MarketPrices.enwg14a_grid_fee` dict (SDK 1.2.1+). State is the net value in `€/kWh`; the VAT-inclusive counterpart lives on the `price_with_vat` attribute. Populated for **§14a Modul 3** sites (variable Netzentgelte HT/NT); stays unavailable on **Modul 1** sites (flat annual rebate — the annual value lives on `module1_grid_fee_reduction_annual`) because Modul 1 has no per-slot component. Non-§14a sites see the same unavailable state, so automations degrade cleanly.

### Changed
- Price coordinator skips the tomorrow-fetch before 12:00 UTC. The 1KOMMA5° `/charts/market-prices` endpoint is BigQuery-backed with a shared 100-second `JobService.query` quota per account; a tomorrow request before EPEX day-ahead publication (12:00 UTC) is guaranteed empty and only chips at that quota, raising the risk of 403 "Exceeded rate limits" when the hourly refresh lines up with Flutter-app traffic. Saves ~12 requests per day per instance. Today's fetch stays unconditional.
- SDK pin `onekommafive>=1.1.8,<2` → `>=1.2.3,<2` across `pyproject.toml` and `manifest.json`. v1.2.1 adds the per-slot §14a-Modul-3 grid-fee data (`MarketPrices.enwg14a_grid_fee`); v1.2.2 adds a transparent client-side retry-with-backoff for the vendor's 403 "Exceeded rate limits" / 429 responses, so the price-coordinator's own 12-UTC gate above combines with SDK-level resilience against the shared BigQuery `JobService.query` quota; v1.2.3 corrects the docstring on `MarketPrices.enwg14a_grid_fee` / `_with_vat` from "§14a Modul 1" to "§14a Modul 3" to match the actual payload semantics the integration consumes.

## [0.1.71] - 2026-10-23

Hotfix for a blocking-call warning on the System Information panel. Behaviour-only.

### Fixed
- **`system_health`** no longer blocks the event loop on `importlib.metadata`. The System Information panel used to call `helpers.sdk_version()` synchronously on every render, which traverses `site-packages` via `listdir` + `open` + `read_text`. Setup already resolves the SDK version in an executor; the panel now reads that cached value from `runtime_data` instead. The executor fallback kicks in only when no config entry has finished setup yet.

## [0.1.70] - 2026-10-24

Live-regression fix on the "cheapest hour now" binary sensor plus a label refinement on the energy-trader diagnostic. Behaviour-only, no new entities, services or configuration surfaces; no change to existing automations.

### Fixed
- **`binary_sensor.<sys>_cheapest_hour_now`** now bounds the comparison to the next 24h. The price coordinator fetches today + tomorrow (up to 30h), so a marginally cheaper slot on the next calendar day kept the sensor stuck at OFF the whole current day; a live install observed 730 state changes without a single ON. The sensor now ignores forecast slots whose start is ≥ `now + 24h`, matching the entity's docstring. `extra_state_attributes.cheapest_slot_start` reflects the same window.

### Changed
- **`binary_sensor.<sys>_energy_trader_active`** label sharpened to `Energiehandel (virtuelles Kraftwerk)` / `Energy trading (virtual power plant)`. The old `Energiehandel aktiv` / `Energy trading active` label read like a feature-flag counterpart to the `active_features` list, which caused confusion when it was ON while `active_features` did not list "Energiehandel". The flag reflects enrolment in 1KOMMA5°'s VPP (`SystemDetails.energy_trader_active`), a separate concept from the per-site optimisation features (Dynamic Tariff, Time-of-Use, Smart Charging). Entity ID and unique_id unchanged; only the display name changes.
- **Blueprint README gained one-click import badges.** Each of the nine automation blueprints now carries a `my.home-assistant.io` import badge that prefills HA's blueprint import dialog, matching the "ready-to-import" claim in the Dashboards & blueprints doc page. Manual URL-paste still works as fallback.
- **Platinum quality-scale now declared explicitly.** `manifest.json` carries `"quality_scale": "platinum"` and a new `quality_scale.yaml` documents the audit against all ~45 scorecard rules (Bronze → Platinum), with `exempt` entries for the three rules that don't apply (`docs-conditions`, `docs-triggers`, `discovery` / `discovery-update-info`). New doc pages `docs/troubleshooting.md` and `docs/removal.md` close the two remaining Gold-tier documentation checks. README and the MkDocs homepage carry a shields.io Platinum badge, since the HA frontend renders quality-scale badges only for core integrations.

## [0.1.69] - 2026-10-17

Authoritative §14a readout plus config-flow diagnostic refinement. One new diagnostic entity and two new attributes on the existing §14a sensors; no change to existing automations.

### Added
- **`sensor.<meter>_enwg14a_module`** — ENUM diagnostic on the meter sub-device. States: `none` / `module_1` / `module_3` / `unknown`. Backed by SDK v1.1.8's `SiteSystemInfo.enwg14a_module` from the dedicated `/api/v1/sites/{id}/system-info` endpoint. Separate from the existing heartbeat-window-based `module1_grid_fee_reduction_annual` and `module3_grid_fee_savings_annual` sensors.

### Changed
- Added `enwg14a_module_valid_from` attribute (ISO-8601 date) to both existing §14a sensors (Modul 1 reduction, Modul 3 savings) for traceability of the enrolment date. The Modul-3 sensor additionally gains the `variable_grid_fee_eur_per_kwh` attribute as the HT/NT counterpart to the already-mapped `comparison_grid_fee_eur_per_kwh`.
- Bumped the `onekommafive` SDK pin to `>=1.1.8,<2` (from `>=1.1.7,<2`). v1.1.8 adds `/api/v1/sites/{id}/system-info` (`SiteSystemInfo.enwg14a_module`) and the per-window `HeartbeatPriceWindow.variable_grid_fee_eur_per_kwh` field consumed above.
- Shorter config-flow failure WARNING line. v0.1.68 included the full response body in the WARNING, which turned out to be a ~68 KB Auth0 Universal Login HTML page when step 2 of the OAuth2/PKCE login rejects credentials. The line now reduces HTML bodies to their `<title>` plus the byte count (`Login failed: 1KOMMA5° Sign-in [HTML body suppressed, N bytes]`); non-HTML bodies above 300 chars are clipped with a `[truncated, N bytes total]` tag. Messages without the `<label>: <body>` shape pass through unchanged. See Issue #37 for the signal this refines.

## [0.1.68] - 2026-10-10

SDK pin bump plus a diagnostic log line for failed logins. No new entities, services or configuration surfaces; no change to existing automations.

### Changed
- Bumped the `onekommafive` SDK pin to `>=1.1.7,<2` (from `>=1.1.6,<2`). v1.1.7 adds `Notification.updated_at: str | None` — the ISO-8601 timestamp of the last read/dismissed state change on `/users/{uid}/notifications/latest`. Additive, `None` on notifications that have never changed state after creation. The new field flows through the `onekommafive_notification` bus event for anyone who wants to key on it.
- Config-flow login failures now emit a WARNING line with the SDK's error context (which OAuth2/PKCE step failed and the raw HTTP body or status). Users still see the generic `invalid_auth` or `cannot_connect` form; operators get the detail in `home-assistant.log` to tell "wrong credentials" apart from "account not in this Auth0 tenant" or "network error". No change for successful logins.

## [0.1.67] - 2026-10-10

Adds three Diagnostic Sensoren for the Vertragsübersicht — active contracts (PII-safe), add-on eligibility, and the EMP backend — plus a new §14a-Modul-3 grid-fee-savings sensor on the meter sub-device. Also bumps the SDK floor to the version carrying both endpoints. No change to existing automations.

### Added
- **`sensor.<sys>_active_subscriptions`** — number of `status == "ACTIVE"` contracts; `contracts` attribute carries each subscription's PII-safe fields (`type`, `status`, `start_date`, `end_date`, `signed_date`, notice period, `renewal`, `billing_frequency`, `price_eur`, `currency`, `payment_method`, `country_code`). The raw CRM record (`customer_id`, `site_id`, `electricity_contract_number`, `market_location_id`, `terms_and_conditions_url`, `raw`-Blob mit IBAN) stays out by whitelist. Diagnostic entity category.
- **`sensor.<sys>_subscription_eligibility`** — number of 1KOMMA5°Care add-ons the account qualifies for; attributes split into `eligible` (product types) and `ineligible` (`{type, reason}` with the CRM-provided reason verbatim). Reads SDK v1.1.4's `get_subscription_eligibility()`.
- **`sensor.<sys>_emp_backend`** — ENUM diagnostic sensor (`gridx` / `1k5` / `unknown`) exposing the account's EMP backend. Previously only visible in the diagnostics dump. Options stay lowercase to satisfy hassfest's translation-key pattern; translations map each key to its display label (`gridx` → "GridX", `1k5` → "1KOMMA5°").
- **`sensor.<meter>_module3_grid_fee_savings_annual`** — annual net savings from variable Netzentgelte (HT/NT per BK6-22-300), parented to the meter sub-device alongside the existing Modul-1 sensor. Reads `HeartbeatPriceWindow.module3_total_savings_eur` from the yearly window. Stays `unavailable` until the site opts into Modul 3. Attributes expose the flat reference tariff, the comparison vs. variable fee totals, the combined Modul-1-plus-Modul-3 savings, the derived gross estimate (`× 1.19`) and the basis string. Diagnostic category.

### Changed
- Bumped the `onekommafive` SDK pin to `>=1.1.6,<2` (from `>=1.1.3,<2`). v1.1.4 adds `System.get_subscription_eligibility()` — the endpoint behind the new `subscription_eligibility` sensor above. v1.1.5 adds `SystemDetails.external_partner_id` / `SiteDetails.external_partner_id` (additive, `None` for consumer-direct accounts). v1.1.6 adds five `HeartbeatPriceWindow` attributes for §14a-Modul-3 (variable Netzentgelte HT/NT per BK6-22-300): `comparison_grid_fee_eur_per_kwh`, `comparison_grid_fees_total_eur`, `variable_grid_fees_total_eur`, `module3_total_savings_eur`, `enwg14a_total_savings_eur` (all `None` until the site opts in).

### Internal (no user-visible change)
- Property-based tests (`hypothesis`) on three pure-logic helpers (`get_current_price`, `trapezoidal_delta_kwh`, `find_cheapest_window`), 100–200 random examples per property.
- Device- and entity-registry snapshot tests across four setup scenarios (GRIDX / 1K5 backend, with/without heat pump, with/without wallbox) pin the sub-device hierarchy at build time.
- Docstring-coverage gate via `interrogate` (pre-commit + CI, `--fail-under 85`, baseline 86.7 %).
- Mutation testing (`mutmut`) on `helpers.py` + `sensor_entities.py`, opt-in workflow on `main` pushes and manual dispatch; results surfaced as a job summary and 30-day artifact.
- Nightly matrix across `python {3.13, 3.14}` × `homeassistant {stable, beta}` catches core-level breaking changes before user issues; failures open a single `nightly-regression` issue.

## [0.1.66] - 2026-10-03

Adds a new §14a-Modul-1 meter sensor plus the usual internal hygiene: SDK pin bump, Ruff-line-length convergence to the Home-Assistant-core standard, and multi-EV dashboard documentation.

### Added
- **`sensor.<sys>_meter_module1_grid_fee_reduction_annual`** — annual net §14a-EnWG Modul 1 grid-fee reduction (EUR/year), parented on the meter sub-device. Reads `HeartbeatPriceWindow.module1_savings_per_year_eur` from the SDK's `get_heartbeat_prices` endpoint. Stays `unavailable` when the account carries no provisioning date (sites without iMSys + a controllable consumption device see no sensor value, which is semantically correct). Diagnostic category keeps it out of the main device card. Attributes: `provisioning_date` (ISO), `active_days`, `gross_estimate_eur_assumption` (`value × 1.19`, flagged as an assumption pending a second-grid-area data point), and `basis` naming the BNetzA BK6-22-300 regulation. The electricity-cost and feed-in-revenue sensors are deliberately left untouched: Modul 1 is an annual grid-fee rebate, not a per-kWh discount.
- **New `heartbeat_prices` coordinator** on a 1 h cadence, backing the sensor above. `onekommafive.refresh_now` accepts `coordinator: heartbeat_prices`; a `sensor.<sys>_diag_heartbeat_prices_update` timestamp joins the diagnostic-timestamp set.
- **Four more AI-optimization decision binaries** cover the remaining actionable decisions from the SDK enum: `binary_sensor.<sys>_optimization_battery_grid_discharge` (`BATTERY_DISCHARGE_TO_GRID`), `binary_sensor.<sys>_optimization_battery_no_charge` (`BATTERY_NO_CHARGE`), `binary_sensor.<sys>_optimization_battery_no_discharge` (`BATTERY_NO_DISCHARGE`), all parented on the inverter sub-device; plus `binary_sensor.<sys>_optimization_ev_grid_charge` (`EV_CHARGE_FROM_GRID`) on the wallbox sub-device. `HEATPUMP_AUTO` stays out as the no-op default. Automations trigger directly on the matching decision instead of parsing the enum text sensor.

### Changed
- Bumped the `onekommafive` SDK pin to `>=1.1.3,<2` (from `>=1.0.3,<2`). v1.1.1 sends `view=historic` with `System.get_optimizations` in preparation for the 1KOMMA5° endpoint enforcing the parameter; without it, once enforcement lands, the response would collapse to an empty `events` list without a warning. As of 2026-09-28 the endpoint still returns identical payloads with and without the parameter, so no existing install sees a regression; the bump is a proactive guardrail. v1.1.1 additionally introduces `System.get_live_optimizations()` for the currently running optimisation slot (not consumed by the integration yet). v1.1.2 adds four `module1_*` fields on `HeartbeatPriceWindow` (provisioning date, active days, per-year / total net savings), which v1.1.3 documents as the working hypothesis "§14a EnWG Modul 1 grid-fee reduction" (net figure; brutto ≈ 1.19 × net based on the first observed account).
- Ruff `line-length` lowered from 100 to 88 to match the Home Assistant core Ruff config. `ruff format` reformatted 54 files (193 lines rewrapped automatically) plus 41 manual cleanups (docstring trims, inline-comment relocations, factored-out f-strings). No entity or code-path behaviour changed.
- `.git-blame-ignore-revs` added with the two reformat SHAs so `git blame` continues to point at the substantive authors of each line. GitHub honours the file automatically; contributors enable it locally once with `git config blame.ignoreRevsFile .git-blame-ignore-revs` (documented in `CONTRIBUTING.md`).
- Example dashboards (`dashboard/dashboard.yaml`, `dashboard/dashboard-showcase.yaml`) now stack the Fahrzeug view as Wallbox-Assignment → Lademodus → Smart-Charge-Einstellungen, with per-EV conditional blocks so multi-vehicle setups show the currently-assigned EV's controls. Placeholders switch from the single `CAR_IDENTIFIER` to `EV_N_PREFIX` / `EV_N_SLUG`, one duplication per EV; the fahrzeug-view screenshot in `dashboard/README.md` is updated.

## [0.1.65] - 2026-09-26

Consolidates the v0.1.63-armed feature work with the SDK v1.0.2 async migration; the v0.1.63 tag was skipped so both stories ship together.

### Added
- **`select.<sys>_<wallbox>_assigned_vehicle`** — bind a vehicle profile to a wallbox from Home Assistant (feature request #24). Options are the site's vehicles; selecting flips the assignment via the SDK's async `EVCharger.assign_charger`. 1:1 exclusive per 1KOMMA5°'s model — the previously bound vehicle is released automatically. Single-vehicle sites see the entity but have nothing to switch.
- **Service `onekommafive.assign_ev_to_wallbox`** — id-addressed counterpart to the select entity for scripts. Schema: `wallbox_id`, `ev_id` (both required); returns `{success, previous_ev_id}`.
- **Automation blueprint `vehicle_at_wallbox.yaml`** — one automation per vehicle. Trigger = the vehicle's plug-in binary sensor; action = flip the wallbox select.
- Example dashboards (`dashboard.yaml`, `dashboard-showcase.yaml`) gain a *Wallbox → Fahrzeug* card in the EV view.
- Live coordinator surfaces the wallbox inventory with live `assigned_ev_id` at the 30-second cadence, so App→HA assignment changes reach HA within one tick instead of five minutes.

### Fixed
- `sensor.<sys>_optimization_event_count` counts logical 15-minute slots instead of API event objects. The `/heartbeat-ai/optimizations` endpoint aggregates consecutive same-decision slots into a single event, so counting objects silently under-reported the day's decision volume by up to a factor of four.
- `binary_sensor.<sys>_optimization_battery_grid_charge` and `binary_sensor.<sys>_heatpump_recommendation` stay `on` for the full aggregated slot span (uses SDK `end_time`; falls back to `to_time` on older payloads).

### Changed
- **Migrated to the async `onekommafive` SDK v1.0.2.** Every 1KOMMA5° API call now runs on Home Assistant's aiohttp loop; the previous `hass.async_add_executor_job` wraps around SDK calls are gone. The integration shares HA's global aiohttp session via `homeassistant.helpers.aiohttp_client.async_get_clientsession`, so a single connection pool serves both HA and the 1KOMMA5° API. No user-visible change to entities, services, or blueprints.
- All seven data coordinators, both service handlers (`refresh_now`, `get_heartbeat_metrics`, `assign_ev_to_wallbox`, `get_cheapest_window`, `get_most_expensive_window`), the four write-path platforms (switch, select, number, time), the diagnostics dump and the config-flow authentication path all run natively async against the new SDK.
- Setup now uses the SDK's first-class `get_price_guarantee(customer_id)` endpoint instead of iterating the subscriptions list; behaviour unchanged.
- SDK type annotations replace the previous `Any` placeholders on the SDK boundary. The `py.typed`-marked SDK gives mypy the full model surface; the integration's own dataclasses (`OneKomma5Data`, `LiveData`, `PriceData`, `SystemStatusData`, `OptimizationData`, `NotificationsData`, `EnergyTodayData`, `WeatherData`) now carry concrete SDK types.
- Bumped the `onekommafive` SDK pin to `>=1.0.3,<2` (from `>=0.5.0,<0.6`). v1.0.2 loosened the aiohttp constraint to `>=3.10,<4`, matching Home Assistant's own aiohttp 3.13.3 requirement; v1.0.3 is the current maintenance release picked up automatically at install time.
- `attributes.to` on `sensor.<sys>_optimization_last_decision` and on the `decisions[]` entries under `sensor.<sys>_optimization_event_count` now reflects the aggregated slot-span end. New `slot_count` attribute exposes how many 15-min slots the decision covers.
- Bus event `onekommafive_optimization_decision` gains `end` (aggregated span end) and `slot_count` fields alongside the existing `to` (first-slot end, kept for compatibility).

### Quality-scale hardening
- Combined test coverage lifted from 93 % to 95.4 % (292 tests, +25). CI `--cov-fail-under` gate raised from 90 to 95; helpers.py, system_health.py and diagnostics.py reach 100 %.
- `pyproject.toml [tool.mypy]` switches to `strict = true`. Eleven remaining strict errors resolved (typed generics, explicit `bool` / `float | None` casts on properties, HA-stub `# type: ignore[attr-defined]` markers for `WeatherEntityFeature` and switch `DOMAIN`).

### Refactor sweep
- HA best practice: named the wallbox-reload task (`onekommafive_reload_on_wallbox_change`) so HA 2024.5+ no longer warns; marked `active_features`, `details_flag` and `dynamic_pulse_price_guarantee` sensors as `EntityCategory.DIAGNOSTIC` (static contract flags, not live automation signals); made `_SystemEntry` a `frozen=True` dataclass.
- Clean code: `OneKomma5Data.named_coordinators()` is now the single source of truth for the seven coordinator labels (services and system-health drop their duplicate maps); `_null_safe` decorator centralises the `if data is None: return {}` guard across the diagnostics summarisers; dead `_redact_asset` wrapper and unused `ATTR_SYSTEM_ID` / `ATTR_SYSTEM_NAME` constants gone; five function-local imports in `__init__.py` and `ChargingMode` in select/number hoisted to module level; `_BaseSystemEntity` renamed to `SystemEntityBase` (public intra-package base).
- KISS: `QuarterHourUpdateMixin` and `_DescriptionValueSensor` type themselves under `TYPE_CHECKING` and drop four `# type: ignore[attr-defined]` markers; `OneKomma5PriceCoordinator._fetch` splits into `_fetch_today_and_tomorrow` (SDK round-trip) and `_price_statistics` (dict summary), shrinking the entry-point from 61 to 15 lines with identical behaviour.

## [0.1.63] - never tagged

The v0.1.63 armed work (wallbox → vehicle assignment, live-coordinator wallbox fetch, optimization slot-count fix) was consolidated into v0.1.65 and shipped there on 2026-09-26; see the [0.1.65] entry above.

## [0.1.61] - 2026-09-24

### Fixed
- `sensor.<sys>_optimization_last_decision` now surfaces the `BATTERY_DISCHARGE_TO_GRID` decision instead of degrading to `unknown` with a warning. The 1KOMMA5° API emits this decision when the battery discharges into the grid at high spot prices; first surfaced in issue #23. Added the value to `_KNOWN_DECISIONS` and to the sensor's ENUM `options`, translated in all seven locales.

## [0.1.60] - 2026-09-20

### Added
- **Diagnostics: `system.device_gateways[]` block.** Support requests can now read `type`, `installer_name` and `installation_date` per Heartbeat gateway from the diagnostics dump. IDs, serial numbers, GridX identifiers and user identifiers stay excluded from the payload by contract.

### Changed
- Bump the `onekommafive` SDK pin to `>=0.4.0,<0.5` (from `>=0.3.0,<0.4`). Upstream `0.4.0` migrates the `active-features` endpoint from v1 to v2 (response schema unchanged) and adds `System.get_device_gateways()` as a richer standalone gateway accessor. The new endpoint drives the additions above.

## [0.1.59] - 2026-09-13

### Fixed
- `sensor.<sys>_optimization_last_decision` no longer raises `ValueError: … not in the list of options provided` when the 1KOMMA5° Cloud ships a decision enum value the sensor's ENUM options list doesn't cover. Added `EV_CHARGE_FROM_GRID` (observed live 2026-09-11) to the list and hardened the value coercion so future new decisions coerce to `unknown` + a one-line warning instead of crashing HA's ENUM validation. Regression test pins the behaviour.
- Translated the `ev_charge_from_grid` state of `sensor.<sys>_optimization_last_decision` in all seven locales. Before this the state rendered as the raw lowercase enum. English shows "Charge EV from grid", German "E-Auto aus Netz laden", and the five remaining locales analogously.

### Changed
- Bump the `onekommafive` SDK pin to `>=0.3.0,<0.4` (from `>=0.2.3,<0.3`). Upstream `0.3.0` is a KISS-cleanup release: CLI dispatch via `argparse set_defaults(func=…)`, deduplicated CLI subcommand bodies, hoisted test fixtures and analytics helpers, tightened docstrings. No public API change (no new endpoint, no removed field, no signature change); the major-bump reflects the cut, not a break. Integration-side: no code change needed.

## [0.1.58] - 2026-09-14

### Added
- **Multi-wallbox support.** Sites with more than one physical wallbox now get one HA sub-device per wallbox, each with its own manufacturer / model / firmware. Vehicle profiles parent under the wallbox they are actually paired to (via `Wallbox.assigned_ev_id ↔ EVCharger.assigned_charger_id`), so HA's device view reads "Vehicle → Wallbox → System" for the natural relationship instead of collapsing every vehicle under the same wallbox.
- **Per-wallbox connectivity sensors.** New `binary_sensor.<sys>_wallbox_<id>_connected` per wallbox on multi-wallbox setups. Aggregate `wallbox_connected` (AND over all wallboxes) stays for the default "all wallboxes healthy" gate. Single-wallbox setups do not get the per-instance sensor (would be identical to the aggregate).

### Changed
- System-status coordinator no longer logs `Duplicate asset of type EV_CHARGER; keeping first, dropping subsequent` when more than one wallbox is present. Multi-wallbox is a legitimate case; the full asset list is now surfaced.
- Bump the `onekommafive` SDK pin to `>=0.2.3,<0.3` (from `>=0.2.0,<0.3`). Upstream `0.2.1` preserves the OAuth refresh token when Auth0's refresh response omits it (fixes an unlucky session-invalidation edge case that could force re-authentication). `0.2.2` narrows the SDK-CLI enrichment exception handler to `RequestError` only; `0.2.3` swaps a try/except in the enrichment path for `contextlib.suppress`. No integration-side code change.

### Compat
- Single-wallbox installs (historical default) keep the wallbox sub-device identifier `(onekommafive, <system_id>_wallbox)` and the translated `device.wallbox.name` label. Area assignments, dashboards and device_registry references stay intact. Unique IDs and entity IDs of vehicle-related entities are unchanged across single- and multi-wallbox installs; long-term statistics, automations and Energy-Dashboard configuration keep working.

## [0.1.57] - 2026-09-07

### Fixed
- Diagnostics: reading the installed SDK version no longer triggers a `Detected blocking call to open` warning in the HA log. The `importlib.metadata.version("onekommafive")` call previously ran inside the diagnostics async handler and read `.dist-info/METADATA` from disk. It now runs once at setup time in the executor (alongside the other cached setup-time reads) and diagnostics just surfaces the cached value.

### Added
- **Wallbox / EV control now works on non-GridX installs** (Enphase EVSE_IQ2 and other non-GridX wallboxes). The `onekommafive` SDK pin is raised to `>=0.2.0,<0.3`; upstream v0.2.0 migrates the wallbox and EV endpoints to the site-scoped v2 routes that work on both GridX and non-GridX backends. Previously the legacy system-scoped routes returned `error_code:30401 "DeviceGateway not found"` and no charging-mode / target-SoC / departure-time entities were created. Pair a vehicle profile to the wallbox in the 1KOMMA5° app and restart Home Assistant to pick them up.
- Diagnostics dump now includes the notifications coordinator alongside the other six (was silently missing).

### Changed
- Diagnostics: the `system.wallboxes[]` block drops the `gridx_hardware_id_present` flag. SDK 0.2.0 removed `Wallbox.gridx_hardware_id`, and every wallbox exposes a stable `Wallbox.id` under the new API, so a presence flag carried no signal. Pairing diagnostics rely on `assigned_ev_id_present` as before. The `emp_type_1k5_native_hint` triage flag stays as a safety net for edge cases where the site-scoped route still fails.
- EMS auto-mode switch is no longer created on `emp_type: "1K5"` installs; the underlying GridX EMS endpoint is unreachable on that backend, so the switch would be permanently unavailable. If your setup used to run on the GridX backend and later moved to 1K5, the leftover `switch.<sys>_ems_auto_mode` entity is removed from the registry the first time you reload. The Repair Issue `ems_settings_unavailable` is also skipped on these installs (and one stale copy from a previous GRIDX run gets cleared once).

## [0.1.56] - 2026-09-04

### Fixed
- **FoxESS installs (and any install exposing a separate `BATTERY` asset):** the four battery sensors (`battery_power`, `battery_soc`, `battery_charge_power_energy`, `battery_discharge_power_energy`) now sit under the dedicated `battery` sub-device instead of the inverter sub-device. v0.1.54 added the `battery` sub-device mapping but the entities themselves still carried the historical `device_key="inverter"`, so the battery sub-device stayed empty and never materialised. Sungrow / single-`HYBRID` installs are unchanged — no empty battery device grown when the cloud reports no separate `BATTERY` asset. Unique-ids and entity-ids stable.

## [0.1.55] - 2026-09-04

### Fixed
- Price coordinator no longer trips the intermittent `ApiClientForwardedException: Validation failed` (error_code 100006) from the market-prices endpoint. Upstream SDK 0.1.47 aligns the `from`/`to` timestamps to the resolution grid before the request; the v4 endpoint recently started rejecting `to=23:59:59Z` because it doesn't land on a 15-minute slot. Pin raised to `onekommafive>=0.1.47,<0.2`; no integration-side code change needed.

## [0.1.54] - 2026-09-07

### Added
- FoxESS installs now get proper sub-devices. The inverter surface now matches either the `HYBRID` asset (Sungrow etc.) **or** the `PV_SYSTEM` asset that FoxESS-and-friends emit, and a new `battery` sub-device is created for the `BATTERY` asset (with `device.battery.name` translations in all 8 locales). Sungrow / single-`HYBRID` installs unchanged.
- Diagnostics dump now includes a `system.wallboxes[]` section with `assigned_ev_id_present` and `gridx_hardware_id_present` flags per wallbox (no UUIDs leaked). Makes it possible to tell from a downloaded diagnostics file whether a vehicle profile is paired to the wallbox — the missing pairing is the most common reason the charging-mode / target-SoC / departure-time entities don't appear.

### Changed
- `DeviceInfo.via_device` (identifier tuple) is deprecated in HA 2026.7 and removed in HA 2027.8. All sub-device DeviceInfo objects now use `via_device_id` (device_registry id string) when running on HA ≥ 2026.7 and fall back to the tuple form on older HA. No behaviour change; unique-ids and entity-ids stable. Users on HA 2026.7+ see the `via_device` deprecation warnings for `onekommafive` disappear from their logs.
- Documentation: the README section on the EV charger / wallbox now spells out that the charging-mode / target-SoC / departure-time entities model the **vehicle profile** (SDK's `/v1/devices/evs` endpoint), not the wallbox hardware. Without a vehicle profile registered in the 1KOMMA5° app under *Settings → Vehicles* and paired to the wallbox, no per-vehicle controls are created — the wallbox device still appears with connectivity + aggregate `ev_chargers_power` / `ev_charger_cost` sensors.

## [0.1.53] - 2026-08-16

### Added
- `daily_savings` sensor now exposes `co2_saved_kg` as an attribute — lifetime CO2 avoided (kg) sourced from `system.get_impact_overview()` at setup.

### Changed
- Bump the `onekommafive` SDK pin to `>=0.1.46,<0.2` (from `>=0.1.45,<0.2`). Upstream 0.1.46 migrates the `sites/{id}/details` and `sites/{id}/status-and-assets` endpoints from v2 to v3; payloads are byte-identical (SHA-256 verified) and no model fields changed. Proactive future-proofing against a v2 retirement.
- Internal refactor sweep: setup-time SDK fetches share a `_safe_fetch(label, fn)` helper (was three copies of the try/except-log-None pattern); base coordinator gains an `_on_data(data)` post-fetch hook so Live/Price/Optimization/Notifications drop their duplicated `_async_update_data` overrides; EV entity constructors take the `ev` object directly instead of unpacking `id/manufacturer/model` at every call site (also drops two dead `_ev_charger` fields). Behavior unchanged; unique-ids and entity-ids stable; 226 tests pass.

## [0.1.52] - 2026-08-09

### Added
- **Notifications event bridge.** New bus event `onekommafive_notification` fires for each newly-observed 1KOMMA5° cloud notification (energy market thresholds, system health alerts, dynamic-pulse events, …). Payload is a flat dict with `system_id`, `notification_id`, `type`, `title`, `body` (both already localized to the account language), `locale`, `created_at`, and `meta` (e.g. `meta.price.value`). Enables automations that react to the same push notifications the 1KOMMA5° mobile app receives. Dedup state persists across HA restarts via `homeassistant.helpers.storage.Store` under `.storage/onekommafive.notifications.<entry_id>`; the first refresh after a fresh install primes silently (no replay of history).
- New diagnostic timestamp `sensor.<sys>_diag_notification_update` (`entity_category=diagnostic`) tracks the notifications coordinator's last successful refresh.
- `onekommafive.refresh_now` service now accepts `coordinator: notifications` (and `coordinator: all` includes it).
- **`sensor.<sys>_dynamic_pulse_price_guarantee`** — raw `price_guarantee_value` from a DYNAMIC_PULSE subscription (via SDK 0.1.44's `get_subscriptions`), exposed in `EUR/kWh`. Informational only — the guarantee is bound to 1KOMMA5°-side terms this integration doesn't model. Sensor is only created when a DP contract is present.
- **`onekommafive.get_heartbeat_metrics(window)` service** — on-demand fetch of aggregated Heartbeat metrics for one of `day` / `week` / `month` / `half_year` / `year` (via SDK 0.1.44's `get_heartbeat_prices`). Returns a flat dict with all ~22 populated fields: PV / grid kWh, tariffs, €-amounts, VAT, plus a couple of composite fields the caller can choose to ignore. Absent windows respond `{"window": ..., "available": false}` so callers can branch on it. Response order follows the SDK model — useful for sanity-checking cloud-side aggregates against locally-integrated Long-Term Statistics.

### Changed
- Bump the `onekommafive` SDK pin to `>=0.1.45,<0.2` (from `>=0.1.43,<0.2`). Upstream `0.1.44` adds `system.get_heartbeat_prices()` and `system.get_subscriptions(customer_id)`, both consumed by the two new surfaces above. Upstream `0.1.45` is a marginal dependency-metadata change (`PyJWT[cryptography]` extra split into direct `cryptography>=41` requirement) to silence pip's cryptography-mismatch warning; no API-surface change.
- Internal refactor sweep: `_resolve_config_entry` helper deduplicated across the four services that resolve a config entry, `dir(win)` reflection in the heartbeat-metrics handler replaced with `dataclasses.asdict()` (fail-loud instead of fail-silent on SDK method additions), dead `PriceData.current_price_with_grid_costs` and `PriceData.grid_prices` fields removed (zero readers repo-wide), tomorrow-window date math simplified from a 6-line `datetime.replace(...)` to `dt_util.start_of_local_day() + timedelta(days=1)`, `ApiError` and `issue_registry` late imports hoisted out of hot paths, docstring / comment bloat trimmed (net -90 lines across the coordinator + service + sensor files). Behavior unchanged; 224 tests still pass.
- Live power / weather / optimization sensors share a new `_DescriptionValueSensor` mixin instead of hand-rolling the same `native_value = description.value_fn(coord.data)` guard three times. `OneKomma5PriceSensor` and `OneKomma5EVSensor` stay bespoke — they carry real added behavior (breakdown attributes + quarter-hour update on the price side, `_get_ev()` indirection on the EV side).

## [0.1.51] - 2026-08-02

### Fixed
- `onekommafive.refresh_now` accepts `coordinator: energy`. The energy coordinator (added in v0.1.48 to back `sensor.<sys>_daily_savings`) was never registered in the service, so it could not be force-refreshed and `all` refreshed only five of the six coordinators. Selector, schema, service handler and the DE user-facing description are all in sync now.

### Changed
- Bump the `onekommafive` SDK pin to `>=0.1.43,<0.2` (from `>=0.1.23,<0.2`). Upstream `0.1.24` was a maintenance release (Auth0 login-state parsing hardened via regex, DRY refactors). `0.1.25` added `system.get_energy_savings(from_date, to_date)` — aggregated Heartbeat savings (€) over a date range. `0.1.30 → 0.1.43` added a large batch of read-only endpoints: `get_impact_overview` (CO2), `get_energy_trader` (trading status + savings), `get_heartbeat_ai_summary(resolution)`, `get_monthly_trading_savings`, `get_price_customizations` / `get_comparison_price` / `get_price_guarantee(customer_id)`, `get_wallboxes`, `get_smart_meter`, `get_site_details`, `get_self_sufficiency_events(start, end)`, `get_customer(customer_id)`, `get_notifications`, `get_notification_settings`, plus new fields on `HeartbeatAiSummary` (peak-price-avoided) and `SystemDetails` (customer info). The new endpoints are not yet surfaced as Home Assistant entities. Every existing entity keeps its `unique_id`, `entity_id` and translation key.
- Internal refactor across `entity.py` and `binary_sensor.py`: `apply_stable_entity_ids` helper now takes the platform domain string directly (call sites go from `f"{DOMAIN}.{{}}"` to `DOMAIN`); `OneKomma5DiagnosticSensor` hangs off the generic `_BaseSystemEntity` instead of duplicating `CoordinatorEntity` boilerplate; the four near-clone binary sensors (Optimization Battery/HeatPump decision, EnergyTrader/DynamicPulse details flags) collapse into two spec-driven classes (`OneKomma5OptimizationDecisionSensor`, `OneKomma5DetailsFlagSensor`); shared plumbing of the today/tomorrow cheapest-window sensors extracted into `_ChargingWindowBase`. No unique_id or translation-key changes — existing entities keep their state, statistics and dashboards untouched. Net -66 lines across the two files.

## [0.1.50] - 2026-07-28

### Fixed
- **Fresh-install entity_ids are now stable** — every entity in the integration exposes `sensor.<system>_<code_suffix>` / `binary_sensor.<system>_<code_suffix>` / etc. on new installs regardless of Home Assistant's language and regardless of whether the entity is parented on the system parent or on a per-asset sub-device (inverter / heat_pump / meter / wallbox / vehicle). Before this fix HA composed sub-device entity_ids as `<device_slug>_<entity_slug>` from the translated device name, so a German fresh install landed on `binary_sensor.wechselrichter_verbunden` while an English install landed on `binary_sensor.inverter_connected` — the shipped `dashboard/dashboard.yaml` `SYSTEM_NAME` placeholder covered neither case. Achieved via a small `apply_stable_entity_ids` shim called from each platform's `async_setup_entry`; existing entity_ids in the registry are preserved (HA registry looks up by `unique_id` first). Fixes issue #8.

### Changed
- `dashboard/dashboard.yaml` and `dashboard/dashboard-showcase.yaml` now reference the stable English code suffixes (`_pv_power`, `_heat_pumps_power`, `_electricity_cost`, `_feed_in_revenue`, `_diag_live_update`, `_cheap_electricity`, …) instead of the previous DE-translated slugs. The `SYSTEM_NAME` placeholder alone is enough for any HA language on a fresh install. Upgrading users whose registry still carries pre-fix DE-translated entity_ids should either rename their entities under Settings → Devices & Services → 1KOMMA5° → Entities, or sed the code suffix back to whatever their registry actually holds — see `dashboard/README.md` for the migration note.

## [0.1.49] - 2026-07-19

### Changed
- Pin the `onekommafive` SDK to `>=0.1.23,<0.2`. Home Assistant installs the requirement automatically on every install, so an upper bound stops a breaking SDK release from shipping untested to all users. Raise the cap deliberately when adopting a new SDK minor.

### Fixed
- Hardening: every coordinator fetch is now wrapped in a 30 s timeout (`OneKomma5BaseCoordinator._fetch_timeout_seconds`). Previously a hung SDK HTTP call could pin a coordinator (and an executor thread) indefinitely, since `DataUpdateCoordinator` imposes no timeout of its own. A timeout now surfaces as a normal failed update — the entity goes unavailable and the next interval retries.

## [0.1.48] - 2026-07-12

### Added
- `sensor.<sys>_daily_savings` — today's cloud-computed energy savings (€), read from the previously-unused `get_energy_today()` endpoint (`EnergyData.savings_eur`). Daily running total that resets at local midnight (`state_class=total`, `last_reset` = start of local day), so Long-Term Statistics records one cycle per day. New `OneKomma5EnergyCoordinator` (15-min interval) backs it, with a matching `diag_energy_update` diagnostic timestamp. Currency follows the resolved account currency.
- `sensor.<sys>_ev_battery_capacity` — the vehicle's nominal battery capacity (kWh), from the EV profile's `capacity_wh`.
- `sensor.<sys>_ev_scheduled_departure_soc` — the departure schedule's target SoC (%), distinct from the manual `ev_target_soc`. Read-only.
- Grid-cost breakdown attributes on `sensor.<sys>_current_electricity_price`: `spot_price`, `grid_costs`, `grid_cost_components`, `vat_rate`, `uses_fallback_grid_costs`. Decomposes the all-in price as `(spot + net grid costs) × (1 + vat)` — components are net (ex-VAT); the SDK's VAT-inclusive `grid_costs_total` is intentionally not surfaced.
- Translations for all new entities across all seven shipped locales.

## [0.1.47] - 2026-07-05

### Added
- Configurable duration on `sensor.<sys>_cheapest_charging_window_today` — options-flow dropdown, 15-240 min in 15-min steps, default 60. Existing lock-in semantic preserved at the chosen duration.
- `sensor.<sys>_cheapest_charging_window_tomorrow` — twin of the today-sensor for tomorrow's forecast slots. Same duration option. `unknown` until tomorrow's prices arrive (~13:00 CET).
- `onekommafive.refresh_now` service — schema `coordinator: live | price | optimization | weather | system_status | all` (default `live`), optional `config_entry_id`. Returns `{"refreshed": [...], "failed": [...]}`.
- Bus events `onekommafive_negative_price_started` / `_ended` on positive↔negative edges of the active 15-min slot. Payload: `system_id`, `price`, `negative_price_slots_remaining`. Granularity = coordinator refresh interval (1 h by default).
- Three `SystemDetails`-backed entities: `binary_sensor.<sys>_energy_trader_active`, `binary_sensor.<sys>_dynamic_pulse_compatible`, `sensor.<sys>_system_age_days` (diagnostic, unit `d`).
- Three blueprints: `notify_negative_prices_tomorrow.yaml`, `notify_negative_price_started.yaml`, `ev_charge_on_pv_surplus.yaml`.
- `dashboard/dashboard-showcase.yaml` — six-view showcase variant exercising the full integration surface. Original `dashboard.yaml` stays as the compact layout.
- Translations for all new entities and options-flow fields across all seven shipped locales.

### Fixed
- Per-asset connectivity binaries no longer duplicate the asset noun ("Wechselrichter Wechselrichter verbunden" → "Wechselrichter Verbunden"). Translations on `inverter_connected` / `heat_pump_connected` / `meter_connected` / `wallbox_connected` reduced to the past-participle word in all seven locales. `site_connected` unchanged. `entity_id` / `unique_id` unchanged.

## [0.1.46] - 2026-06-28

### Changed
- The EV (vehicle) sub-device now follows the same naming convention as the asset sub-devices shipped in v0.1.44: a translated label ("Elektrofahrzeug" / "Vehicle") as the device name, with `manufacturer` and `model` carrying the actual vehicle make ("Volkswagen") and model ("Id.5") from the EV profile. Before this version the device was named after the specific car with `manufacturer="1KOMMA5°"` and `model="EV Charger"` — semantically wrong (the wallbox is the charger; 1KOMMA5° is the integration vendor, not the car maker) and inconsistent with the other sub-devices. `entity_id`s and `unique_id`s stay; long-term statistics, automations and Energy-Dashboard config are unaffected. **Existing installs** may need to disable + re-enable the integration once for the new naming to be picked up — a plain HA restart does not always re-merge the device registry.
- New `device.vehicle.name` translation key in all seven shipped locales (de/en/nl/es/da/sv/fi).

## [0.1.45] - 2026-06-27

### Added
- **Multi-currency support** — every monetary sensor (cost / per-consumer cost / feed-in revenue / electricity price) now picks its `unit_of_measurement` from the site's country code. Correct unit out of the box in DK (DKK), SE (SEK) and AU (AUD); EUR continues to be the default for the four eurozone markets and unknown countries. Existing installs see no change to their unit.
- **Per-feature binary sensors** — three new Booleans (`dynamic_tariff_active`, `time_of_use_active`, `smart_charging_active`) reflect the cloud's customer-feature flags. Lets automations gate on `condition: state binary_sensor.X is on` instead of parsing the `aktive_funktionen` attribute list. The counter sensor stays for backward compatibility.
- **EMS-unavailable Repair Issue** — when `get_ems_settings()` fails for several refreshes in a row (most commonly: install has no DeviceGateway / no HEMS box), HA registers a Repair Issue in Settings → Repairs explaining the cause. Auto-resolves the moment EMS data returns.
- **System Health page** — Settings → System → Repairs → System Information now surfaces per-coordinator status, API reachability, SDK version, resolved currency and country code. Useful as the "paste this into bug reports" panel; strictly PII-safe (no customer_id, no addresses, no system_id).
- **Five new translation locales** — `nl`, `es`, `da`, `sv`, `fi`. Together with the existing German + English files, every 1KOMMA5° market is now covered (English doubles for Australia). Community native-speaker PRs welcome.

### Changed
- `switch.<system>_ems_automatikmodus` moved to `entity_category=DIAGNOSTIC` so it sits in the device card's collapsible diagnostic section instead of the main controls. The toggle appears to be cosmetic on the cloud side (the official 1KOMMA5° app doesn't expose it and the API write seems no-op), so it stops competing for attention with the controls that actually do something. `entity_id`, `unique_id` and existing automations referring to it stay untouched.
- `sensor.<system>_letzte_optimierungsentscheidung` is now an enum sensor with locale-aware state labels — e.g. "Batterie aus Netz laden" (DE) / "Charge battery from grid" (EN) instead of the raw SDK enum string. State values automations match on are lowercase (e.g. `battery_charge_from_grid`); update your automations if you previously matched on the uppercase form.
- Entities for asset types that the cloud doesn't report on a given install (e.g. heat-pump entities on a setup without a heat pump) are now registered with `entity_registry_enabled_default=False`. They still exist in the registry so adding hardware later preserves history; re-enable them manually under Settings → Devices & Services → 1KOMMA5° → Entities if you want them visible without an asset.

## [0.1.44] - 2026-06-27

### Changed
- The single `1k5` device now splits into one parent device plus per-asset sub-devices (inverter, heat pump, meter, wallbox). Each sub-device carries its real `manufacturer`, `model` and `firmware` from the 1KOMMA5° cloud (PII-safe fields only). Long-term statistics, automations, dashboards and Energy-Dashboard config all keep working: entity `unique_id`s are unchanged, so existing `entity_id`s stay too. New installs will see sub-device names in `entity_id` slugs.
- New diagnostic sensors `letztes_wetter_update` / `letztes_konnektivitäts_update` cover the previously un-tracked weather and connectivity coordinators (5 update timestamps total).
- The system device now exposes `configuration_url = https://app.1komma5grad.com`; HA shows a "Visit device" link to the 1KOMMA5° portal.

## [0.1.43] - 2026-06-26

### Fixed
- `weather.<system>` (and the `condition` shown by HA) reported the wrong sky state — typically stuck on `clear-night` during the day. The entity always returned the first forecast slot, which is the midnight UTC bucket because the API delivers slots ordered from the start of the current day. The active 3-hour bucket (`period_start ≤ now`) is now selected instead, so `condition`, `native_temperature` and `native_wind_speed` reflect the current slot.

## [0.1.42] - 2026-06-25

### Fixed
- `cheapest_charging_window_today` flickered to the next 15-min slot at every quarter-hour boundary — on flat-price days the state moved forward by 15 minutes every 15 minutes, which made it useless as an automation trigger. The sensor now **locks in** the chosen window: once selected, it stays as state until its end has passed (or the day rolls over). After expiry the next-cheapest window of the remaining day is locked in; once less than 60 min remain today, state is `unknown` until midnight.

### Changed
- `cheapest_charging_window_today` is now restored across HA restarts via `RestoreSensor`. A previously-chosen window survives a restart as long as its end is still in the future and its start is still today.

## [0.1.41] - 2026-06-25

### Added
- New sensor `cheapest_charging_window_today` (timestamp + window attributes). State = start of the cheapest 60-minute window that still ends today (HA local time). Attributes: `start`, `end`, `average_price`, `duration_minutes`, `slot_count`. Re-evaluates at every quarter-hour boundary as the day shrinks. Drop straight into a "Charge at" automation trigger — no `get_cheapest_window` service call needed for the common case.

### Changed
- README installation section simplified — integration is now in the HACS default store, so the custom-repository workflow is no longer documented.
- Internal refactor — pure cleanup, no user-visible change: collapsed boilerplate across `entity.py`, `coordinator.py`, `binary_sensor.py` and the diagnostic-sensor wiring (-121 LOC). Five identical entity bases now share one generic; four asset-connectivity binary sensors are one parameterised class; coordinators are configured via class vars instead of duplicated `__init__` calls.

## [0.1.40] - 2026-06-04

### Added
- New blueprint `notify_connectivity_lost.yaml` — fires a notification when one of the v0.1.38 connectivity sensors (site, inverter, heat pump, meter, wallbox) stays OFF for a configurable debounce duration (default 5 min). Picker is filtered to `device_class=connectivity` from this integration; default message templates the friendly entity name so a single blueprint serves all five sensors.
- README **Energy Dashboard setup** section mapping every supported HA Energy Dashboard slot (grid import/export, solar, battery in/out, individual devices) to the friendly name + underlying translation_key, plus grid-pricing and feed-in-revenue sensor wiring.

### Changed
- Reordered the top-level README so installation and configuration come before the entity reference. Old order had a ~300-line "Features" section ahead of the install instructions, which buried both setup steps and the dashboard/blueprint links. New order: Disclaimer → Installation → Configuration → Energy Dashboard setup → Example Dashboard → Blueprints → Entities → Services & Events → Requirements / Tech / Development / Credits. The "Features" H2 was renamed to "Entities", and the services + bus event were lifted to their own "Services & Events" H2. No content was removed or shortened.
- Bumped `onekommafive` dependency to `>=0.1.22`. No new endpoints or fields consumed; the upstream release only adds an optional CLI token cache that this integration does not use. Pin reflects the current latest tested SDK version for clarity.

## [0.1.39] - 2026-06-04

### Changed
- Bundled the hDPI variant of the brand icon (`brand/icon@2x.png`, 512×512 RGBA) next to the existing `icon.png`. Home Assistant's brands proxy (HA ≥ 2026.3) serves both via `/api/brands/integration/onekommafive/`, replacing the grey "Icon not available" placeholder in HACS' list and integration views.
- README image references switched to absolute URLs so the corner logo and the License badge render correctly in HACS' README panel — the previous relative `<img src="custom_components/…">` was stripped by HACS' HTML sanitiser, and the relative License link target broke the entire `[![]()](…)` element under the same sanitiser.

### Removed
- `brand-prep/` working directory. `home-assistant/brands` no longer accepts PRs for custom integrations (2026-02-24 announcement); the directory was a staging area for that workflow and is now obsolete.

## [0.1.38] - 2026-05-19

### Added
- **Site connectivity** binary sensor (`site_connected`, `device_class=connectivity`) reflecting whether the 1KOMMA5° cloud sees the system as `CONNECTED`. Pairs cleanly with HA's standard "device unavailable" notifications.
- **Per-asset-type connectivity** binary sensors (`inverter_connected`, `heat_pump_connected`, `meter_connected`, `wallbox_connected`, all `device_class=connectivity`). Each is registered only when an asset of that type is observed in the cloud's inventory — installs without e.g. a heat pump don't get a permanently unavailable sensor. AND-logic for multi-asset installs: a single disconnected device flips the sensor OFF. Attributes carry redacted per-asset detail (manufacturer / model / firmware / connection_status) — no serial numbers, no local IPs, no opaque IDs, no device names.
- **Active features** diagnostic sensor (`active_features`, `entity_category=diagnostic`) exposing the customer's enabled Heartbeat feature flags (`DYNAMIC_TARIFF`, `TIME_OF_USE_OPTIMIZATION`, `SMART_CHARGING`, …). State is the count; the full list lives in the `features` attribute.
- Diagnostics download now includes a new `system` block with redacted `details` (emp_type, dynamic_pulse_compatible, energy_trader_active, electricity_contract_active, earliest_measurement, …) and `status_and_assets` (site_status, asset_count, per-asset manufacturer/model/firmware/connection_status, active_features). Customer info, addresses, lat/lon, gateway gridx start codes, gateway/asset serial numbers, asset network IPs and asset opaque IDs/names are explicitly redacted.

### Changed
- New `SystemStatusCoordinator` (5-minute interval) drives the connectivity sensors. Combines `system.get_status_and_assets()` and `system.get_active_features(customer_id)` in one refresh; failure of the second call is silently swallowed (features fall back to `[]`) so a partial outage doesn't take the connectivity sensors offline.
- `system.get_details()` is fetched once at config-entry setup. Its `customer_id` is the only input required for the active-features endpoint; the rest is surfaced as redacted diagnostics. Failure is non-fatal: `customer_id=None` simply means the active-features list stays empty.

## [0.1.37] - 2026-05-18

### Changed
- Bumped `onekommafive` dependency to `>=0.1.21`. New release exposes three documented endpoints on the `System` client (`get_active_features`, `get_details`, `get_status_and_assets`) that this integration does not yet consume — kept on the backlog for a future feature release.

## [0.1.36] - 2026-05-16

### Added
- **AI: Heat pump recommendation** binary sensor (`optimization_heat_pump_recommended`) — ON when the Heartbeat AI's currently active HEATPUMP decision is `HEATPUMP_RECOMMEND_ON`. Symmetric to the existing `optimization_battery_grid_charge` sensor; lets users automate the heat pump on AI-curated cheap slots without subscribing to the bus event. Off when the active HEATPUMP decision is `HEATPUMP_AUTO` or when no HEATPUMP event covers the current slot.
- **Diagnostics download** — Home Assistant's standard `diagnostics` platform is now wired up. Settings → Devices & Services → 1KOMMA5° → ⋮ → Download diagnostics produces a JSON dump useful for issue triage: redacted entry data (no username, password, system_id, unique_id), per-coordinator state snapshot (last_update_success, last_exception, update interval, summary of cached data), and the installed `onekommafive` SDK version. Three Tier-2 tests guard the redaction contract and JSON-serialisability.

## [0.1.35] - 2026-05-11

### Added
- **Per-consumer cost sensors** — four new sensors (`Stromkosten Wärmepumpe`, `Stromkosten Wallbox`, `Stromkosten Haushalt`, `Stromkosten Klimaanlage`) that allocate the grid-import cost proportionally to each consumer's share of total consumption (`consumer_power / consumption_power × grid_consumption_power × stable_price`). The four values sum to the existing `electricity_cost` sensor at every sample (invariant verified by a Tier-2 test). When PV/battery cover all consumption the grid bill is zero — all four sensors stop accumulating. Note: the API mocks `acs_power` even for users without an AC unit, so `Stromkosten Klimaanlage` may be non-zero in those setups (same quirk as the existing `acs_energy` sensor).
- **Automation blueprints** — three ready-to-import blueprints in `blueprints/automation/onekommafive/`:
  - `cheapest_window.yaml`: schedule a switch / `input_boolean` for the cheapest contiguous N-minute window in the price forecast (dishwasher, washing machine, EV manual run). Wraps the `onekommafive.get_cheapest_window` service.
  - `follow_cheap_electricity.yaml`: mirror a switch's state to `binary_sensor.…_cheap_electricity` with optional time-of-day window — opportunistic loads like a hot-water booster or pool pump.
  - `notify_grid_charge.yaml`: send a notification whenever the Heartbeat AI flips `binary_sensor.…_optimization_battery_grid_charge` to ON.
- **Weather forecast** — exposes `system.get_weather()`. The integration adds a `weather` entity backed by the location 1KOMMA5° already knows about, supporting the standard HA weather card and the `weather.get_forecasts` service (hourly, ~48 h horizon in 3-hour buckets). Two extra sensors `Sunshine today` / `Sunshine tomorrow` (minutes) cover the PV-relevant data the WeatherEntity schema can't carry — useful for "only run the dishwasher if there's enough sun today" automations. New 1-hour weather coordinator; failures are non-fatal and retried on the next interval.
- `CONTRIBUTING.md` covering local setup (venv, pre-commit, pytest), PR workflow, scope, translation guidelines and release process. Linked from the README development section.
- **Tier-2 integration tests** under `tests/integration/` using `pytest-homeassistant-custom-component`. New `[test-integration]` extras group in `pyproject.toml`; new `integration-tests` CI job runs them on every push/PR alongside the existing helper tests. The Tier-1 helper suite stays the day-to-day fast feedback loop. Coverage so far (27 tests):
  - **Config flow**: single-system success, multi-system picker, invalid auth, cannot connect
  - **Reauth flow**: success path, invalid credentials, system gone from account
  - **Reconfigure flow**: success path, cannot-connect error
  - **Coordinators**: EMS gateway missing falls back to `ems_settings=None`; price and optimization first refresh failures do not block setup
  - **Services**: `get_cheapest_window` finds minimum-average window, `get_most_expensive_window` finds maximum, "no integration configured" raises clear error, voluptuous rejects sub-15-minute durations
  - **Optimization bus events**: first refresh fires exactly one event for the latest decision; subsequent refreshes fire only events strictly newer than the last fired; idempotent on identical data
  - **Cost sensor**: accumulates trapezoidally with positive prices, decreases with negative prices, stays at zero when no stable price is available
  - **Options flow**: form pre-fills the current feed-in tariff, persists a new value, rejects values outside the [0.0, 0.5] range
  - **Stable price sensor**: holds the last valid price across an empty API payload — guards the cost-sensor multiplier
  - **Charging-mode select**: lowercase HA option `smart_charge` converts correctly to `ChargingMode.SMART_CHARGE` before the API call
  - **Weather entity & sunshine sensors**: the WeatherEntity reports the current 3-hour slot's mapped condition; `weather.get_forecasts` returns one entry per slot; the two sunshine sensors register with the expected per-day minute values
- `.github/PULL_REQUEST_TEMPLATE.md` — pre-fills new PRs with summary / type / how-tested / checklist sections.
- `.github/SECURITY.md` — vulnerability-reporting policy via GitHub Security Advisories; clarifies in-scope vs upstream-HA / upstream-1KOMMA5° issues.
- `.github/CODE_OF_CONDUCT.md` — adopts Contributor Covenant 2.1 by reference, with reporting channels matching the security policy.

### Changed
- Dashboard example expanded with monthly bar charts (grid import/export and consumption-per-device), a 24 h power-flow line chart, and a Tag/Woche/Monat/Jahr time-range switcher for the cost & feed-in chart. Two new badges (`Günstiger Strom`, `Aktueller Strompreis`) added to the Netz view header.
- Dashboard now requires the `button-card` HACS custom card and an `input_select.stromkosten_zeitspanne` helper (`Täglich` / `Wöchentlich` / `Monatlich` / `Jährlich`) for the new cost-time-range switcher. Both prerequisites are documented in `dashboard/README.md`.
- Dashboard screenshots optimised with `pngquant` (~60 % smaller, no perceptible quality loss).
- `dashboard/README.md` translated to fully English prose; literal config strings stay German on purpose.
- Dashboard cost view now has a second `statistics-graph` below the existing cost/feed-in chart that breaks `Stromkosten` into its four per-consumer slices (heat pump / wallbox / household / AC). Reuses the existing day/week/month/year switcher — no new helper needed.

## [0.1.34] - 2026-05-08

### Added
- **AI: Battery grid charging** binary sensor (`optimization_battery_grid_charge`) — ON when the Heartbeat AI's currently active BATTERY decision is `BATTERY_CHARGE_FROM_GRID`. AI-curated alternative to the simple price-vs-daily-average heuristic of `cheap_electricity` — fires when the HEMS has decided "now is the right grid-buy moment to bridge upcoming high-price periods", taking the full forecast and battery state into account.
- New pure helper `active_optimization_event(events, asset, now)` (with 6 unit tests) for finding the slot that is currently active for a given asset.

### Changed
- Bumped `onekommafive` dependency to `>=0.1.20` (internal refactor of authenticated HTTP calls; CLI cleanups; no public API change).

### Tooling
- New **CodeQL** workflow (`.github/workflows/codeql.yml`) — security and code-quality scan on push, PR, and weekly cron.
- New **lint** job in `test.yml` running ruff via `pre-commit/action`.
- `pre-commit` config (`.pre-commit-config.yaml`) and `ruff` settings in `pyproject.toml`.
- Repo-wide one-time ruff format pass; `datetime.timezone.utc` migrated to `datetime.UTC`.
- Resolved CodeQL findings: unused module-level `_LOGGER`s in `services.py` and `switch.py` removed; the empty `except` in `OneKomma5StablePriceSensor` now logs at debug instead of silently swallowing.

## [0.1.33] - 2026-05-05

### Added
- HA bus event `onekommafive_optimization_decision` is fired whenever a new optimization decision is observed. The event payload includes `system_id`, `asset`, `decision`, `from`, `to`, `market_price`, `market_price_currency` and `state_of_charge`. The first refresh after a Home Assistant restart fires one event for the most recent decision (so the wiring is immediately verifiable); the day's earlier decisions are not replayed.

### Tooling
- Debug log lines around the event-firing path so you can verify behaviour from the HA log without subscribing on the event bus first.

## [0.1.32] - 2026-04-26

### Added
- **Re-authentication flow**: when 1KOMMA5° credentials become invalid, HA automatically shows a "Re-authentication required" notification — enter new credentials in place without losing sensor history
- **Reconfigure flow**: proactive credential updates via Settings → Devices & Services → 1KOMMA5° → Reconfigure
- **Service `onekommafive.get_cheapest_window`**: find the cheapest contiguous N-minute window in the price forecast — returns start/end timestamps and average price for use in automations (dishwasher, washing machine, EV, heat pump scheduling)
- **Service `onekommafive.get_most_expensive_window`**: find the most expensive contiguous N-minute window — useful for load shedding automations
- **Negative Price Slots Tomorrow** sensor: count of 15-min slots tomorrow with negative price (available after ~13:00 CET)
- **Cheapest Hour Now** binary sensor: ON when the current 15-min slot is the cheapest in the next ~30h of forecast

### Changed
- Bumped minimum Home Assistant version to **2024.10** (required for `_get_reauth_entry`, `_get_reconfigure_entry`, and `data_updates` helper)
- **Cheap Electricity** binary sensor: now updates dynamically every 15 minutes (was previously only updated on coordinator refresh)
- **Refactor**: pure helper functions extracted into `helpers.py` (price slot lookup, forecast building, optimization aggregation, cheapest/most-expensive-window search, trapezoidal integration)
- **Refactor**: introduced `OneKomma5AccumulatingSensor` base class shared by Energy / Cost / Feed-in Revenue sensors
- **Refactor**: introduced `OneKomma5BaseCoordinator[T]` generic base shared by Live / Price / Optimization coordinators
- **Refactor**: introduced `QuarterHourUpdateMixin` and `system_device_info` helper to remove duplication across price sensors and binary sensors
- **Refactor**: split `sensor.py` into `sensor.py` (setup + descriptions tuples), `sensor_descriptions.py` (dataclass descriptions) and `sensor_entities.py` (entity classes)
- **Refactor**: consolidated reauth and reconfigure flows into a shared form handler

### Fixed
- Optimization aggregation sensors (`optimization_total_cost`, `optimization_energy_bought`, `optimization_energy_sold`) no longer declare `state_class: total`. They are daily snapshots that reset at midnight, and recording them as totals without a `last_reset` would feed Long-Term Statistics with a spurious midnight drop. Device classes (monetary / energy) are kept for unit formatting.

### Tooling
- Added **37 unit tests** covering all pure helpers + translation file consistency
- Added **GitHub Actions** workflow that runs the test suite on every push and pull request
- Added **GitHub issue templates** for bug reports and feature requests
- Switched build / test config to **`pyproject.toml`** (replaces `pytest.ini` and `requirements-test.txt`)

## [0.1.31] - 2026-04-26

### Added
- **Optimization sensors**: 5 new sensors exposing Heartbeat AI optimization decisions (event count, cost/savings, energy bought/sold, last decision) — updated every 15 minutes
- **Diagnostic sensors**: 3 new timestamp sensors tracking the last successful API update for each coordinator (live, price, optimization) — `entity_category: diagnostic`
- **Price statistics**: negative price slots today, tomorrow's average/lowest/highest price
- **Long-term statistics**: all price sensors now use `state_class: measurement`, enabling HA to record hourly min/max/mean automatically

### Fixed
- Negative electricity prices are now handled correctly — the stable price sensor accepts negative values and the cost sensor reduces accumulated costs during negative price periods
- Price coordinator first refresh is no longer fatal — if the initial fetch fails (e.g. API rate limit), the integration starts normally
- EMS `DeviceGateway not found` error no longer blocks integration setup — EMS switch becomes unavailable while other sensors continue working

### Changed
- Removed `device_class: monetary` from price sensors (incompatible with `state_class: measurement` in HA)
- Documentation: all entity names translated to English with translation key references

## [0.1.26] - 2026-03-21

### Changed
- Bumped `onekommafive` dependency to `>=0.1.15`
- API library 0.1.15 adds a new endpoint for 1KOMMA5° optimizations (not yet used by this integration)

## [0.1.25] - 2026-03-17

### Changed
- Bumped `onekommafive` dependency to `>=0.1.14`
- API library 0.1.14 updates the `/systems` endpoint to v4 (no breaking changes)

## [0.1.24] - 2026-03-08

### Fixed
- Options flow: replaced `NumberSelector` with plain `voluptuous` validation to fix 400 Bad Request error on HA versions < 2024.3

## [0.1.23] - 2026-03-08

### Added
- **Electricity Cost** sensor: accumulated grid import cost (dynamic price × kWh, integrates with HA Energy Dashboard)
- **Feed-in Revenue** sensor: accumulated feed-in revenue (configurable tariff)
- **Cheap Electricity** binary sensor: ON when current electricity price is below today's average
- **Battery Charge Energy** / **Battery Discharge Energy** sensors (split for HA Energy Dashboard)
- Options flow: feed-in tariff configurable via integration settings (default 0.0803 €/kWh)
- Dashboard: new "Prices and Costs" view with cost stats and monthly apexcharts chart

## [0.1.22] - 2026-03-07

### Removed
- README: removed stable electricity price section (superseded by dynamic price sensor)

## [0.1.21] - 2026-03-07

### Added
- Stable electricity price sensor with hold-last-valid logic (retains last known price on API gaps)

## [0.1.20] - 2026-03-06

### Changed
- Relaxed `onekommafive` dependency to `>=0.1.10` (was pinned to exact version)
- Switched to PyPI package `onekommafive` (replaces direct GitHub dependency)

## [0.1.19] - 2026-03-06

### Changed
- README: restructured with disclaimer at top and credits at bottom
- README: added "vibe coded" note to disclaimer
- README: use `SYSTEM_NAME` placeholder in automation example

## [0.1.18] - 2026-03-06

### Changed
- Dashboard: updated with apexcharts price chart and new screenshots

## [0.1.17] - 2026-03-06

### Changed
- Dashboard: updated EV view screenshot

## [0.1.16] - 2026-03-05

### Fixed
- Dashboard: replaced hardcoded heat pump sensor entity ID with `SYSTEM_NAME` placeholder

## [0.1.15] - 2026-03-05

### Added
- README: EV SoC sync automation example (keep manual SoC entity in sync with actual vehicle SoC)

## [0.1.14] - 2026-03-05

### Changed
- `hacs.json`: added `render_readme: true` and minimum HA version `2024.2`
- Dashboard: replaced hardcoded car entity prefix with `CAR_IDENTIFIER` placeholder

## [0.1.13] - 2026-03-05

### Added
- Dashboard README: template sensor code for `cheapest_future_hour` and `cheapest_future_price`

## [0.1.12] - 2026-03-05

### Changed
- Dashboard: replaced hardcoded system entity prefix with `SYSTEM_NAME` placeholder

## [0.1.11] - 2026-03-05

### Added
- Example dashboard with two views (grid/energy and EV charger controls), YAML and screenshots

## [0.1.10] - 2026-03-05

### Changed
- README: reorganised with a dedicated EV Charger section

## [0.1.9] - 2026-03-05

### Fixed
- EV departure time: use correct `primary_schedule_departure_time()` getter and `'HH:MM'` string format

## [0.1.8] - 2026-03-05

### Added
- **EV target SoC** number entity (0–100 %, available in SMART_CHARGE mode)
- **EV departure time** time entity (primary schedule departure time)

## [0.1.7] - 2026-03-02

### Changed
- README: documented 15-minute slot accuracy for the current electricity price sensor

## [0.1.6] - 2026-03-02

### Fixed
- Current electricity price now reflects the active 15-minute slot (`start ≤ now`) instead of rounding to the full hour

## [0.1.5] - 2026-03-01

### Changed
- Price forecast horizon extended from 24 h to 30 h

## [0.1.4] - 2026-03-01

### Added
- `cheapest_future_hour` and `cheapest_future_price` as attributes of the electricity price sensor

## [0.1.3] - 2026-03-01

### Added
- Energy sensors (kWh, `TOTAL_INCREASING`) for all 8 unidirectional power sensors using trapezoidal integration

## [0.1.2] - 2026-03-01

### Added
- Sensor **Grid Import Power** (`grid_consumption_power`): raw grid import power (always ≥ 0), in W
- Sensor **Grid Export Power** (`grid_feed_in_power`): raw grid export / feed-in power (always ≥ 0), in W
- Requires `onekommafive` API library ≥ commit `2283880`

## [0.1.1] - 2026-03-01

### Fixed
- Brand icon: correct dimensions (256×256 px, RGBA) and transparent background
- HACS validation: sorted manifest keys, fixed brand asset path, pinned action version
- License badge replaced with static badge to avoid GitHub camo cache issue

### Changed
- README: added early-beta / vibe-coded disclaimer
- README: added credits to [BirknerAlex/hacs_1komma5grad](https://github.com/BirknerAlex/hacs_1komma5grad)

## [0.1.0] - 2026-02-28

### Added
- Initial release
- Live energy sensors: PV power, battery power & SoC, grid power, consumption, household, EV charger, heat pump, AC, self-sufficiency
- Dynamic electricity price sensors (15-minute resolution): current, average, lowest, highest
- Rolling 24-hour price forecast as `forecast` attribute (Tibber/ENTSO-E compatible format)
- EMS auto mode switch
- EV charging mode selector (SMART_CHARGE / QUICK_CHARGE / SOLAR_CHARGE)
- EV manual SoC number entity (SMART_CHARGE mode only)
- UI config flow with automatic system selection for multi-system accounts
- German and English translations
