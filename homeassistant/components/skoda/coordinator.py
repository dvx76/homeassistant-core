"""DataUpdateCoordinator for the Škoda integration."""

from dataclasses import dataclass
from datetime import timedelta
import logging
from typing import TYPE_CHECKING, override

from skoda_public_api.api_layer.exceptions import (
    OpenApiAuthenticationError,
    OpenApiError,
)
from skoda_public_api.api_layer.open_api_client import OpenAPIClient

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import DOMAIN, ISSUE_API_KEY_EXPIRING, ISSUE_API_KEY_EXPIRING_SOON

if TYPE_CHECKING:
    from skoda_public_api.models.vehicle import VehicleResponse

_LOGGER = logging.getLogger(__name__)

UPDATE_INTERVAL = timedelta(minutes=5)

EXPIRY_WARNING = timedelta(days=30)
EXPIRY_LAST_WARNING = timedelta(days=7)


@dataclass
class SkodaState:
    """Vehicle state model reflecting OpenAPI status."""

    vin: str
    vehicle_response: VehicleResponse


class SkodaUpdateCoordinator(DataUpdateCoordinator[SkodaState]):
    """Central coordinator for fetching and managing vehicle data updates."""

    config_entry: SkodaConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: SkodaConfigEntry,
        client: OpenAPIClient,
        vin: str,
    ) -> None:
        """Initialize the Škoda coordinator."""
        self.openapi = client
        self.vin = vin

        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN}_{vin}",
            update_interval=UPDATE_INTERVAL,
        )

    @override
    async def _async_update_data(self) -> SkodaState:
        """Fetch the latest vehicle state from the API."""
        try:
            vehicle_openapi_resp = await self.openapi.get_vehicle(self.vin)
        except OpenApiAuthenticationError as err:
            raise ConfigEntryAuthFailed(
                f"Authentication failed for VIN {self.vin}. API key may be invalid or expired: {err}"
            ) from err
        except OpenApiError as err:
            raise UpdateFailed(
                f"Error communicating with Škoda API for VIN {self.vin}: {err}"
            ) from err

        self._async_update_expiry_issues()
        return SkodaState(
            vin=self.vin,
            vehicle_response=vehicle_openapi_resp,
        )

    def _async_update_expiry_issues(self) -> None:
        """Warn ahead of the API key expiring."""
        if (header := self.openapi.api_key_expires_at) is None:
            return
        try:
            expires_at = dt_util.as_utc(
                dt_util.parse_datetime(header, raise_on_error=True)
            )
        except ValueError, OverflowError:
            _LOGGER.debug("Unexpected API key expiry header: %s", header)
            return

        remaining = expires_at - dt_util.utcnow()
        if remaining > EXPIRY_WARNING:
            return

        entry = self.config_entry
        if remaining > EXPIRY_LAST_WARNING:
            key, severity = ISSUE_API_KEY_EXPIRING, ir.IssueSeverity.WARNING
        else:
            key, severity = ISSUE_API_KEY_EXPIRING_SOON, ir.IssueSeverity.ERROR
            ir.async_delete_issue(
                self.hass, DOMAIN, f"{ISSUE_API_KEY_EXPIRING}_{entry.entry_id}"
            )
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            f"{key}_{entry.entry_id}",
            config_entry_id=entry.entry_id,
            data={"entry_id": entry.entry_id},
            is_fixable=True,
            severity=severity,
            translation_key=key,
            translation_placeholders={
                "name": entry.title,
                "expires": dt_util.as_local(expires_at).date().isoformat(),
            },
        )


@dataclass
class SkodaData:
    """Runtime data stored in ConfigEntry."""

    openapi: OpenAPIClient
    coordinator: SkodaUpdateCoordinator
    vin: str


type SkodaConfigEntry = ConfigEntry[SkodaData]
