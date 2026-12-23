"""Use newer Home Assistant features where the running release has them.

Temporary: remove once the minimum Home Assistant version reaches the release noted at
each item, at the latest with Home Assistant 2027.6. See AGENTS.md for the steps.
"""

from typing import Any

from homeassistant.helpers import issue_registry as ir, update_coordinator

# Since 2026.12: logged at info instead of error level.
UPDATE_FAILED_UNREACHABLE: type[update_coordinator.UpdateFailed] = getattr(
    update_coordinator, "UpdateFailedUnreachable", update_coordinator.UpdateFailed
)

# Since 2026.11: a linked repair issue follows its config entry.
CAN_LINK_ISSUES = hasattr(ir.IssueRegistry, "async_clear_config_entry")


def issue_entry_link(entry_id: str) -> dict[str, Any]:
    """Return the arguments that link a repair issue to its config entry."""
    return {"config_entry_id": entry_id} if CAN_LINK_ISSUES else {}
