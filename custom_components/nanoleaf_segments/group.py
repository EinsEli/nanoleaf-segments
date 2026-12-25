"""Support for Nanoleaf Lines segment groups."""
from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_RGB_COLOR,
    ATTR_TRANSITION,
    ColorMode,
    LightEntity,
    DOMAIN as LIGHT_DOMAIN,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import scale_state_rgb
from .const import DOMAIN, DEFAULT_GROUP_SIZE

_LOGGER = logging.getLogger(__name__)


@callback
def async_describe_on_off_states(
    hass: HomeAssistant, registry: Any
) -> None:
    """Describe group on off states."""
    registry.on_off_states(LIGHT_DOMAIN, {STATE_ON}, STATE_ON, STATE_OFF)


# Store for tracking group states (kept empty; state lives on coordinator)
async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Nanoleaf Lines segment groups from a config entry."""
    coordinator = hass.data[DOMAIN][entry.entry_id]["coordinator"]
    device_name = entry.data.get("name", "Nanoleaf Lines")
    
    # Get all segments from coordinator data
    segments = coordinator.data.get("segments", [])
    
    # Create groups based on position/angle
    groups = create_groups_by_position(segments, DEFAULT_GROUP_SIZE)
    
    # Create group entities
    entities = [
        NanoleafSegmentGroup(coordinator, entry, group_segments, idx, device_name)
        for idx, group_segments in enumerate(groups)
    ]
    
    _LOGGER.info("Setting up %d Nanoleaf Lines segment groups", len(entities))
    async_add_entities(entities)


def create_groups_by_position(segments: list[dict], group_size: int) -> list[list[dict]]:
    """Create groups of segments based on their position."""
    # Sort by angle (computed in debug script)
    sorted_segments = sorted(segments, key=lambda s: s.get("angle_deg", 0))
    
    # Split into groups
    groups = []
    for i in range(0, len(sorted_segments), group_size):
        group = sorted_segments[i:i + group_size]
        groups.append(group)
    
    return groups


class NanoleafSegmentGroup(CoordinatorEntity, LightEntity):
    """Representation of a group of Nanoleaf Lines segments."""

    _attr_has_entity_name = True
    _attr_color_mode = ColorMode.RGB
    _attr_supported_color_modes = {ColorMode.RGB}
    _attr_should_poll = False

    def __init__(
        self,
        coordinator,
        entry: ConfigEntry,
        segments: list[dict],
        index: int,
        device_name: str,
        group_name: str | None = None,
    ) -> None:
        """Initialize the segment group."""
        super().__init__(coordinator)
        
        self._segments = segments
        self._panel_ids = [seg["panelId"] for seg in segments]
        self._index = index
        self._entry = entry
        self._device_name = device_name
        
        # Entity attributes
        cleaned_name = group_name.strip() if group_name else ""
        self._group_name = cleaned_name or f"Group {index + 1}"
        self._attr_unique_id = f"{entry.entry_id}_group_{index}"
        self._attr_name = self._group_name
        
        # Safe name for entity_id
        safe_name = device_name.lower().replace(" ", "_")
        self._attr_entity_id = f"light.{safe_name}_group_{index + 1}"
        
        # Initialize state in coordinator store
        coordinator.get_or_init_entity_state(coordinator.group_states, self._index)

    @property
    def _group_state(self) -> dict:
        """Get the state for this group."""
        return self.coordinator.get_or_init_entity_state(
            self.coordinator.group_states, self._index
        )

    @property
    def device_info(self) -> DeviceInfo:
        """Return device information about this Nanoleaf device."""
        return DeviceInfo(
            identifiers={(DOMAIN, self._entry.entry_id)},
            name=self._device_name,
            manufacturer="Nanoleaf",
            model="Lines",
        )

    @property
    def available(self) -> bool:
        """Return if entity is available."""
        return self.coordinator.last_update_success

    @property
    def is_on(self) -> bool:
        """Return true if light is on."""
        return self._group_state.get("is_on", True) and self.coordinator.is_global_on()

    @property
    def brightness(self) -> int:
        """Return the brightness of this light between 0..255."""
        return self._group_state.get("brightness", 255)

    @property
    def rgb_color(self) -> tuple[int, int, int]:
        """Return the RGB color value."""
        return self._group_state.get("rgb_color", (255, 255, 255))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return additional state attributes."""
        return {
            "panel_ids": self._panel_ids,
            "group_id": self._index,
            "group_name": self._group_name,
            "segment_count": len(self._segments),
        }

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn on the light group."""
        self.coordinator.prepare_turn_on(
            self.coordinator.group_states,
            self._index,
            brightness=kwargs.get(ATTR_BRIGHTNESS),
            rgb_color=kwargs.get(ATTR_RGB_COLOR),
        )

        transition = kwargs.get(ATTR_TRANSITION, 0)

        # Apply the color change to all segments in group
        await self._async_set_group_color(transition)
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn off the light group."""
        state = self._group_state
        state["is_on"] = False

        if not self.coordinator.is_global_on():
            self.async_write_ha_state()
            return

        transition = kwargs.get(ATTR_TRANSITION, 0)

        if self.coordinator.all_off(self.coordinator.group_states):
            await self.coordinator.async_turn_off_device()
        elif self.coordinator.api.external_control_enabled:
            await self._async_set_group_color(transition)
        self.async_write_ha_state()

    async def _async_set_group_color(self, transition: float = 0) -> None:
        """Set the color of panels in this group only (Ambilight optimized with UDP)."""
        try:
            r, g, b = scale_state_rgb(self._group_state)

            # Build panel_colors dict ONLY for this group's panels
            panel_colors = {panel_id: (r, g, b) for panel_id in self._panel_ids}

            # Ensure UDP External Control is enabled lazily on demand
            ext_ok = await self.coordinator.api.async_ensure_external_control(self.hass)
            if ext_ok:
                self.coordinator.api.set_multiple_panels_udp(panel_colors, smooth=True)
            else:
                await self.hass.async_add_executor_job(
                    self.coordinator.api.set_multiple_panels, panel_colors, 0
                )

            _LOGGER.debug(
                "Sent group %d (%d panels) to RGB(%d, %d, %d)",
                self._index, len(self._panel_ids), r, g, b
            )

        except Exception as err:
            _LOGGER.error("Failed to set group %d color: %s", self._index, err)

