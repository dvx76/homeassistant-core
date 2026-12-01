"""Repairs for the Škoda integration."""

from typing import TYPE_CHECKING, override

from homeassistant.components.repairs import ConfirmRepairFlow, RepairsFlowResult
from homeassistant.core import HomeAssistant


class ApiKeyExpiringRepairFlow(ConfirmRepairFlow):
    """Start reauthentication so the user can enter a new API key."""

    def __init__(self, entry_id: str) -> None:
        """Initialize the repair flow."""
        self._entry_id = entry_id

    @override
    async def async_step_confirm(
        self, user_input: dict[str, str] | None = None
    ) -> RepairsFlowResult:
        """Start reauthentication once the user confirms."""
        if user_input is not None:
            entry = self.hass.config_entries.async_get_known_entry(self._entry_id)
            entry.async_start_reauth(self.hass)
        return await super().async_step_confirm(user_input)


async def async_create_fix_flow(
    hass: HomeAssistant,
    issue_id: str,
    data: dict[str, str | int | float | None] | None,
) -> ApiKeyExpiringRepairFlow:
    """Create the fix flow for an expiring API key."""
    if TYPE_CHECKING:
        assert data is not None
    return ApiKeyExpiringRepairFlow(str(data["entry_id"]))
