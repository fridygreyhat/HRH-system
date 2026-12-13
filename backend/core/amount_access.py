"""Who may see what a provider is paid for Services.

The CTC In-Charge (and a facility in-charge) only confirms that the work happened at the facility. The amount is
for Finance: it is left out of everything the server sends them, not just hidden on screen."""
from copy import deepcopy

from .roles import FACILITY_IN_CHARGE, PROVIDER, SUPERVISOR

AMOUNT_BLIND_ROLES = frozenset({SUPERVISOR, FACILITY_IN_CHARGE})
# Money kept on a day's saved copy of its Services activity.
ACTIVITY_MONEY_KEYS = ("rate_value", "currency")


def sees_amounts(current, log=None) -> bool:
    """False for someone whose only reviewer roles are CTC In-Charge / facility in-charge.

    The provider still sees the estimate on their own timesheet; anyone who also holds another reviewer, finance or
    admin role keeps seeing amounts."""
    if getattr(current, "unrestricted", False):
        return True
    if log is not None and current.staff_id is not None and current.staff_id == log.staff_id:
        return True
    roles = set(current.roles)
    if not roles & AMOUNT_BLIND_ROLES:
        return True
    return bool(roles - AMOUNT_BLIND_ROLES - {PROVIDER})


def strip_activity(snapshot):
    """A day's activity copy without its daily rate (also on the extra services done that day)."""
    if not isinstance(snapshot, dict):
        return snapshot
    result = deepcopy(snapshot)
    for key in ACTIVITY_MONEY_KEYS:
        result.pop(key, None)
    for extra in result.get("additional_services") or []:
        if isinstance(extra, dict) and isinstance(extra.get("activity"), dict):
            for key in ACTIVITY_MONEY_KEYS:
                extra["activity"].pop(key, None)
    return result
