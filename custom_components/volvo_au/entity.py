"""Common entity base for Volvo C3."""

from __future__ import annotations

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import ota
from .const import DOMAIN
from .coordinator import VolvoCoordinator
from .powertrain import (
    capability,
    NO_CHARGING,
    has_charging,
    has_combustion_engine,
    reports_charge_port,
    supports_engine_remote_start,
)


class VolvoEntity(CoordinatorEntity[VolvoCoordinator]):
    """Common base — every entity shares one DeviceInfo per VIN."""

    _attr_has_entity_name = True
    # True for entities that only make sense on a car with a combustion engine (diesel, petrol or hybrid).
    requires_combustion_engine = False
    # True for entities that need the car's own "supports engine remote start" flag.
    requires_engine_remote_start = False
    # Name of a flag in the car's own record (``supportsFlash``, ``reportsTyrePressure``, ...). The entity is
    # hidden when the car says that flag is false.
    requires_capability: str | None = None
    # Name of a snapshot section (``pre_cleaning``, ``amp_limit``, ...). The entity is hidden when the first poll
    # found that section empty, which catches cars that do not say they lack a feature but have no data for it.
    requires_data: str | None = None
    # True for the charge port status, which electric XC40/C40s never update (see powertrain.reports_charge_port).
    requires_charge_port_status = False
    # True for battery and charging entities, hidden on a car without a charging plug (see powertrain.has_charging).
    requires_charging = False

    def __init__(self, coordinator: VolvoCoordinator) -> None:
        super().__init__(coordinator)
        self._vin = coordinator.client.vin

    @property
    def device_info(self) -> DeviceInfo:
        """Build device info from the real model/registration where we have
        it (fetched from /car-information/car during setup — see
        config_flow.py), falling back gracefully for entries configured
        before this data was persisted.
        """
        coordinator = self.coordinator
        vin = self._vin
        model = coordinator.model_name or "Volvo EV"
        model_display = f"{model} ({coordinator.model_year})" if coordinator.model_year else model

        # Model + last 6 of the VIN: stable, so entity IDs never depend on the plate.
        name_parts = [model, f"({vin[-6:]})"]

        # The installed version, not the one an update offers.
        data = coordinator.data or {}
        record = (data.get("software_installed") or {}).get("version")
        sw_version = ota.installed_version(data.get("software_info"), coordinator.car_info, None, record)

        return DeviceInfo(
            identifiers={(DOMAIN, vin)},
            name=" ".join(name_parts),
            manufacturer="Volvo",
            model=model_display,
            serial_number=vin,
            sw_version=sw_version,
        )


def _is_gated(entity: VolvoEntity) -> bool:
    return bool(
        entity.requires_combustion_engine
        or entity.requires_engine_remote_start
        or entity.requires_capability
        or entity.requires_data
        or entity.requires_charge_port_status
        or entity.requires_charging
    )


def _is_unsupported(entity: VolvoEntity, car: dict | None, no_data: frozenset[str] = frozenset()) -> bool:
    """True when the car's own record says this entity's feature is not there, or the first poll had no data for it."""
    if entity.requires_data and entity.requires_data in no_data:
        return True
    if entity.requires_combustion_engine and has_combustion_engine(car) is False:
        return True
    if entity.requires_engine_remote_start and supports_engine_remote_start(car) is False:
        return True
    if entity.requires_charge_port_status and reports_charge_port(car) is False:
        return True
    if entity.requires_charging and (has_charging(car) is False or NO_CHARGING in no_data):
        return True
    return bool(entity.requires_capability) and capability(car, entity.requires_capability) is False


@callback
def async_gate_unsupported(
    hass: HomeAssistant, coordinator: VolvoCoordinator, domain: str, entities: list[VolvoEntity]
) -> list[VolvoEntity]:
    """Drop entities for features the car says it does not have, and disable them in the registry.

    Uses the car's own record from ``/car-information/car``: an engine type of electric, a ``false``
    capability flag (for example ``reportsTyrePressure``) or ``supportsEngineRemoteStart: false``.
    Dropped entities carry ``disabled_by=INTEGRATION`` and come back by themselves if the car later
    says it supports the feature. Entities the user disabled are left alone. A flag the car does not
    report, or a record that could not be read, keeps everything.
    """
    registry = er.async_get(hass)
    kept: list[VolvoEntity] = []
    for entity in entities:
        if not _is_gated(entity):
            kept.append(entity)
            continue
        unsupported = _is_unsupported(entity, coordinator.car_info, getattr(coordinator, "no_data_sections", frozenset()))
        entity_id = registry.async_get_entity_id(domain, DOMAIN, entity.unique_id)
        entry = registry.async_get(entity_id) if entity_id else None
        if not unsupported:
            if entry is not None and entry.disabled_by is er.RegistryEntryDisabler.INTEGRATION:
                registry.async_update_entity(entity_id, disabled_by=None)
            kept.append(entity)
        elif entry is not None and entry.disabled_by is None:
            registry.async_update_entity(entity_id, disabled_by=er.RegistryEntryDisabler.INTEGRATION)
    return kept


@callback
def async_remove_registered_entities(hass: HomeAssistant, domain: str, unique_ids: list[str]) -> None:
    """Remove registry entries for entities this integration no longer provides."""
    registry = er.async_get(hass)
    for unique_id in unique_ids:
        entity_id = registry.async_get_entity_id(domain, DOMAIN, unique_id)
        if entity_id is not None:
            registry.async_remove(entity_id)


class ClimateTimerSlotEntity:
    """Mixin for a parking climate timer slot (switch or calendar): named after its timer, hidden while empty.

    The name follows the timer, as the app lists timers by time and days ("Climate 07:00 Mon–Fri"); the entity ID
    stays the slot's (``climate_timer_3``), so automations keep working when the timer changes. An empty slot is hidden
    rather than disabled, so the set_climate_timer action can still fill it, and is shown again once it holds a timer.
    A slot the user hid themselves is left alone. Put it before the entity base classes.
    """

    _slot: int
    _slot_object_id: str

    def _slot_name(self) -> str:
        raise NotImplementedError

    def _slot_empty(self) -> bool | None:
        """Whether the slot is empty; None while the timers haven't been read."""
        raise NotImplementedError

    @property
    def name(self) -> str:
        return self._slot_name()

    @property
    def suggested_object_id(self) -> str:
        return self._slot_object_id

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()  # type: ignore[misc]
        self._sync_slot_hidden()

    @callback
    def _handle_coordinator_update(self) -> None:
        self._sync_slot_hidden()
        super()._handle_coordinator_update()  # type: ignore[misc]

    @callback
    def _sync_slot_hidden(self) -> None:
        entry = getattr(self, "registry_entry", None)
        empty = self._slot_empty()
        if empty is None or entry is None or entry.hidden_by not in (None, er.RegistryEntryHider.INTEGRATION):
            return
        wanted = er.RegistryEntryHider.INTEGRATION if empty else None
        if entry.hidden_by != wanted:
            er.async_get(self.hass).async_update_entity(entry.entity_id, hidden_by=wanted)  # type: ignore[attr-defined]
