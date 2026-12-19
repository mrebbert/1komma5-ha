---
title: EV charger & wallbox
description: Per-vehicle-profile charging-mode / target-SoC / departure-time controls plus the wallbox-to-vehicle assignment select for multi-car sites. Covers go-e, MENNEKES, Enphase and KEBA wallboxes.
---

# EV charger & wallbox

One set of entities per **vehicle profile** registered in the 1KOMMA5° app.

!!! info "Requires a vehicle profile"
    These entities model the car (`SMART_CHARGE` target, SoC, departure time), not the wallbox — they come from the SDK's `/v2/sites/{id}/assets/evs` endpoint (site-scoped since SDK v0.2.0), which returns the vehicles configured under *Settings → Vehicles* in the 1KOMMA5° app. Without a vehicle profile the endpoint returns an empty list and no charging-mode / SoC / departure-time entities are created. The wallbox device itself still appears, backed by connectivity + aggregate `ev_chargers_power` / `ev_charger_cost` sensors from other endpoints.

## Sensors

`ev_target_soc` (%), `ev_charging_mode` (mode enum), `ev_battery_capacity` (kWh), `ev_scheduled_departure_soc` (%).

## Charging sessions (since v0.1.88)

Vehicles whose gateway records charging sessions (SMARTCAR, for example Tesla accounts) get a second set of sensors. The integration creates them at setup for vehicles whose detail profile sets `evChargingSessionsSupported`. It reads that profile once per vehicle and then hourly, because the vehicle list carries neither the flag nor the live SoC. When the profile omits the flag, a gateway id that starts with `SMARTCAR:` counts as support; any other vehicle gets none. If the flag appears later, reload the integration. The diagnostics download shows, per vehicle, the values that decide this (see [Diagnostics](diagnostics.md#vehicle-details-in-the-diagnostics-download)).

| Entity | Type | Description |
|--------|------|-------------|
| Charging power | Sensor (kW) | Power of the running session |
| Session energy | Sensor (kWh) | Energy delivered so far in the running session |
| Vehicle battery level | Sensor (%) | The SoC of the running session; without a session, the last SoC the vehicle's gateway reported (refreshed hourly) |
| Plug state, Charging state, Power source | Sensor (text) | Raw values from the 1KOMMA5° API; they can carry values this documentation does not list |
| Estimated reach time | Sensor (timestamp) | When the backend expects to reach the planned SoC |
| Energy charged (month) | Sensor (kWh) | Total of the current month, resets monthly |
| Charging cost (month) | Sensor (money) | Cost of the current month in the currency the API reports |

- The session sensors read `unknown` while the vehicle does not charge. They update every 30 seconds with the live data; each carries the backend `session_id` as an attribute.
- The monthly totals refresh once per hour.
- The cost sensor takes its currency from the API (`cost_currency`) and stays `unknown` while the API sends none.
- For a single month with per-session detail, use the service [`get_charging_sessions_for_month`](../services.md#onekommafiveget_charging_sessions_for_month).

The per-wallbox *Vehicle state of charge* sensor falls back on the vehicle assigned to the wallbox when the wallbox card carries none: first the SoC of its running session, then the last SoC its gateway reported.

## Controls

| Entity | Type | Description |
|--------|------|-------------|
| Charging Mode | Select | `SMART_CHARGE` / `QUICK_CHARGE` / `SOLAR_CHARGE` |
| Target SoC | Number (0–100 %) | Desired battery target |
| Departure Time | Time | Daily primary departure |
| Vehicle SoC (Manual) | Number (0–100 %) | Manual current-SoC report (SMART_CHARGE only) |
| Assigned Vehicle | Select (per wallbox) | Which vehicle profile is currently paired with the wallbox (see below) |
| Vehicle plugged in | Binary sensor (per wallbox) | On while a cable is plugged into the wallbox. The raw API value (`PLUGGED_IN` and others) is an attribute; an unrecognised value counts as off. The sensor exists only for wallboxes whose API data carries a cable state; it appears as soon as one reports it |
| Vehicle state of charge | Sensor (per wallbox) | Charge level in % that the wallbox reads from the plugged-in vehicle. Taken from the wallbox card; where that carries none, the vehicle's own SoC from its gateway (SMARTCAR) for the vehicle assigned to the wallbox. Stays `unknown` when neither source reports a value. The manual number above is a different value |

## Wallbox → vehicle assignment (since v0.1.63)

Sites with more than one vehicle profile in the 1KOMMA5° app get one `select.<sys>_<wallbox>_assigned_vehicle` per physical wallbox, parented on the wallbox sub-device.

- Options are the site's vehicles as lowercase name slugs (`bmw_i3`, `tesla_model_y`, ...).
- State reflects `Wallbox.assigned_ev_id`.
- Selecting an option binds that vehicle to the wallbox — the same switch the 1KOMMA5° app offers.
- The backend is **1:1 exclusive**: setting the assignment on one vehicle automatically releases whichever vehicle was previously bound to the same wallbox.
- There is **no unassign option** (the app UI has none either).
- Single-vehicle sites see the entity but have nothing to switch — no UI breakage, just an inert control.

Automation shortcut: the [`vehicle_at_wallbox.yaml` blueprint](https://github.com/mrebbert/1komma5-ha/blob/main/blueprints/automation/onekommafive/vehicle_at_wallbox.yaml) flips the select automatically when a "car plugged in" binary sensor (from your car integration or a smart-plug helper) goes ON. One import per vehicle.

Id-addressed alternative for scripts: the [`onekommafive.assign_ev_to_wallbox` service](../services.md#onekommafiveassign_ev_to_wallbox).

## Automate departure time from your HA calendar

The [`ev_departure_from_calendar.yaml` blueprint](https://github.com/mrebbert/1komma5-ha/blob/main/blueprints/automation/onekommafive/ev_departure_from_calendar.yaml) keeps `time.<sys>_<ev>_ev_departure_time` in sync with the next relevant event in any Home Assistant calendar. Commuters with shifting schedules (shift work, home-office days, business trips) don't have to touch the time entity by hand — the AI sees the right ready-by time and schedules charging to the cheapest slots overnight.

- **Two triggers**: evening preplan (default 20:00) for tomorrow's departure, morning reconfirm (default 05:00) for overnight calendar changes.
- **Match modes**: dedicated commute calendar (every event counts) or summary keyword (e.g. `#drive`, `[commute]`).
- **Home-office suppression**: optional exclude keyword skips events whose summary or location contains it.
- **Travel-time override**: optionally wire a `sensor.*_travel_time` from `waze_travel_time` / `google_travel_time` / `here_travel_time` to use live traffic data instead of a static commute buffer.
- **Fallback**: a configurable fixed time is written when no event matches in the next 24 h (weekend, holiday, vacation), so the AI always has a planning target.

One import per vehicle.

## Mirror your car's battery sensor

Trigger on your EV integration's battery-level sensor, assert `is_number`, and `number.set_value` on `number.<system>_<ev_id>_current_soc_number`. The target entity is `unavailable` outside `SMART_CHARGE` mode, so the condition `not is_state(target, 'unavailable')` keeps the automation idle in the other modes.

## Multi-wallbox topology

Sites with more than one physical wallbox (since v0.1.58) get one sub-device per wallbox, each carrying its own manufacturer / model / firmware, the per-wallbox `wallbox_<id>_connected` binary sensor and (since v0.1.83) the per-wallbox `wallbox_<id>_power` charging-power sensor in W. The aggregate `wallbox` sub-device still exists and carries `ev_chargers_power`, `ev_charger_cost` and the aggregate `wallbox_connected`. See [Devices & entity structure](../entity-structure.md#multi-wallbox).

## Supported wallbox hardware

Observed from live installs: go-e (`HOMEfix 11kW`), MENNEKES (`AMTRON`), Enphase (`EVSE_IQ2`), KEBA. Any hardware that 1KOMMA5° reports through the standard `status_and_assets` endpoint surfaces automatically; no allowlist inside the integration.
