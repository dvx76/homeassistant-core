"""Test the Škoda repairs."""

from datetime import timedelta
from unittest.mock import AsyncMock

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant.components.repairs import (
    process_repair_fix_flow,
    start_repair_fix_flow,
)
from pytest_homeassistant.typing import ClientSessionGenerator

from homeassistant.components.skoda.const import DOMAIN
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.const import CONF_API_KEY
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component

from . import setup_integration

NOW = "2026-12-01T12:00:00+00:00"


def _active_issues(
    issue_registry: ir.IssueRegistry, entry: MockConfigEntry
) -> dict[str, ir.IssueSeverity | None]:
    return {
        issue_id.removesuffix(f"_{entry.entry_id}"): issue.severity
        for (domain, issue_id), issue in issue_registry.issues.items()
        if domain == DOMAIN
    }


@pytest.mark.freeze_time(NOW)
@pytest.mark.parametrize(
    ("expires_at", "expected"),
    [
        pytest.param(None, {}, id="no_header"),
        pytest.param("2027-01-01T12:00:00.001Z", {}, id="more_than_30_days"),
        pytest.param(
            "2026-12-31T12:00:00.000Z",
            {"api_key_expiring": ir.IssueSeverity.WARNING},
            id="exactly_30_days",
        ),
        pytest.param(
            "2026-12-09T12:00:00+00:00",
            {"api_key_expiring": ir.IssueSeverity.WARNING},
            id="8_days",
        ),
        pytest.param(
            "2026-12-08T12:00:00+00:00",
            {"api_key_expiring_soon": ir.IssueSeverity.ERROR},
            id="exactly_7_days",
        ),
        pytest.param(
            "2026-12-08T13:00:00+01:00",
            {"api_key_expiring_soon": ir.IssueSeverity.ERROR},
            id="7_days_other_offset",
        ),
        pytest.param("not a date", {}, id="unparsable_header"),
        pytest.param("2026-13-01T12:00:00.000Z", {}, id="invalid_date"),
        pytest.param("9999-12-31T23:59:59-05:00", {}, id="out_of_range_date"),
    ],
)
async def test_expiry_issues(
    hass: HomeAssistant,
    issue_registry: ir.IssueRegistry,
    mock_config_entry: MockConfigEntry,
    mock_skoda_client: AsyncMock,
    expires_at: str | None,
    expected: dict[str, ir.IssueSeverity],
) -> None:
    """Test which expiry issue is raised for the remaining key lifetime."""
    mock_skoda_client.api_key_expires_at = expires_at

    await setup_integration(hass, mock_config_entry)

    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert _active_issues(issue_registry, mock_config_entry) == expected


@pytest.mark.freeze_time(NOW)
async def test_expiry_issues_follow_updates(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    issue_registry: ir.IssueRegistry,
    mock_config_entry: MockConfigEntry,
    mock_skoda_client: AsyncMock,
) -> None:
    """Test the issues move to the last warning and go away after reauth."""
    mock_skoda_client.api_key_expires_at = "2026-12-09T13:00:00+00:00"
    await setup_integration(hass, mock_config_entry)

    issue = issue_registry.async_get_issue(
        DOMAIN, f"api_key_expiring_{mock_config_entry.entry_id}"
    )
    assert issue is not None
    assert issue.translation_placeholders == {
        "name": "Škoda Enyaq Coupé",
        "expires": "2026-12-09",
    }
    ir.async_ignore_issue(hass, DOMAIN, issue.issue_id, True)

    # One day later the key expires within a week, which an ignored warning
    # must not hide
    freezer.tick(timedelta(days=1, hours=2))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    assert _active_issues(issue_registry, mock_config_entry) == {
        "api_key_expiring_soon": ir.IssueSeverity.ERROR
    }
    soon = issue_registry.async_get_issue(
        DOMAIN, f"api_key_expiring_soon_{mock_config_entry.entry_id}"
    )
    assert soon is not None
    assert soon.dismissed_version is None

    # Entering a new key through reauth clears the issue right away
    mock_skoda_client.api_key_expires_at = "2027-12-01T12:00:00.000Z"
    result = await mock_config_entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: "new-api-key"}
    )
    assert result["reason"] == "reauth_successful"
    assert _active_issues(issue_registry, mock_config_entry) == {}


@pytest.mark.freeze_time(NOW)
async def test_expiry_issues_removed_with_entry(
    hass: HomeAssistant,
    issue_registry: ir.IssueRegistry,
    mock_config_entry: MockConfigEntry,
    mock_skoda_client: AsyncMock,
) -> None:
    """Test the issues are removed together with the config entry."""
    mock_skoda_client.api_key_expires_at = "2026-12-09T12:00:00+00:00"
    await setup_integration(hass, mock_config_entry)
    assert _active_issues(issue_registry, mock_config_entry)

    await hass.config_entries.async_remove(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    assert _active_issues(issue_registry, mock_config_entry) == {}


@pytest.mark.freeze_time(NOW)
@pytest.mark.parametrize(
    "expires_at",
    [
        pytest.param("2026-12-20T12:00:00+00:00", id="api_key_expiring"),
        pytest.param("2026-12-04T12:00:00+00:00", id="api_key_expiring_soon"),
    ],
)
async def test_fix_flow_starts_reauth(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    mock_config_entry: MockConfigEntry,
    mock_skoda_client: AsyncMock,
    expires_at: str,
    request: pytest.FixtureRequest,
) -> None:
    """Test the fix flow starts reauthentication for the entry."""
    mock_skoda_client.api_key_expires_at = expires_at
    await setup_integration(hass, mock_config_entry)
    assert await async_setup_component(hass, "repairs", {})
    client = await hass_client()
    issue_id = f"{request.node.callspec.id}_{mock_config_entry.entry_id}"

    data = await start_repair_fix_flow(client, DOMAIN, issue_id)
    assert data["step_id"] == "confirm"
    assert data["description_placeholders"]["name"] == "Škoda Enyaq Coupé"
    assert not any(mock_config_entry.async_get_active_flows(hass, {SOURCE_REAUTH}))

    data = await process_repair_fix_flow(client, data["flow_id"])
    assert data["type"] == "create_entry"
    await hass.async_block_till_done()

    assert any(mock_config_entry.async_get_active_flows(hass, {SOURCE_REAUTH}))
