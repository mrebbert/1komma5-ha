"""DeviceInfo compat helpers for the TypedDict (<2026.12) and dataclass HA forms."""

from __future__ import annotations

from typing import Any

from custom_components.onekommafive.entity import (
    asset_device_info,
    device_info_kwargs,
)


class _DataclassStyleInfo:
    """Mimics HA 2026.12 DeviceInfo: as_dict() and no mapping unpacking."""

    def __init__(self, **fields: Any) -> None:
        self._fields = fields

    def as_dict(self) -> dict[str, Any]:
        return dict(self._fields)

    def keys(self) -> Any:  # pragma: no cover - must not be called
        raise AssertionError("unpacking is deprecated on HA 2026.12")


def test_kwargs_prefer_as_dict() -> None:
    info = _DataclassStyleInfo(identifiers={("onekommafive", "x")}, name="X")
    assert device_info_kwargs(info) == {  # type: ignore[arg-type]
        "identifiers": {("onekommafive", "x")},
        "name": "X",
    }


def test_kwargs_from_typeddict() -> None:
    info = asset_device_info("sys", "inverter", None, "parent-id")
    kwargs = device_info_kwargs(info)
    assert kwargs["identifiers"] == {("onekommafive", "sys_inverter")}
    assert kwargs["translation_key"] == "inverter"
    assert "name" not in kwargs


def test_explicit_name_replaces_translation_key() -> None:
    kwargs = device_info_kwargs(
        asset_device_info("sys", "wallbox_1", None, "parent-id", explicit_name="WB 1")
    )
    assert kwargs["name"] == "WB 1"
    assert "translation_key" not in kwargs
