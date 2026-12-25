"""Support for Nanoleaf Lines individual segment lights."""
from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_RGB_COLOR,
    ATTR_TRANSITION,
    ColorMode,
    LightEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import scale_state_rgb
from .const import (
    CONF_CREATE_GROUPS,
    CONF_GROUP_NAMES,
    CONF_MANUAL_GROUPS,
    DEFAULT_GROUP_SIZE,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)


def _cleanup_stale_group_entities(
    hass: HomeAssistant,
    entry: ConfigEntry,
    group_entities: list[Any],
) -> None:
    """Remove obsolete group entities from the entity registry after reconfiguration."""
    try:
        from homeassistant.helpers import entity_registry as er
    except ImportError:
        return

    ent_reg = er.async_get(hass)
    current_unique_ids = {
        getattr(entity, "unique_id", None) or getattr(entity, "_attr_unique_id", None)
        for entity in group_entities
    }
    current_unique_ids.discard(None)
    group_prefix = f"{entry.entry_id}_group_"

    for reg_entry in er.async_entries_for_config_entry(ent_reg, entry.entry_id):
        if (
            reg_entry.unique_id
            and reg_entry.unique_id.startswith(group_prefix)
            and reg_entry.unique_id not in current_unique_ids
        ):
            ent_reg.async_remove(reg_entry.entity_id)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Nanoleaf Lines segments from a config entry."""
    domain_data = hass.data[DOMAIN][entry.entry_id]
    coordinator = domain_data["coordinator"]
    create_groups = entry.options.get(
        CONF_CREATE_GROUPS,
        domain_data.get("create_groups", True),
    )
    device_name = entry.data.get("name", "Nanoleaf Lines")
    
    # Get all segments from coordinator data
    segments = coordinator.data.get("segments", [])
    
    # Create segment entities
    entities = [
        NanoleafSegmentLight(coordinator, entry, segment, idx, device_name)
        for idx, segment in enumerate(segments)
    ]
    
    _LOGGER.info("Setting up %d Nanoleaf Lines segment lights", len(entities))
    
    # Create group entities if enabled
    group_entities = []
    if create_groups:
        from .group import NanoleafSegmentGroup, create_groups_by_position

        # Check for manual groups in options
        manual_groups = entry.options.get(CONF_MANUAL_GROUPS)
        group_names = entry.options.get(CONF_GROUP_NAMES, [])

        if manual_groups:
            groups = []
            resolved_names = []
            for idx, group_indices in enumerate(manual_groups):
                group_segments = [
                    segments[i] for i in group_indices if 0 <= i < len(segments)
                ]
                if group_segments:
                    groups.append(group_segments)
                    resolved_names.append(
                        group_names[idx] if idx < len(group_names) else None
                    )
        else:
            groups = create_groups_by_position(segments, DEFAULT_GROUP_SIZE)
            resolved_names = [None] * len(groups)

        group_entities = [
            NanoleafSegmentGroup(
                coordinator,
                entry,
                group_segments,
                idx,
                device_name,
                group_name=resolved_names[idx],
            )
            for idx, group_segments in enumerate(groups)
        ]

        _LOGGER.info("Setting up %d Nanoleaf Lines segment groups", len(group_entities))
        entities.extend(group_entities)

    _cleanup_stale_group_entities(hass, entry, group_entities)
    async_add_entities(entities)


class NanoleafSegmentLight(CoordinatorEntity, LightEntity):
    """Representation of a single Nanoleaf Lines segment."""

    _attr_has_entity_name = True
    _attr_color_mode = ColorMode.RGB
    _attr_supported_color_modes = {ColorMode.RGB}
    _attr_should_poll = True

    def __init__(
        self,
        coordinator,
        entry: ConfigEntry,
        segment: dict,
        index: int,
        device_name: str,
    ) -> None:
        """Initialize the segment light."""
        super().__init__(coordinator)
        
        self._segment = segment
        self._panel_id = segment["panelId"]
        self._index = index
        self._entry = entry
        self._device_name = device_name
        
        # Entity attributes
        self._attr_unique_id = f"{entry.entry_id}_segment_{self._panel_id}"
        self._attr_name = f"Segment {index + 1}"
        
        # Safe name for entity_id
        safe_name = device_name.lower().replace(" ", "_")
        self._attr_entity_id = f"light.{safe_name}_segment_{index + 1}"
        
        # Initialize state in coordinator store
        coordinator.get_or_init_entity_state(coordinator.segment_states, self._panel_id)

    @property
    def _segment_state(self) -> dict:
        """Get the state for this segment."""
        return self.coordinator.get_or_init_entity_state(
            self.coordinator.segment_states, self._panel_id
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
        return self._segment_state.get("is_on", True) and self.coordinator.is_global_on()

    @property
    def brightness(self) -> int:
        """Return the brightness of this light between 0..255."""
        return self._segment_state.get("brightness", 255)

    @property
    def rgb_color(self) -> tuple[int, int, int]:
        """Return the RGB color value."""
        return self._segment_state.get("rgb_color", (255, 255, 255))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return additional state attributes."""
        return {
            "panel_id": self._panel_id,
            "position_x": self._segment.get("x"),
            "position_y": self._segment.get("y"),
            "orientation": self._segment.get("o"),
            "shape_type": self._segment.get("shapeType"),
            "segment_index": self._index,
        }

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn on the light segment."""
        self.coordinator.prepare_turn_on(
            self.coordinator.segment_states,
            self._panel_id,
            brightness=kwargs.get(ATTR_BRIGHTNESS),
            rgb_color=kwargs.get(ATTR_RGB_COLOR),
        )

        transition = kwargs.get(ATTR_TRANSITION, 0)

        # Apply the color change
        await self._async_set_panel_color(transition)
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn off the light segment."""
        state = self._segment_state
        state["is_on"] = False

        if not self.coordinator.is_global_on():
            self.async_write_ha_state()
            return

        transition = kwargs.get(ATTR_TRANSITION, 0)

        if self.coordinator.all_off(self.coordinator.segment_states):
            await self.coordinator.async_turn_off_device()
        else:
            await self._async_set_panel_color(transition)
        self.async_write_ha_state()

    async def _async_set_panel_color(self, transition: float = 0) -> None:
        """Set the color of this specific panel using custom effect."""
        try:
            transition_time = int(transition * 10)
            all_segments = self.coordinator.data.get("segments", [])
            panel_colors: dict[int, tuple[int, int, int]] = {}

            for seg in all_segments:
                seg_panel_id = seg["panelId"]
                seg_state = self.coordinator.get_or_init_entity_state(
                    self.coordinator.segment_states, seg_panel_id
                )
                panel_colors[seg_panel_id] = scale_state_rgb(seg_state)

            await self.hass.async_add_executor_job(
                self.coordinator.api.set_multiple_panels,
                panel_colors,
                transition_time,
                5.0,
                True,
            )

            r, g, b = panel_colors.get(self._panel_id, (0, 0, 0))
            _LOGGER.debug(
                "Set panel %s to RGB(%d, %d, %d) with transition %d",
                self._panel_id, r, g, b, transition_time
            )

        except Exception as err:
            _LOGGER.error("Failed to set panel %s color: %s", self._panel_id, err)

