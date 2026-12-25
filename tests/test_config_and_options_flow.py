"""Unit tests for config flow, options flow, segment testing, and group reload."""
from __future__ import annotations

import asyncio
import importlib
import json
import sys
import types
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch


def _ensure_stubs() -> None:
    """Install or augment minimal Home Assistant & voluptuous stubs for unit tests."""
    if "voluptuous" not in sys.modules:
        vol = types.ModuleType("voluptuous")

        class _Marker:
            def __init__(self, schema, default=None):
                self.schema = schema
                self.default = default

        class Schema:
            def __init__(self, schema):
                self.schema = schema

        vol.Schema = Schema
        vol.Required = lambda key, default=None: _Marker(key, default)
        vol.Optional = lambda key, default=None: _Marker(key, default)
        sys.modules["voluptuous"] = vol

    if "homeassistant" not in sys.modules:
        ha = types.ModuleType("homeassistant")
        sys.modules["homeassistant"] = ha
    else:
        ha = sys.modules["homeassistant"]

    if "homeassistant.config_entries" not in sys.modules:
        config_entries = types.ModuleType("homeassistant.config_entries")
        sys.modules["homeassistant.config_entries"] = config_entries
    else:
        config_entries = sys.modules["homeassistant.config_entries"]

    if not hasattr(config_entries, "ConfigEntry"):
        class ConfigEntry:
            def __init__(self, entry_id: str, data: dict, options: dict | None = None):
                self.entry_id = entry_id
                self.data = data
                self.options = options or {}

        config_entries.ConfigEntry = ConfigEntry

    # Ensure ConfigEntry has async_on_unload / add_update_listener if stubbed earlier
    ce_cls = config_entries.ConfigEntry
    if not hasattr(ce_cls, "add_update_listener"):
        def _add_update_listener(self, listener):
            self._update_listeners = getattr(self, "_update_listeners", [])
            self._update_listeners.append(listener)
            return lambda: None

        def _async_on_unload(self, func):
            self._unload_callbacks = getattr(self, "_unload_callbacks", [])
            self._unload_callbacks.append(func)

        ce_cls.add_update_listener = _add_update_listener
        ce_cls.async_on_unload = _async_on_unload

    class _BaseFlow:
        def async_show_form(
            self,
            *,
            step_id: str,
            data_schema=None,
            errors=None,
            description_placeholders=None,
        ):
            return {
                "type": "form",
                "step_id": step_id,
                "data_schema": data_schema,
                "errors": errors or {},
                "description_placeholders": description_placeholders or {},
            }

        def async_show_menu(
            self,
            *,
            step_id: str,
            menu_options,
            description_placeholders=None,
        ):
            return {
                "type": "menu",
                "step_id": step_id,
                "menu_options": list(menu_options),
                "description_placeholders": description_placeholders or {},
            }

        def async_create_entry(self, *, title: str, data: dict):
            return {"type": "create_entry", "title": title, "data": data}

    class ConfigFlow(_BaseFlow):
        def __init_subclass__(cls, domain=None, **kwargs):
            super().__init_subclass__(**kwargs)
            cls.domain = domain

    class OptionsFlow(_BaseFlow):
        """Mimics modern HA OptionsFlow where config_entry is read-only."""

        @property
        def config_entry(self):
            return self._ha_config_entry

    config_entries.ConfigFlow = ConfigFlow
    config_entries.OptionsFlow = OptionsFlow

    if "homeassistant.const" not in sys.modules:
        const = types.ModuleType("homeassistant.const")
        const.CONF_HOST = "host"
        const.Platform = types.SimpleNamespace(LIGHT="light")
        const.STATE_ON = "on"
        const.STATE_OFF = "off"
        sys.modules["homeassistant.const"] = const

    if "homeassistant.core" not in sys.modules:
        core = types.ModuleType("homeassistant.core")

        class HomeAssistant:
            def __init__(self):
                self.data = {}
                self.services = MagicMock()
                self.config_entries = MagicMock()
                self.config = types.SimpleNamespace(language="de")

                async def _forward(*args, **kwargs):
                    return True

                async def _unload(*args, **kwargs):
                    return True

                self.config_entries.async_forward_entry_setups = _forward
                self.config_entries.async_unload_platforms = _unload
                self.config_entries.async_reload = AsyncMock(return_value=True)

            async def async_add_executor_job(self, func, *args):
                return func(*args)

        core.HomeAssistant = HomeAssistant
        core.callback = lambda fn: fn
        sys.modules["homeassistant.core"] = core
    else:
        core = sys.modules["homeassistant.core"]
        if not hasattr(core, "callback"):
            core.callback = lambda fn: fn

    if "homeassistant.data_entry_flow" not in sys.modules:
        def_mod = types.ModuleType("homeassistant.data_entry_flow")
        def_mod.FlowResult = dict
        sys.modules["homeassistant.data_entry_flow"] = def_mod

    if "homeassistant.exceptions" not in sys.modules:
        exc_mod = types.ModuleType("homeassistant.exceptions")
    else:
        exc_mod = sys.modules["homeassistant.exceptions"]
    if not hasattr(exc_mod, "ConfigEntryNotReady"):
        class ConfigEntryNotReady(Exception):
            pass
        exc_mod.ConfigEntryNotReady = ConfigEntryNotReady
    if not hasattr(exc_mod, "HomeAssistantError"):
        class HomeAssistantError(Exception):
            pass
        exc_mod.HomeAssistantError = HomeAssistantError
    sys.modules["homeassistant.exceptions"] = exc_mod

    if "homeassistant.helpers" not in sys.modules:
        sys.modules["homeassistant.helpers"] = types.ModuleType("homeassistant.helpers")

    if "homeassistant.helpers.entity" not in sys.modules:
        ent_mod = types.ModuleType("homeassistant.helpers.entity")
        ent_mod.DeviceInfo = dict
        sys.modules["homeassistant.helpers.entity"] = ent_mod

    if "homeassistant.helpers.entity_platform" not in sys.modules:
        ep_mod = types.ModuleType("homeassistant.helpers.entity_platform")
        ep_mod.AddEntitiesCallback = object
        sys.modules["homeassistant.helpers.entity_platform"] = ep_mod

    if "homeassistant.helpers.update_coordinator" not in sys.modules:
        uc_mod = types.ModuleType("homeassistant.helpers.update_coordinator")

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

        uc_mod.DataUpdateCoordinator = DataUpdateCoordinator
        uc_mod.UpdateFailed = UpdateFailed
        uc_mod.CoordinatorEntity = CoordinatorEntity
        sys.modules["homeassistant.helpers.update_coordinator"] = uc_mod

    if "homeassistant.components" not in sys.modules:
        sys.modules["homeassistant.components"] = types.ModuleType("homeassistant.components")

    if "homeassistant.components.light" not in sys.modules:
        light_mod = types.ModuleType("homeassistant.components.light")
        light_mod.ATTR_BRIGHTNESS = "brightness"
        light_mod.ATTR_RGB_COLOR = "rgb_color"
        light_mod.ATTR_TRANSITION = "transition"
        light_mod.ColorMode = types.SimpleNamespace(RGB="rgb")
        light_mod.LightEntity = type("LightEntity", (), {})
        light_mod.DOMAIN = "light"
        sys.modules["homeassistant.components.light"] = light_mod

    # Always install selector & entity_registry helpers
    sel_mod = types.ModuleType("homeassistant.helpers.selector")

    class SelectOptionDict(dict):
        def __init__(self, *, value: str, label: str):
            super().__init__(value=value, label=label)

    class SelectSelectorMode:
        LIST = "list"
        DROPDOWN = "dropdown"

    class SelectSelectorConfig:
        def __init__(self, *, options, multiple=False, mode=SelectSelectorMode.LIST):
            self.options = options
            self.multiple = multiple
            self.mode = mode

    class SelectSelector:
        def __init__(self, config):
            self.config = config

    class NumberSelectorMode:
        BOX = "box"
        SLIDER = "slider"

    class NumberSelectorConfig:
        def __init__(self, *, min=1, max=100, step=1, mode=NumberSelectorMode.BOX):
            self.min = min
            self.max = max
            self.step = step
            self.mode = mode

    class NumberSelector:
        def __init__(self, config):
            self.config = config

    class TextSelector:
        pass

    class BooleanSelector:
        pass

    class ColorRGBSelector:
        pass

    sel_mod.SelectOptionDict = SelectOptionDict
    sel_mod.SelectSelectorMode = SelectSelectorMode
    sel_mod.SelectSelectorConfig = SelectSelectorConfig
    sel_mod.SelectSelector = SelectSelector
    sel_mod.NumberSelectorMode = NumberSelectorMode
    sel_mod.NumberSelectorConfig = NumberSelectorConfig
    sel_mod.NumberSelector = NumberSelector
    sel_mod.TextSelector = TextSelector
    sel_mod.BooleanSelector = BooleanSelector
    sel_mod.ColorRGBSelector = ColorRGBSelector
    sys.modules["homeassistant.helpers.selector"] = sel_mod

    er_mod = types.ModuleType("homeassistant.helpers.entity_registry")
    er_mod._registry = MagicMock()
    er_mod._entries = []
    er_mod.async_get = lambda hass: er_mod._registry
    er_mod.async_entries_for_config_entry = lambda reg, entry_id: list(er_mod._entries)
    sys.modules["homeassistant.helpers.entity_registry"] = er_mod


_ensure_stubs()

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

ns_init = importlib.import_module("custom_components.nanoleaf_segments")
ns_const = importlib.import_module("custom_components.nanoleaf_segments.const")
ns_light = importlib.import_module("custom_components.nanoleaf_segments.light")
ns_group = importlib.import_module("custom_components.nanoleaf_segments.group")
ns_cf = importlib.import_module("custom_components.nanoleaf_segments.config_flow")
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant


SAMPLE_SEGMENTS = [
    {"panelId": 101, "x": 100, "y": 400, "o": 0, "shapeType": 18, "angle_deg": 45.0},
    {"panelId": 102, "x": 400, "y": 400, "o": 60, "shapeType": 18, "angle_deg": 135.0},
    {"panelId": 103, "x": 400, "y": 100, "o": 120, "shapeType": 18, "angle_deg": 225.0},
    {"panelId": 104, "x": 100, "y": 100, "o": 180, "shapeType": 18, "angle_deg": 315.0},
]


def _make_hass_with_coordinator(entry: ConfigEntry, put_calls: list | None = None):
    hass = HomeAssistant()
    hass.config = types.SimpleNamespace(language="de")
    hass.config_entries.async_reload = AsyncMock(return_value=True)

    api = ns_init.NanoleafAPI(entry.data["host"], entry.data["token"])
    if put_calls is not None:
        def fake_set_multiple(panel_colors, transition_time=0, timeout=0.5, raise_on_error=False):
            put_calls.append(dict(panel_colors))

        api.set_multiple_panels = fake_set_multiple
        api.set_state = MagicMock()

    coordinator = ns_init.NanoleafDataUpdateCoordinator(hass, api)
    coordinator.data = {
        "state": {"on": {"value": False}},
        "effects": {},
        "segments": list(SAMPLE_SEGMENTS),
    }
    hass.data[ns_const.DOMAIN] = {
        entry.entry_id: {
            "coordinator": coordinator,
            "create_groups": True,
        }
    }
    return hass, coordinator


def _open_options_flow(hass: HomeAssistant, entry: ConfigEntry):
    flow = ns_cf.NanoleafLinesConfigFlow.async_get_options_flow(entry)
    flow.hass = hass
    flow._ha_config_entry = entry
    return flow


def test_options_flow_does_not_assign_readonly_config_entry():
    """OptionsFlow instantiation must not set self.config_entry (HA 2025/2026 fix)."""
    entry = ConfigEntry(
        entry_id="entry_ro",
        data={"host": "192.168.1.50", "token": "tok", "name": "Lines"},
    )
    hass, _ = _make_hass_with_coordinator(entry)
    flow = _open_options_flow(hass, entry)

    assert flow.config_entry is entry
    result = asyncio.run(flow.async_step_init())
    assert result["type"] == "menu"
    assert result["step_id"] == "init"
    assert "identify" in result["menu_options"]
    assert "add_group" in result["menu_options"]


def test_identify_step_through_and_create_group_from_selected():
    """Identify step highlights segments sequentially, selectively, and hands off to add_group."""
    entry = ConfigEntry(
        entry_id="entry_id_test",
        data={"host": "192.168.1.50", "token": "tok", "name": "Lines"},
    )
    put_calls: list[dict] = []
    hass, coordinator = _make_hass_with_coordinator(entry, put_calls)
    flow = _open_options_flow(hass, entry)

    # Step 1: open identify
    form = asyncio.run(flow.async_step_identify())
    assert form["step_id"] == "identify"

    # Step 2: step next -> Segment 1 (panel 101)
    form = asyncio.run(
        flow.async_step_identify({"action": "next", "segments": [], "color": [0, 255, 255]})
    )
    assert len(put_calls) == 1
    assert put_calls[-1] == {
        101: (0, 255, 255),
        102: (0, 0, 0),
        103: (0, 0, 0),
        104: (0, 0, 0),
    }
    assert "Segment 1" in form["description_placeholders"]["active_segments"]
    assert coordinator.is_global_on() is True

    # Step 3: step next -> Segment 2 (panel 102)
    form = asyncio.run(
        flow.async_step_identify({"action": "next", "segments": ["0"], "color": [255, 0, 0]})
    )
    assert put_calls[-1] == {
        101: (0, 0, 0),
        102: (255, 0, 0),
        103: (0, 0, 0),
        104: (0, 0, 0),
    }
    assert "Segment 2" in form["description_placeholders"]["active_segments"]

    # Step 4: step prev -> back to Segment 1
    form = asyncio.run(
        flow.async_step_identify({"action": "prev", "segments": ["1"], "color": [255, 0, 0]})
    )
    assert put_calls[-1][101] == (255, 0, 0)
    assert put_calls[-1][102] == (0, 0, 0)

    # Step 5: highlight multiple selected (0, 1) and convert to new group
    asyncio.run(
        flow.async_step_identify({"action": "selected", "segments": ["0", "1"], "color": [0, 255, 0]})
    )
    assert put_calls[-1] == {
        101: (0, 255, 0),
        102: (0, 255, 0),
        103: (0, 0, 0),
        104: (0, 0, 0),
    }

    add_form = asyncio.run(
        flow.async_step_identify(
            {"action": "create_group_from_selected", "segments": ["0", "1"], "color": [0, 255, 0]}
        )
    )
    assert add_form["step_id"] == "add_group"

    # Test selection inside add_group, then save with custom name
    test_form = asyncio.run(
        flow.async_step_add_group({"group_name": "Oben", "segments": ["0", "1"], "action": "test"})
    )
    assert test_form["step_id"] == "add_group"
    assert put_calls[-1][101] == (0, 255, 0)
    assert put_calls[-1][102] == (0, 255, 0)

    menu = asyncio.run(
        flow.async_step_add_group({"group_name": "Oben", "segments": ["0", "1"], "action": "save"})
    )
    assert menu["type"] == "menu"
    assert "select_group" in menu["menu_options"]

    saved = asyncio.run(flow.async_step_save())
    assert saved["type"] == "create_entry"
    assert saved["data"] == {
        ns_const.CONF_CREATE_GROUPS: True,
        ns_const.CONF_MANUAL_GROUPS: [[0, 1]],
        ns_const.CONF_GROUP_NAMES: ["Oben"],
    }


def test_edit_delete_preview_and_auto_group_flows():
    """Verify editing, deleting, previewing all groups, and auto-grouping."""
    entry = ConfigEntry(
        entry_id="entry_edit",
        data={"host": "192.168.1.50", "token": "tok", "name": "Lines"},
        options={
            ns_const.CONF_CREATE_GROUPS: True,
            ns_const.CONF_MANUAL_GROUPS: [[0, 1], [2, 3]],
            ns_const.CONF_GROUP_NAMES: ["Oben", "Unten"],
        },
    )
    put_calls: list[dict] = []
    hass, _ = _make_hass_with_coordinator(entry, put_calls)
    flow = _open_options_flow(hass, entry)

    # Preview groups in distinct colors
    preview_form = asyncio.run(flow.async_step_preview_groups())
    assert preview_form["step_id"] == "preview_groups"
    assert len(put_calls) == 1
    assert put_calls[-1][101] == ns_cf.PREVIEW_COLORS[0]
    assert put_calls[-1][102] == ns_cf.PREVIEW_COLORS[0]
    assert put_calls[-1][103] == ns_cf.PREVIEW_COLORS[1]
    assert put_calls[-1][104] == ns_cf.PREVIEW_COLORS[1]
    assert "Oben" in preview_form["description_placeholders"]["legend"]
    assert "Unten" in preview_form["description_placeholders"]["legend"]

    # Select group 0 -> edit -> rename & change segments
    edit_form = asyncio.run(
        flow.async_step_select_group({"group_index": "0", "action": "edit"})
    )
    assert edit_form["step_id"] == "edit_group"
    asyncio.run(
        flow.async_step_edit_group(
            {"group_name": "Links", "segments": ["0", "3"], "action": "save"}
        )
    )

    # Delete group 1 via select_group
    asyncio.run(flow.async_step_select_group({"group_index": "1", "action": "delete"}))

    saved = asyncio.run(flow.async_step_save())
    assert saved["data"][ns_const.CONF_MANUAL_GROUPS] == [[0, 3]]
    assert saved["data"][ns_const.CONF_GROUP_NAMES] == ["Links"]

    # Auto-group into editable groups of size 2
    asyncio.run(flow.async_step_auto_group({"group_size": 2.0, "mode": "generate_editable"}))
    saved_auto = asyncio.run(flow.async_step_save())
    assert len(saved_auto["data"][ns_const.CONF_MANUAL_GROUPS]) == 2
    assert saved_auto["data"][ns_const.CONF_GROUP_NAMES] == []


def test_reload_listener_custom_group_names_and_stale_cleanup():
    """Verify reload listener registration, custom group names, and stale group removal."""
    entry = ConfigEntry(
        entry_id="entry_reload",
        data={"host": "192.168.1.50", "token": "tok", "name": "Nanoleaf Lines"},
        options={
            ns_const.CONF_CREATE_GROUPS: True,
            ns_const.CONF_MANUAL_GROUPS: [[0, 1], [2, 3]],
            ns_const.CONF_GROUP_NAMES: ["Oben", ""],
        },
    )
    hass = HomeAssistant()
    hass.config_entries.async_reload = AsyncMock(return_value=True)

    # Mock entity registry containing a stale 3rd group
    er_mod = sys.modules["homeassistant.helpers.entity_registry"]
    stale_reg = types.SimpleNamespace(
        unique_id="entry_reload_group_2",
        entity_id="light.nanoleaf_lines_group_3",
    )
    keep_reg = types.SimpleNamespace(
        unique_id="entry_reload_group_0",
        entity_id="light.nanoleaf_lines_group_1",
    )
    er_mod._entries = [keep_reg, stale_reg]
    er_mod._registry = MagicMock()

    def fake_get(url, timeout=5):
        resp = MagicMock()
        resp.status_code = 200
        resp.raise_for_status.return_value = None
        if url.endswith("/panelLayout/layout"):
            resp.json.return_value = {"positionData": SAMPLE_SEGMENTS}
        else:
            resp.json.return_value = {"state": {"on": {"value": False}}, "effects": {}}
        return resp

    with patch("custom_components.nanoleaf_segments.requests.get", side_effect=fake_get):
        assert asyncio.run(ns_init.async_setup_entry(hass, entry)) is True
        assert len(getattr(entry, "_update_listeners", [])) == 1

        asyncio.run(ns_init.async_reload_entry(hass, entry))
        hass.config_entries.async_reload.assert_awaited_once_with("entry_reload")

        entities = []
        asyncio.run(ns_light.async_setup_entry(hass, entry, entities.extend))
        groups = [e for e in entities if isinstance(e, ns_group.NanoleafSegmentGroup)]
        assert len(groups) == 2
        assert groups[0]._attr_name == "Oben"
        assert groups[1]._attr_name == "Group 2"
        assert groups[0].extra_state_attributes["group_name"] == "Oben"
        er_mod._registry.async_remove.assert_called_once_with(
            "light.nanoleaf_lines_group_3"
        )


def test_translations_and_strings_valid_json():
    """Ensure strings.json and translation files are valid JSON and contain all options steps."""
    base = ROOT / "custom_components" / "nanoleaf_segments"
    expected_steps = {
        "init",
        "identify",
        "add_group",
        "select_group",
        "edit_group",
        "preview_groups",
        "auto_group",
        "settings",
    }
    for rel in ("strings.json", "translations/de.json", "translations/en.json"):
        data = json.loads((base / rel).read_text(encoding="utf-8"))
        assert expected_steps.issubset(set(data["options"]["step"].keys()))
