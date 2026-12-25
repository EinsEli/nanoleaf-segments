"""Config flow for Nanoleaf Lines integration."""
from __future__ import annotations

import asyncio
import logging
from typing import Any

import requests
import voluptuous as vol

from homeassistant import config_entries
from homeassistant.const import CONF_HOST
from homeassistant.core import callback
from homeassistant.data_entry_flow import FlowResult
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import selector

from . import NanoleafAPI
from .const import (
    CONF_CREATE_GROUPS,
    CONF_GROUP_NAMES,
    CONF_MANUAL_GROUPS,
    CONF_NAME,
    CONF_TOKEN,
    DEFAULT_GROUP_SIZE,
    DEFAULT_PORT,
    DOMAIN,
)
from .group import create_groups_by_position

_LOGGER = logging.getLogger(__name__)

PREVIEW_COLORS: list[tuple[int, int, int]] = [
    (255, 0, 0),
    (0, 255, 0),
    (0, 100, 255),
    (255, 220, 0),
    (255, 0, 220),
    (0, 255, 255),
    (255, 120, 0),
    (150, 0, 255),
    (160, 255, 0),
    (255, 150, 180),
]

PREVIEW_COLOR_NAMES_DE = [
    "Rot",
    "Grün",
    "Blau",
    "Gelb",
    "Magenta",
    "Cyan",
    "Orange",
    "Lila",
    "Limette",
    "Rosa",
]
PREVIEW_COLOR_NAMES_EN = [
    "Red",
    "Green",
    "Blue",
    "Yellow",
    "Magenta",
    "Cyan",
    "Orange",
    "Purple",
    "Lime",
    "Pink",
]


def _describe_segment_position(
    segment: dict[str, Any],
    all_segments: list[dict[str, Any]],
    german: bool,
) -> str:
    """Return a coarse human-readable position label for a segment."""
    if not all_segments:
        return "Mitte" if german else "Center"

    xs = [float(s.get("x", 0)) for s in all_segments]
    ys = [float(s.get("y", 0)) for s in all_segments]
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    span_x = max_x - min_x
    span_y = max_y - min_y

    x = float(segment.get("x", 0))
    y = float(segment.get("y", 0))

    if span_y > 0:
        ny = (y - min_y) / span_y
        if ny >= 0.67:
            v_pos = "Oben" if german else "Top"
        elif ny <= 0.33:
            v_pos = "Unten" if german else "Bottom"
        else:
            v_pos = ""
    else:
        v_pos = ""

    if span_x > 0:
        nx = (x - min_x) / span_x
        if nx <= 0.33:
            h_pos = "Links" if german else "Left"
        elif nx >= 0.67:
            h_pos = "Rechts" if german else "Right"
        else:
            h_pos = ""
    else:
        h_pos = ""

    parts = [p for p in (v_pos, h_pos) if p]
    if not parts:
        return "Mitte" if german else "Center"
    return "-".join(parts)


class NanoleafLinesConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Nanoleaf Lines."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> NanoleafLinesOptionsFlow:
        """Get the options flow for this handler."""
        return NanoleafLinesOptionsFlow()

    def __init__(self) -> None:
        """Initialize the config flow."""
        self._host: str | None = None
        self._token: str | None = None
        self._name: str = "Nanoleaf Lines"
        self._create_groups: bool = True

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Handle the initial step - ask for host and pairing method."""
        errors: dict[str, str] = {}

        if user_input is not None:
            self._host = user_input[CONF_HOST]
            self._name = user_input.get(CONF_NAME, "Nanoleaf Lines")
            self._create_groups = user_input.get(CONF_CREATE_GROUPS, True)

            if user_input.get("pairing_mode", False):
                return await self.async_step_pair()
            return await self.async_step_token()

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_HOST): str,
                    vol.Required(CONF_NAME, default="Nanoleaf Lines"): str,
                    vol.Required("pairing_mode", default=True): bool,
                    vol.Required(CONF_CREATE_GROUPS, default=True): bool,
                }
            ),
            errors=errors,
            description_placeholders={
                "pairing_mode_desc": (
                    "Aktivieren Sie diese Option, um ein neues Gerät zu koppeln "
                    "(Sie müssen die Power-Taste drücken). Deaktivieren Sie sie, "
                    "wenn Sie bereits ein Token haben."
                )
            },
        )

    async def async_step_pair(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Handle pairing - create new token."""
        errors: dict[str, str] = {}

        if user_input is not None:
            try:
                await asyncio.sleep(1)

                token = await self.hass.async_add_executor_job(
                    create_new_token,
                    self._host,
                )

                await self.hass.async_add_executor_job(
                    validate_connection,
                    self._host,
                    token,
                )

                await self.async_set_unique_id(self._host)
                self._abort_if_unique_id_configured()

                return self.async_create_entry(
                    title=self._name,
                    data={
                        CONF_HOST: self._host,
                        CONF_TOKEN: token,
                        CONF_NAME: self._name,
                        CONF_CREATE_GROUPS: self._create_groups,
                    },
                )

            except PairingTimeout:
                errors["base"] = "pairing_timeout"
            except CannotConnect:
                errors["base"] = "cannot_connect"
            except Exception:  # pylint: disable=broad-except
                _LOGGER.exception("Unexpected exception during pairing")
                errors["base"] = "unknown"

        return self.async_show_form(
            step_id="pair",
            data_schema=vol.Schema({}),
            errors=errors,
            description_placeholders={
                "instructions": (
                    f"Halten Sie jetzt die Power-Taste an Ihrem Nanoleaf Controller "
                    f"({self._host}) für 5-7 Sekunden gedrückt, bis die LED zu "
                    "blinken beginnt. Klicken Sie dann auf 'Absenden'."
                )
            },
        )

    async def async_step_token(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Handle manual token entry."""
        errors: dict[str, str] = {}

        if user_input is not None:
            try:
                await self.hass.async_add_executor_job(
                    validate_connection,
                    self._host,
                    user_input[CONF_TOKEN],
                )

                await self.async_set_unique_id(self._host)
                self._abort_if_unique_id_configured()

                return self.async_create_entry(
                    title=self._name,
                    data={
                        CONF_HOST: self._host,
                        CONF_TOKEN: user_input[CONF_TOKEN],
                        CONF_NAME: self._name,
                        CONF_CREATE_GROUPS: self._create_groups,
                    },
                )

            except CannotConnect:
                errors["base"] = "cannot_connect"
            except InvalidAuth:
                errors["base"] = "invalid_auth"
            except Exception:  # pylint: disable=broad-except
                _LOGGER.exception("Unexpected exception")
                errors["base"] = "unknown"

        return self.async_show_form(
            step_id="token",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_TOKEN): str,
                }
            ),
            errors=errors,
        )


def validate_connection(host: str, token: str) -> bool:
    """Validate the connection to the Nanoleaf device."""
    url = f"http://{host}:{DEFAULT_PORT}/api/v1/{token}"

    try:
        response = requests.get(f"{url}/panelLayout/layout", timeout=5)

        if response.status_code == 401:
            raise InvalidAuth

        response.raise_for_status()
        data = response.json()

        if "positionData" not in data:
            raise CannotConnect

        return True

    except requests.exceptions.Timeout as err:
        raise CannotConnect from err
    except requests.exceptions.ConnectionError as err:
        raise CannotConnect from err
    except requests.exceptions.HTTPError as err:
        if err.response is not None and err.response.status_code == 401:
            raise InvalidAuth from err
        raise CannotConnect from err


def create_new_token(host: str) -> str:
    """Create a new auth token. Requires button press on device."""
    url = f"http://{host}:{DEFAULT_PORT}/api/v1/new"

    try:
        response = requests.post(url, timeout=30)

        if response.status_code == 403:
            raise PairingTimeout

        response.raise_for_status()
        data = response.json()
        token = data.get("auth_token")

        if not token:
            raise CannotConnect

        return token

    except requests.exceptions.Timeout as err:
        raise PairingTimeout from err
    except requests.exceptions.ConnectionError as err:
        raise CannotConnect from err


class CannotConnect(HomeAssistantError):
    """Error to indicate we cannot connect."""


class InvalidAuth(HomeAssistantError):
    """Error to indicate there is invalid auth."""


class PairingTimeout(HomeAssistantError):
    """Error to indicate pairing timeout (button not pressed)."""


class NanoleafLinesOptionsFlow(config_entries.OptionsFlow):
    """Handle interactive options flow for Nanoleaf Lines."""

    def __init__(self) -> None:
        """Initialize options flow."""
        self._segments: list[dict[str, Any]] | None = None
        self._load_error: str | None = None
        self._groups: list[dict[str, Any]] | None = None
        self._create_groups: bool | None = None
        self._dirty: bool = False
        self._editing_group_idx: int | None = None
        self._test_index: int = 0
        self._last_highlighted: list[int] = []
        self._test_color: list[int] = [0, 255, 255]
        self._draft_indices: list[int] | None = None
        self._last_identify_action: str = "next"
        self._last_select_group_action: str = "edit"

    def _is_german(self) -> bool:
        """Return True when Home Assistant UI language is German."""
        config = getattr(self.hass, "config", None)
        language = getattr(config, "language", "en") or "en"
        return str(language).lower().startswith("de")

    def _get_coordinator(self) -> Any | None:
        """Return active coordinator for this config entry if loaded."""
        domain_data = self.hass.data.get(DOMAIN, {})
        entry_data = domain_data.get(self.config_entry.entry_id)
        if isinstance(entry_data, dict):
            return entry_data.get("coordinator")
        return None

    def _get_api(self) -> NanoleafAPI:
        """Return active NanoleafAPI or construct one from entry data."""
        coordinator = self._get_coordinator()
        if coordinator is not None and getattr(coordinator, "api", None) is not None:
            return coordinator.api
        return NanoleafAPI(
            self.config_entry.data[CONF_HOST],
            self.config_entry.data[CONF_TOKEN],
        )

    async def _async_load_segments(self) -> None:
        """Load segment layout from active coordinator or device API."""
        self._load_error = None
        coordinator = self._get_coordinator()
        if coordinator is not None and coordinator.data:
            cached_segments = coordinator.data.get("segments")
            if cached_segments:
                self._segments = list(cached_segments)
                return

        api = self._get_api()
        try:
            self._segments = await self.hass.async_add_executor_job(
                api.get_all_segments
            )
        except Exception as err:  # pylint: disable=broad-except
            _LOGGER.warning("Failed to fetch Nanoleaf segments: %s", err)
            self._segments = []
            self._load_error = "cannot_connect"

    async def _async_ensure_initialized(self) -> None:
        """Ensure segments, groups, and settings are loaded for this session."""
        if self._create_groups is None:
            self._create_groups = bool(
                self.config_entry.options.get(
                    CONF_CREATE_GROUPS,
                    self.config_entry.data.get(CONF_CREATE_GROUPS, True),
                )
            )

        if self._segments is None:
            await self._async_load_segments()

        if self._groups is None:
            raw_groups = self.config_entry.options.get(CONF_MANUAL_GROUPS) or []
            raw_names = self.config_entry.options.get(CONF_GROUP_NAMES) or []
            max_idx = len(self._segments) if self._segments else None
            loaded_groups: list[dict[str, Any]] = []
            for idx, group_indices in enumerate(raw_groups):
                cleaned_indices = [
                    int(i)
                    for i in group_indices
                    if max_idx is None or 0 <= int(i) < max_idx
                ]
                if cleaned_indices:
                    name = (
                        str(raw_names[idx]).strip()
                        if idx < len(raw_names) and raw_names[idx]
                        else ""
                    )
                    loaded_groups.append({"name": name, "indices": cleaned_indices})
            self._groups = loaded_groups

    def _group_display_name(self, idx: int, group: dict[str, Any]) -> str:
        """Return display name for a group."""
        german = self._is_german()
        default_name = f"Gruppe {idx + 1}" if german else f"Group {idx + 1}"
        name = group.get("name", "").strip()
        if name:
            return f"{default_name} ({name})"
        return default_name

    def _segment_select_options(self) -> list[selector.SelectOptionDict]:
        """Build rich segment options showing index, panel ID, position, and group."""
        assert self._segments is not None
        german = self._is_german()
        groups = self._groups or []
        options: list[selector.SelectOptionDict] = []

        for idx, seg in enumerate(self._segments):
            pos = _describe_segment_position(seg, self._segments, german)
            assigned = [
                str(g_idx + 1)
                for g_idx, grp in enumerate(groups)
                if idx in grp["indices"]
            ]
            if assigned:
                group_word = "Gruppe" if german else "Group"
                assign_text = f"{group_word} {','.join(assigned)}"
            else:
                assign_text = "frei" if german else "unassigned"

            label = (
                f"Segment {idx + 1} (ID {seg['panelId']} · {pos} · {assign_text})"
            )
            options.append(selector.SelectOptionDict(value=str(idx), label=label))

        return options

    def _build_init_summary(self) -> str:
        """Build Markdown summary for the main options menu."""
        german = self._is_german()
        segments = self._segments or []
        groups = self._groups or []
        lines: list[str] = []

        if self._load_error:
            lines.append(
                "⚠️ **Gerät nicht erreichbar** – Segmente konnten nicht geladen werden."
                if german
                else "⚠️ **Device unreachable** – could not load segments."
            )
        else:
            lines.append(
                f"**{len(segments)} Segmente** erkannt."
                if german
                else f"**{len(segments)} segments** detected."
            )

        if not self._create_groups:
            lines.append(
                "ℹ️ Gruppen-Entities sind aktuell **deaktiviert**."
                if german
                else "ℹ️ Group entities are currently **disabled**."
            )

        if groups:
            lines.append("")
            lines.append(
                f"**Manuelle Gruppen ({len(groups)}):**"
                if german
                else f"**Manual groups ({len(groups)}):**"
            )
            assigned_set: set[int] = set()
            for g_idx, grp in enumerate(groups):
                assigned_set.update(grp["indices"])
                seg_nums = ", ".join(str(i + 1) for i in grp["indices"])
                lines.append(
                    f"- **{self._group_display_name(g_idx, grp)}**: "
                    f"{'Segmente' if german else 'Segments'} {seg_nums}"
                )

            unassigned = [
                str(i + 1) for i in range(len(segments)) if i not in assigned_set
            ]
            if unassigned:
                lines.append(
                    f"\n{'Noch nicht zugewiesen' if german else 'Unassigned'}: "
                    f"{', '.join(unassigned)}"
                )
            elif segments:
                lines.append(
                    "\n✅ Alle Segmente sind einer Gruppe zugewiesen."
                    if german
                    else "\n✅ All segments are assigned to a group."
                )
        else:
            lines.append(
                "\n**Modus:** Automatische Gruppierung aktiv "
                f"(Standardgröße: {DEFAULT_GROUP_SIZE} Segmente)."
                if german
                else "\n**Mode:** Automatic grouping active "
                f"(default size: {DEFAULT_GROUP_SIZE} segments)."
            )

        if self._dirty:
            lines.append(
                "\n⚠️ **Ungespeicherte Änderungen!** Wähle „Änderungen speichern & übernehmen“."
                if german
                else "\n⚠️ **Unsaved changes!** Choose 'Save & apply changes'."
            )

        return "\n".join(lines)

    async def _async_highlight_indices(
        self,
        indices: list[int],
        color: tuple[int, int, int],
    ) -> None:
        """Highlight selected segment indices on the physical Nanoleaf device."""
        segments = self._segments or []
        if not segments:
            raise CannotConnect

        target_set = set(indices)
        panel_colors = {
            seg["panelId"]: (color if idx in target_set else (0, 0, 0))
            for idx, seg in enumerate(segments)
        }

        api = self._get_api()
        try:
            await self.hass.async_add_executor_job(
                api.set_multiple_panels,
                panel_colors,
                0,
                3.0,
                True,
            )
        except Exception as err:
            raise CannotConnect from err

        coordinator = self._get_coordinator()
        if coordinator is not None:
            coordinator.set_global_on(True)

        self._last_highlighted = list(indices)

    async def _async_turn_off_test_lights(self) -> None:
        """Turn off test lighting on the Nanoleaf device."""
        coordinator = self._get_coordinator()
        try:
            if coordinator is not None:
                await coordinator.async_turn_off_device()
            else:
                api = self._get_api()
                await self.hass.async_add_executor_job(api.set_state, False, None)
        except Exception as err:
            raise CannotConnect from err
        self._last_highlighted = []

    def _compute_auto_groups(self, group_size: int) -> list[dict[str, Any]]:
        """Compute positional groups mapped back to segment indices."""
        segments = self._segments or []
        panel_to_index = {seg["panelId"]: idx for idx, seg in enumerate(segments)}
        grouped_panels = create_groups_by_position(segments, group_size)
        result: list[dict[str, Any]] = []
        for grp in grouped_panels:
            indices = [
                panel_to_index[seg["panelId"]]
                for seg in grp
                if seg["panelId"] in panel_to_index
            ]
            if indices:
                result.append({"name": "", "indices": indices})
        return result

    async def _async_preview_groups_on_device(self) -> list[str]:
        """Light up every group in a distinct color on the physical Nanoleaf."""
        segments = self._segments or []
        if not segments:
            raise CannotConnect

        german = self._is_german()
        groups = (
            self._groups
            if self._groups
            else self._compute_auto_groups(DEFAULT_GROUP_SIZE)
        )
        color_names = PREVIEW_COLOR_NAMES_DE if german else PREVIEW_COLOR_NAMES_EN

        panel_colors: dict[int, tuple[int, int, int]] = {
            seg["panelId"]: (0, 0, 0) for seg in segments
        }
        legend_lines: list[str] = []

        for g_idx, grp in enumerate(groups):
            color = PREVIEW_COLORS[g_idx % len(PREVIEW_COLORS)]
            c_name = color_names[g_idx % len(color_names)]
            for seg_idx in grp["indices"]:
                if 0 <= seg_idx < len(segments):
                    panel_colors[segments[seg_idx]["panelId"]] = color

            seg_nums = ", ".join(str(i + 1) for i in grp["indices"])
            legend_lines.append(
                f"- **{self._group_display_name(g_idx, grp)}** → **{c_name}**: "
                f"{'Segmente' if german else 'Segments'} {seg_nums}"
            )

        api = self._get_api()
        try:
            await self.hass.async_add_executor_job(
                api.set_multiple_panels,
                panel_colors,
                0,
                3.0,
                True,
            )
        except Exception as err:
            raise CannotConnect from err

        coordinator = self._get_coordinator()
        if coordinator is not None:
            coordinator.set_global_on(True)

        return legend_lines

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Show the main options menu."""
        await self._async_ensure_initialized()

        menu_options: list[str] = []
        if self._dirty:
            menu_options.append("save")

        if self._segments:
            menu_options.extend(["identify", "add_group"])
            if self._groups:
                menu_options.append("select_group")
            menu_options.extend(["preview_groups", "auto_group"])
        else:
            menu_options.append("reload_segments")

        menu_options.append("settings")
        if not self._dirty:
            menu_options.append("save")

        return self.async_show_menu(
            step_id="init",
            menu_options=menu_options,
            description_placeholders={"summary": self._build_init_summary()},
        )

    async def async_step_reload_segments(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Retry fetching segments from the Nanoleaf device."""
        await self._async_load_segments()
        return await self.async_step_init()

    async def async_step_identify(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Test and identify individual segments directly on the Nanoleaf device."""
        await self._async_ensure_initialized()
        german = self._is_german()
        segments = self._segments or []
        errors: dict[str, str] = {}

        if not segments:
            return await self.async_step_init()

        if user_input is not None:
            action = user_input.get("action", "next")
            raw_color = user_input.get("color") or self._test_color
            if isinstance(raw_color, (list, tuple)) and len(raw_color) >= 3:
                self._test_color = [int(c) for c in raw_color[:3]]
            color_tuple = (
                self._test_color[0],
                self._test_color[1],
                self._test_color[2],
            )
            picked = [
                int(x)
                for x in (user_input.get("segments") or [])
                if 0 <= int(x) < len(segments)
            ]

            if action == "back":
                return await self.async_step_init()

            if action == "create_group_from_selected":
                target = picked or [
                    i for i in self._last_highlighted if 0 <= i < len(segments)
                ]
                if not target:
                    errors["segments"] = "no_segments_selected"
                else:
                    self._draft_indices = sorted(set(target))
                    return await self.async_step_add_group()

            elif action == "all_off":
                try:
                    await self._async_turn_off_test_lights()
                    self._last_identify_action = "next"
                except CannotConnect:
                    errors["base"] = "cannot_connect"

            elif action == "next":
                if self._last_highlighted:
                    self._test_index = (self._last_highlighted[-1] + 1) % len(segments)
                else:
                    self._test_index = 0
                try:
                    await self._async_highlight_indices([self._test_index], color_tuple)
                    self._last_identify_action = "next"
                except CannotConnect:
                    errors["base"] = "cannot_connect"

            elif action == "prev":
                if self._last_highlighted:
                    self._test_index = (self._last_highlighted[0] - 1) % len(segments)
                else:
                    self._test_index = len(segments) - 1
                try:
                    await self._async_highlight_indices([self._test_index], color_tuple)
                    self._last_identify_action = "prev"
                except CannotConnect:
                    errors["base"] = "cannot_connect"

            elif action == "selected":
                if not picked:
                    errors["segments"] = "no_segments_selected"
                else:
                    try:
                        await self._async_highlight_indices(picked, color_tuple)
                        self._test_index = picked[-1]
                        self._last_identify_action = "selected"
                    except CannotConnect:
                        errors["base"] = "cannot_connect"

        if self._last_highlighted:
            active_parts = [
                f"Segment {i + 1} (ID {segments[i]['panelId']}, "
                f"{_describe_segment_position(segments[i], segments, german)})"
                for i in self._last_highlighted
                if 0 <= i < len(segments)
            ]
            active_text = ", ".join(active_parts)
        else:
            active_text = "Keine" if german else "None"

        action_options = [
            selector.SelectOptionDict(
                value="next",
                label=(
                    "Nächstes Segment einzeln testen (+1)"
                    if german
                    else "Test next segment (+1)"
                ),
            ),
            selector.SelectOptionDict(
                value="prev",
                label=(
                    "Vorheriges Segment einzeln testen (-1)"
                    if german
                    else "Test previous segment (-1)"
                ),
            ),
            selector.SelectOptionDict(
                value="selected",
                label=(
                    "Ausgewählte Segmente aufleuchten lassen"
                    if german
                    else "Light up selected segments"
                ),
            ),
            selector.SelectOptionDict(
                value="create_group_from_selected",
                label=(
                    "Ausgewählte Segmente als neue Gruppe übernehmen"
                    if german
                    else "Create new group from selected segments"
                ),
            ),
            selector.SelectOptionDict(
                value="all_off",
                label=(
                    "Test-Beleuchtung ausschalten"
                    if german
                    else "Turn off test lighting"
                ),
            ),
            selector.SelectOptionDict(
                value="back",
                label="Zurück zum Hauptmenü" if german else "Back to main menu",
            ),
        ]

        default_selected = [
            str(i) for i in self._last_highlighted if 0 <= i < len(segments)
        ]

        return self.async_show_form(
            step_id="identify",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        "action", default=self._last_identify_action
                    ): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=action_options,
                            multiple=False,
                            mode=selector.SelectSelectorMode.LIST,
                        )
                    ),
                    vol.Optional(
                        "segments", default=default_selected
                    ): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=self._segment_select_options(),
                            multiple=True,
                            mode=selector.SelectSelectorMode.LIST,
                        )
                    ),
                    vol.Optional(
                        "color", default=list(self._test_color)
                    ): selector.ColorRGBSelector(),
                }
            ),
            errors=errors,
            description_placeholders={"active_segments": active_text},
        )

    async def async_step_add_group(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Create a new segment group with optional live testing."""
        await self._async_ensure_initialized()
        german = self._is_german()
        segments = self._segments or []
        errors: dict[str, str] = {}

        if not segments:
            return await self.async_step_init()

        default_name = ""
        default_indices = (
            list(self._draft_indices) if self._draft_indices is not None else []
        )
        default_action = "save"

        if user_input is not None:
            action = user_input.get("action", "save")
            group_name = str(user_input.get("group_name") or "").strip()
            picked = sorted(
                {
                    int(x)
                    for x in (user_input.get("segments") or [])
                    if 0 <= int(x) < len(segments)
                }
            )
            default_name = group_name
            default_indices = picked

            if action == "cancel":
                self._draft_indices = None
                return await self.async_step_init()

            if not picked:
                errors["segments"] = "no_segments_selected"
            elif action == "test":
                try:
                    await self._async_highlight_indices(
                        picked,
                        (
                            self._test_color[0],
                            self._test_color[1],
                            self._test_color[2],
                        ),
                    )
                    default_action = "save"
                except CannotConnect:
                    errors["base"] = "cannot_connect"
            elif action == "save":
                assert self._groups is not None
                self._groups.append({"name": group_name, "indices": picked})
                self._create_groups = True
                self._dirty = True
                self._draft_indices = None
                return await self.async_step_init()

        action_options = [
            selector.SelectOptionDict(
                value="save",
                label="Gruppe speichern & zurück" if german else "Save group & return",
            ),
            selector.SelectOptionDict(
                value="test",
                label=(
                    "Auswahl auf Nanoleaf testen"
                    if german
                    else "Test selection on Nanoleaf"
                ),
            ),
            selector.SelectOptionDict(
                value="cancel",
                label="Abbrechen" if german else "Cancel",
            ),
        ]

        return self.async_show_form(
            step_id="add_group",
            data_schema=vol.Schema(
                {
                    vol.Optional("group_name", default=default_name): selector.TextSelector(),
                    vol.Optional(
                        "segments", default=[str(i) for i in default_indices]
                    ): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=self._segment_select_options(),
                            multiple=True,
                            mode=selector.SelectSelectorMode.LIST,
                        )
                    ),
                    vol.Required(
                        "action", default=default_action
                    ): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=action_options,
                            multiple=False,
                            mode=selector.SelectSelectorMode.LIST,
                        )
                    ),
                }
            ),
            errors=errors,
            description_placeholders={
                "group_number": str(len(self._groups or []) + 1),
            },
        )

    async def async_step_select_group(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Select an existing group to edit, test, or delete."""
        await self._async_ensure_initialized()
        german = self._is_german()
        groups = self._groups or []
        errors: dict[str, str] = {}

        if not groups:
            return await self.async_step_init()

        if user_input is not None:
            action = user_input.get("action", "edit")
            if action == "back":
                return await self.async_step_init()

            raw_idx = user_input.get("group_index", "0")
            grp_idx = int(raw_idx) if str(raw_idx).isdigit() else 0
            if not 0 <= grp_idx < len(groups):
                grp_idx = 0

            if action == "edit":
                self._editing_group_idx = grp_idx
                self._last_select_group_action = "edit"
                return await self.async_step_edit_group()

            if action == "test":
                try:
                    await self._async_highlight_indices(
                        groups[grp_idx]["indices"],
                        (
                            self._test_color[0],
                            self._test_color[1],
                            self._test_color[2],
                        ),
                    )
                    self._last_select_group_action = "test"
                except CannotConnect:
                    errors["base"] = "cannot_connect"

            elif action == "delete":
                groups.pop(grp_idx)
                self._dirty = True
                if not groups:
                    return await self.async_step_init()

        group_options = [
            selector.SelectOptionDict(
                value=str(g_idx),
                label=(
                    f"{self._group_display_name(g_idx, grp)}: "
                    f"{'Segmente' if german else 'Segments'} "
                    f"{', '.join(str(i + 1) for i in grp['indices'])}"
                ),
            )
            for g_idx, grp in enumerate(groups)
        ]

        action_options = [
            selector.SelectOptionDict(
                value="edit",
                label="Gruppe bearbeiten" if german else "Edit group",
            ),
            selector.SelectOptionDict(
                value="test",
                label=(
                    "Gruppe auf Nanoleaf aufleuchten lassen"
                    if german
                    else "Highlight group on Nanoleaf"
                ),
            ),
            selector.SelectOptionDict(
                value="delete",
                label="Gruppe löschen" if german else "Delete group",
            ),
            selector.SelectOptionDict(
                value="back",
                label="Zurück zum Hauptmenü" if german else "Back to main menu",
            ),
        ]

        return self.async_show_form(
            step_id="select_group",
            data_schema=vol.Schema(
                {
                    vol.Required("group_index", default="0"): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=group_options,
                            multiple=False,
                            mode=selector.SelectSelectorMode.LIST,
                        )
                    ),
                    vol.Required(
                        "action", default=self._last_select_group_action
                    ): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=action_options,
                            multiple=False,
                            mode=selector.SelectSelectorMode.LIST,
                        )
                    ),
                }
            ),
            errors=errors,
        )

    async def async_step_edit_group(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Edit an existing segment group."""
        await self._async_ensure_initialized()
        german = self._is_german()
        segments = self._segments or []
        groups = self._groups or []
        errors: dict[str, str] = {}

        if (
            self._editing_group_idx is None
            or not 0 <= self._editing_group_idx < len(groups)
        ):
            return await self.async_step_init()

        current_group = groups[self._editing_group_idx]
        default_name = current_group["name"]
        default_indices = list(current_group["indices"])
        default_action = "save"

        if user_input is not None:
            action = user_input.get("action", "save")
            group_name = str(user_input.get("group_name") or "").strip()
            picked = sorted(
                {
                    int(x)
                    for x in (user_input.get("segments") or [])
                    if 0 <= int(x) < len(segments)
                }
            )
            default_name = group_name
            default_indices = picked

            if action == "cancel":
                self._editing_group_idx = None
                return await self.async_step_init()

            if action == "delete":
                groups.pop(self._editing_group_idx)
                self._editing_group_idx = None
                self._dirty = True
                return await self.async_step_init()

            if not picked:
                errors["segments"] = "no_segments_selected"
            elif action == "test":
                try:
                    await self._async_highlight_indices(
                        picked,
                        (
                            self._test_color[0],
                            self._test_color[1],
                            self._test_color[2],
                        ),
                    )
                    default_action = "save"
                except CannotConnect:
                    errors["base"] = "cannot_connect"
            elif action == "save":
                groups[self._editing_group_idx] = {
                    "name": group_name,
                    "indices": picked,
                }
                self._create_groups = True
                self._dirty = True
                self._editing_group_idx = None
                return await self.async_step_init()

        action_options = [
            selector.SelectOptionDict(
                value="save",
                label="Änderungen übernehmen" if german else "Apply changes",
            ),
            selector.SelectOptionDict(
                value="test",
                label=(
                    "Auswahl auf Nanoleaf testen"
                    if german
                    else "Test selection on Nanoleaf"
                ),
            ),
            selector.SelectOptionDict(
                value="delete",
                label="Gruppe löschen" if german else "Delete group",
            ),
            selector.SelectOptionDict(
                value="cancel",
                label="Abbrechen" if german else "Cancel",
            ),
        ]

        return self.async_show_form(
            step_id="edit_group",
            data_schema=vol.Schema(
                {
                    vol.Optional(
                        "group_name", default=default_name
                    ): selector.TextSelector(),
                    vol.Optional(
                        "segments", default=[str(i) for i in default_indices]
                    ): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=self._segment_select_options(),
                            multiple=True,
                            mode=selector.SelectSelectorMode.LIST,
                        )
                    ),
                    vol.Required(
                        "action", default=default_action
                    ): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=action_options,
                            multiple=False,
                            mode=selector.SelectSelectorMode.LIST,
                        )
                    ),
                }
            ),
            errors=errors,
            description_placeholders={
                "group_label": self._group_display_name(
                    self._editing_group_idx, current_group
                ),
            },
        )

    async def async_step_preview_groups(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Preview all configured (or automatic) groups simultaneously in distinct colors."""
        await self._async_ensure_initialized()
        german = self._is_german()
        errors: dict[str, str] = {}
        legend_lines: list[str] = []

        if user_input is not None:
            action = user_input.get("action", "back")
            if action == "all_off":
                try:
                    await self._async_turn_off_test_lights()
                except CannotConnect:
                    errors["base"] = "cannot_connect"
            return await self.async_step_init()

        try:
            legend_lines = await self._async_preview_groups_on_device()
        except CannotConnect:
            errors["base"] = "cannot_connect"

        legend = (
            "\n".join(legend_lines)
            if legend_lines
            else ("Keine Gruppen vorhanden." if german else "No groups available.")
        )

        action_options = [
            selector.SelectOptionDict(
                value="back",
                label="Zurück zum Hauptmenü" if german else "Back to main menu",
            ),
            selector.SelectOptionDict(
                value="all_off",
                label=(
                    "Test-Beleuchtung ausschalten & zurück"
                    if german
                    else "Turn off test lighting & return"
                ),
            ),
        ]

        return self.async_show_form(
            step_id="preview_groups",
            data_schema=vol.Schema(
                {
                    vol.Required("action", default="back"): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=action_options,
                            multiple=False,
                            mode=selector.SelectSelectorMode.LIST,
                        )
                    ),
                }
            ),
            errors=errors,
            description_placeholders={"legend": legend},
        )

    async def async_step_auto_group(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Generate editable groups automatically or revert to automatic mode."""
        await self._async_ensure_initialized()
        german = self._is_german()
        segments = self._segments or []

        if not segments:
            return await self.async_step_init()

        if user_input is not None:
            mode = user_input.get("mode", "generate_editable")
            group_size = max(1, int(user_input.get("group_size", DEFAULT_GROUP_SIZE)))

            if mode == "cancel":
                return await self.async_step_init()

            if mode == "generate_editable":
                self._groups = self._compute_auto_groups(group_size)
                self._create_groups = True
                self._dirty = True
                return await self.async_step_init()

            if mode == "clear_manual":
                self._groups = []
                self._dirty = True
                return await self.async_step_init()

        mode_options = [
            selector.SelectOptionDict(
                value="generate_editable",
                label=(
                    "Automatische Gruppen als Vorlage erzeugen (bearbeitbar)"
                    if german
                    else "Generate automatic groups as editable template"
                ),
            ),
            selector.SelectOptionDict(
                value="clear_manual",
                label=(
                    "Manuelle Gruppen löschen (Standard-Automatik verwenden)"
                    if german
                    else "Clear manual groups (use default automatic grouping)"
                ),
            ),
            selector.SelectOptionDict(
                value="cancel",
                label="Abbrechen" if german else "Cancel",
            ),
        ]

        return self.async_show_form(
            step_id="auto_group",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        "group_size", default=DEFAULT_GROUP_SIZE
                    ): selector.NumberSelector(
                        selector.NumberSelectorConfig(
                            min=1,
                            max=max(1, len(segments)),
                            step=1,
                            mode=selector.NumberSelectorMode.BOX,
                        )
                    ),
                    vol.Required(
                        "mode", default="generate_editable"
                    ): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=mode_options,
                            multiple=False,
                            mode=selector.SelectSelectorMode.LIST,
                        )
                    ),
                }
            ),
        )

    async def async_step_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Configure general group options."""
        await self._async_ensure_initialized()

        if user_input is not None:
            new_create = bool(user_input.get(CONF_CREATE_GROUPS, True))
            if new_create != self._create_groups:
                self._create_groups = new_create
                self._dirty = True
            return await self.async_step_init()

        return self.async_show_form(
            step_id="settings",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_CREATE_GROUPS, default=bool(self._create_groups)
                    ): selector.BooleanSelector(),
                }
            ),
        )

    async def async_step_save(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Persist options and trigger config entry reload."""
        await self._async_ensure_initialized()
        groups = self._groups or []
        manual_groups = [grp["indices"] for grp in groups]
        group_names = [grp["name"] for grp in groups]

        return self.async_create_entry(
            title="",
            data={
                CONF_CREATE_GROUPS: bool(self._create_groups),
                CONF_MANUAL_GROUPS: manual_groups,
                CONF_GROUP_NAMES: group_names if any(group_names) else [],
            },
        )
