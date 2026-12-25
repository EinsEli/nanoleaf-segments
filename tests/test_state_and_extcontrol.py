"""Unit tests for startup state preservation and on-demand External Control."""
from __future__ import annotations

import asyncio
import importlib
import sys
import types
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest


def _install_homeassistant_stubs() -> None:
    """Install minimal homeassistant module stubs so the integration imports cleanly."""
    if "homeassistant" in sys.modules:
        return

    ha = types.ModuleType("homeassistant")
    config_entries = types.ModuleType("homeassistant.config_entries")
    const = types.ModuleType("homeassistant.const")
    core = types.ModuleType("homeassistant.core")
    exceptions = types.ModuleType("homeassistant.exceptions")
    helpers = types.ModuleType("homeassistant.helpers")
    helpers_entity = types.ModuleType("homeassistant.helpers.entity")
    helpers_ep = types.ModuleType("homeassistant.helpers.entity_platform")
    helpers_uc = types.ModuleType("homeassistant.helpers.update_coordinator")
    components = types.ModuleType("homeassistant.components")
    components_light = types.ModuleType("homeassistant.components.light")

    class ConfigEntry:
        def __init__(self, entry_id: str, data: dict, options: dict | None = None):
            self.entry_id = entry_id
            self.data = data
            self.options = options or {}

    class ConfigEntryNotReady(Exception):
        pass

    class HomeAssistant:
        def __init__(self):
            self.data = {}
            self.services = MagicMock()
            self.config_entries = MagicMock()

            async def _forward(*args, **kwargs):
                return True

            async def _unload(*args, **kwargs):
                return True

            self.config_entries.async_forward_entry_setups = _forward
            self.config_entries.async_unload_platforms = _unload

        async def async_add_executor_job(self, func, *args):
            return func(*args)

    class Platform:
        LIGHT = "light"

    class DataUpdateCoordinator:
        def __init__(self, hass, logger, name, update_interval):
            self.hass = hass
            self.logger = logger
            self.name = name
            self.update_interval = update_interval
            self.data = None
            self.last_update_success = True

        async def async_config_entry_first_refresh(self):
            self.data = await self._async_update_data()

    class UpdateFailed(Exception):
        pass

    class CoordinatorEntity:
        def __init__(self, coordinator):
            self.coordinator = coordinator

        def async_write_ha_state(self):
            pass

    class LightEntity:
        pass

    class ColorMode:
        RGB = "rgb"

    class DeviceInfo(dict):
        pass

    config_entries.ConfigEntry = ConfigEntry
    const.CONF_HOST = "host"
    const.Platform = Platform
    const.STATE_ON = "on"
    const.STATE_OFF = "off"
    core.HomeAssistant = HomeAssistant
    core.callback = lambda fn: fn
    exceptions.ConfigEntryNotReady = ConfigEntryNotReady
    helpers_entity.DeviceInfo = DeviceInfo
    helpers_ep.AddEntitiesCallback = object
    helpers_uc.DataUpdateCoordinator = DataUpdateCoordinator
    helpers_uc.UpdateFailed = UpdateFailed
    helpers_uc.CoordinatorEntity = CoordinatorEntity

    components_light.ATTR_BRIGHTNESS = "brightness"
    components_light.ATTR_RGB_COLOR = "rgb_color"
    components_light.ATTR_TRANSITION = "transition"
    components_light.ColorMode = ColorMode
    components_light.LightEntity = LightEntity
    components_light.DOMAIN = "light"

    sys.modules["homeassistant"] = ha
    sys.modules["homeassistant.config_entries"] = config_entries
    sys.modules["homeassistant.const"] = const
    sys.modules["homeassistant.core"] = core
    sys.modules["homeassistant.exceptions"] = exceptions
    sys.modules["homeassistant.helpers"] = helpers
    sys.modules["homeassistant.helpers.entity"] = helpers_entity
    sys.modules["homeassistant.helpers.entity_platform"] = helpers_ep
    sys.modules["homeassistant.helpers.update_coordinator"] = helpers_uc
    sys.modules["homeassistant.components"] = components
    sys.modules["homeassistant.components.light"] = components_light


_install_homeassistant_stubs()

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

ns_init = importlib.import_module("custom_components.nanoleaf_segments")
ns_light = importlib.import_module("custom_components.nanoleaf_segments.light")
ns_group = importlib.import_module("custom_components.nanoleaf_segments.group")
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant


SAMPLE_LAYOUT = {
    "positionData": [
        {"panelId": 101, "x": 0, "y": 100, "o": 0, "shapeType": 18},
        {"panelId": 102, "x": 100, "y": 100, "o": 60, "shapeType": 18},
        {"panelId": 103, "x": 100, "y": 0, "o": 120, "shapeType": 18},
        {"panelId": 104, "x": 0, "y": 0, "o": 180, "shapeType": 18},
    ]
}


def _make_response(payload: dict | None = None, status_code: int = 200):
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = payload or {}
    resp.raise_for_status.return_value = None
    return resp


def _make_entry() -> ConfigEntry:
    return ConfigEntry(
        entry_id="entry_1",
        data={
            "host": "192.168.1.50",
            "token": "test_token",
            "name": "Nanoleaf Lines",
            "create_groups": True,
        },
    )


@pytest.mark.parametrize("initial_on,active_effect", [(False, "Northern Lights"), (True, "Fire")])
def test_startup_is_read_only_and_preserves_device_state(initial_on: bool, active_effect: str):
    """Startup must not call PUT /effects (extControl) or PUT /state."""
    hass = HomeAssistant()
    entry = _make_entry()

    device_info = {
        "state": {"on": {"value": initial_on}, "brightness": {"value": 80}},
        "effects": {"select": active_effect},
    }

    put_calls: list[tuple[str, dict]] = []

    def fake_get(url, timeout=5):
        if url.endswith("/panelLayout/layout"):
            return _make_response(SAMPLE_LAYOUT)
        return _make_response(device_info)

    def fake_put(url, json=None, timeout=5):
        put_calls.append((url, json))
        return _make_response(status_code=204)

    with (
        patch("custom_components.nanoleaf_segments.requests.get", side_effect=fake_get),
        patch("custom_components.nanoleaf_segments.requests.put", side_effect=fake_put),
    ):
        ok = asyncio.run(ns_init.async_setup_entry(hass, entry))
        assert ok is True
        assert put_calls == []

        coordinator = hass.data["nanoleaf_segments"][entry.entry_id]["coordinator"]
        assert coordinator.api.external_control_enabled is False
        assert coordinator.is_global_on() is initial_on

        entities = []

        def add_entities(new_entities):
            for ent in new_entities:
                ent.hass = hass
            entities.extend(new_entities)

        asyncio.run(ns_light.async_setup_entry(hass, entry, add_entities))
        assert len(entities) == 6  # 4 segments + 2 groups (group size 3)
        assert all(entity.is_on is initial_on for entity in entities)


def test_segment_turn_on_from_off_and_turn_off_all_segments():
    """Turning on one segment from OFF wakes only that segment; turning all off powers device off."""
    hass = HomeAssistant()
    entry = _make_entry()

    device_info = {
        "state": {"on": {"value": False}, "brightness": {"value": 100}},
        "effects": {"select": "Fire"},
    }
    put_calls: list[tuple[str, dict]] = []

    def fake_get(url, timeout=5):
        if url.endswith("/panelLayout/layout"):
            return _make_response(SAMPLE_LAYOUT)
        return _make_response(device_info)

    def fake_put(url, json=None, timeout=5):
        put_calls.append((url, json))
        return _make_response(status_code=204)

    with (
        patch("custom_components.nanoleaf_segments.requests.get", side_effect=fake_get),
        patch("custom_components.nanoleaf_segments.requests.put", side_effect=fake_put),
    ):
        asyncio.run(ns_init.async_setup_entry(hass, entry))
        entities = []

        def add_entities(new_entities):
            for ent in new_entities:
                ent.hass = hass
            entities.extend(new_entities)

        asyncio.run(ns_light.async_setup_entry(hass, entry, add_entities))
        segments = [e for e in entities if isinstance(e, ns_light.NanoleafSegmentLight)]

        # Turning off while device is already globally off must be a no-op
        asyncio.run(segments[0].async_turn_off())
        assert put_calls == []

        # Turn on only Segment 1 in red
        asyncio.run(segments[0].async_turn_on(rgb_color=(255, 0, 0)))
        assert segments[0].is_on is True
        assert all(seg.is_on is False for seg in segments[1:])
        assert len(put_calls) == 1
        url, payload = put_calls[0]
        assert url.endswith("/effects")
        assert payload["write"]["animType"] == "custom"
        anim_data = payload["write"]["animData"]
        # Panel 101 red; 102, 103, 104 black
        assert "101 1 255 0 0 0 0" in anim_data
        assert "102 1 0 0 0 0 0" in anim_data
        assert "103 1 0 0 0 0 0" in anim_data
        assert "104 1 0 0 0 0 0" in anim_data

        # Turn off Segment 1 -> all segments are now off -> device powers off via /state
        asyncio.run(segments[0].async_turn_off())
        assert segments[0].is_on is False
        assert len(put_calls) == 2
        url, payload = put_calls[1]
        assert url.endswith("/state")
        assert payload == {"on": {"value": False}}


def test_group_enables_extcontrol_lazily_and_resyncs_after_custom_or_poll():
    """Groups enable extControl on demand once, stream via UDP, and recover after leaving extControl."""
    hass = HomeAssistant()
    entry = _make_entry()

    device_info = {
        "state": {"on": {"value": False}, "brightness": {"value": 100}},
        "effects": {"select": "Fire"},
    }
    put_calls: list[tuple[str, dict]] = []
    udp_packets: list[tuple[bytes, tuple[str, int]]] = []

    mock_socket = MagicMock()
    mock_socket.sendto.side_effect = lambda data, addr: udp_packets.append((data, addr))
    real_socket_cls = __import__("socket").socket

    def fake_socket(family=-1, type=-1, proto=-1, fileno=None):
        if type == __import__("socket").SOCK_DGRAM:
            return mock_socket
        return real_socket_cls(family, type, proto, fileno)

    def fake_get(url, timeout=5):
        if url.endswith("/panelLayout/layout"):
            return _make_response(SAMPLE_LAYOUT)
        return _make_response(device_info)

    def fake_put(url, json=None, timeout=5):
        put_calls.append((url, json))
        return _make_response(status_code=204)

    with (
        patch("custom_components.nanoleaf_segments.requests.get", side_effect=fake_get),
        patch("custom_components.nanoleaf_segments.requests.put", side_effect=fake_put),
        patch("custom_components.nanoleaf_segments.socket.socket", side_effect=fake_socket),
    ):
        asyncio.run(ns_init.async_setup_entry(hass, entry))
        entities = []

        def add_entities(new_entities):
            for ent in new_entities:
                ent.hass = hass
            entities.extend(new_entities)

        asyncio.run(ns_light.async_setup_entry(hass, entry, add_entities))
        segments = [e for e in entities if isinstance(e, ns_light.NanoleafSegmentLight)]
        groups = [e for e in entities if isinstance(e, ns_group.NanoleafSegmentGroup)]
        coordinator = hass.data["nanoleaf_segments"][entry.entry_id]["coordinator"]

        # Turning off a group while globally off makes zero API calls
        asyncio.run(groups[0].async_turn_off())
        assert put_calls == []
        assert udp_packets == []

        # Concurrent turn_on of both groups only enables extControl ONCE
        async def turn_on_both():
            await asyncio.gather(
                groups[0].async_turn_on(rgb_color=(0, 255, 0)),
                groups[1].async_turn_on(rgb_color=(0, 0, 255)),
            )

        asyncio.run(turn_on_both())
        assert len(put_calls) == 1
        assert put_calls[0][1]["write"]["animType"] == "extControl"
        assert len(udp_packets) == 2
        assert coordinator.api.external_control_enabled is True

        # Subsequent group updates send pure UDP with zero HTTP calls
        asyncio.run(groups[0].async_turn_on(rgb_color=(255, 255, 0)))
        assert len(put_calls) == 1
        assert len(udp_packets) == 3

        # Using a Segment entity sends animType=custom and marks extControl disabled
        asyncio.run(segments[0].async_turn_on(rgb_color=(255, 0, 0)))
        assert coordinator.api.external_control_enabled is False
        assert put_calls[-1][1]["write"]["animType"] == "custom"

        # Next group update re-enables extControl automatically
        asyncio.run(groups[0].async_turn_on(rgb_color=(10, 20, 30)))
        assert coordinator.api.external_control_enabled is True
        assert put_calls[-1][1]["write"]["animType"] == "extControl"
        assert len(udp_packets) == 4

        # Poll seeing standard effect or power-off resets external_control_enabled
        device_info["state"]["on"]["value"] = True
        device_info["effects"]["select"] = "Northern Lights"
        asyncio.run(coordinator._async_update_data())
        assert coordinator.api.external_control_enabled is False

        # Turning off all groups powers device off cleanly
        asyncio.run(groups[0].async_turn_off())
        asyncio.run(groups[1].async_turn_off())
        assert put_calls[-1][0].endswith("/state")
        assert put_calls[-1][1] == {"on": {"value": False}}
        assert coordinator.is_global_on() is False

        # Unload closes UDP socket
        assert asyncio.run(ns_init.async_unload_entry(hass, entry)) is True
        mock_socket.close.assert_called_once()
