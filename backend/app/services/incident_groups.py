"""Where the alerts of one correlation group go, and when a change of level goes on record.

Pure: no database and no clock. The caller reads the rows of ONE organization and passes them
in. Nothing here moves an alert that is already attached, merges incidents or closes one.

  group           one row as correlation.correlate returns it. Read: kind, root, level,
                  members (alert ids), planned.
  alerts          the group's alerts that no incident holds yet: id, device_id, metric,
                  fired_at. An alert a person detached is never passed.
  open_incidents  the organization's incidents that are not closed: id, state, opened_at,
                  last_activity_at, alerts ((device, metric) pairs, as incidents.assign takes
                  them) and alert_ids (the ids of the alerts attached).
"""

from app.services.correlation import LEVELS
from app.services.incidents import assign

# Level changes recorded for one incident. One more row then says the rest were not.
LIMIT = 20


def place(group, alerts, open_incidents) -> list[dict]:
    """One row for each alert, first fired first: alert_id, incident, role, reason.

    `incident` None is the one new incident this group opens. First match decides for all:
    an incident that already holds an alert of the group, then the rule for a single alert
    (incidents.assign) taken in order, then a new incident. A group that maintenance holds
    entirely opens none: its alerts are placed only where an incident already takes them.
    """
    if group["level"] not in LEVELS:
        raise ValueError("Unknown level")
    members = set(group["members"])
    ordered = sorted(alerts, key=lambda a: (a["fired_at"], str(a["id"])))
    if any(a["id"] not in members for a in ordered):
        raise ValueError("An alert is not a member of the group")
    if not ordered:
        return []

    def rows(incident, chosen=None, role=None, reason=None):
        return [
            dict(
                alert_id=a["id"],
                incident=incident,
                role=role if a is chosen else "symptom",
                reason=reason if a is chosen else "same_group",
            )
            for a in ordered
        ]

    holding = [i for i in open_incidents if members & set(i["alert_ids"])]
    if holding:
        return rows(min(holding, key=lambda i: (i["opened_at"], str(i["id"])))["id"])
    for alert in ordered:
        incident, role, reason = assign(alert, open_incidents, None)
        if incident is not None:
            return rows(incident, alert, role, reason)
    planned = group.get("planned")
    if group["level"] == "planned" and not planned["not_held"]:
        return []
    own = [a for a in ordered if group["kind"] == "device" and a["device_id"] == group["root"]]
    return rows(None, (own or ordered)[0], "trigger", "first")


def level_row(stored_level, level, recorded, rule_version) -> dict | None:
    """The system's action row for a verdict whose level is now `level`, or None.

    `stored_level` is the level saved before, None when no verdict was saved yet: the first
    is not a change. `recorded` is how many rows this function has already given for the
    incident, counted by the caller where it can read it. A level is a word of LEVELS and is
    recorded as that word: a held group is "planned", never the level it would have had.
    """
    for word in (stored_level, level):
        if word is not None and word not in LEVELS:
            raise ValueError("Unknown level")
    if level is None or stored_level is None or stored_level == level or recorded > LIMIT:
        return None
    if recorded == LIMIT:
        return dict(action="level_changes_not_recorded", detail={"after": LIMIT})
    return dict(
        action="level_changed",
        detail={"from": stored_level, "to": level, "rule_version": rule_version},
    )
