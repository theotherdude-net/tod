"""The recorded network at a past time, and what differs between two such times.

Pure: no database, clock or model. The caller reads the rows of ONE organization and passes
them in with the time, so tenant scope is the caller's job. Ids are opaque. Rows are plain
mappings and are never altered.

  link    id, a_device, b_device (None when the far end is not a managed device), b_identity
          (what such a far end called itself), a_port, b_port, method, valid_from, valid_to
          (None while it holds), last_confirmed (the latest successful run that saw it)
  period  device_id, method, start, last, ok, reason: a stretch of discovery runs for one
          device and method that all ended the same way, from its first run to its latest

A DECLARED method is written when a person acts and has no runs. For a DIRECTED method
b_device is upstream of a_device. A neighbor link has no direction: it records only that
a_device saw the far end on a_port.

Work grows as n log n in the rows given.
"""

from datetime import timedelta

METHODS = frozenset({"neighbor", "unifi", "wireless", "operator", "vpn_target", "proxmox"})
DECLARED = frozenset({"operator", "vpn_target"})
DIRECTED = METHODS - {"neighbor"}
CONFIDENCE = ("confirmed", "declared", "last_known", "not_recorded", "expired")
NEAR = timedelta(minutes=30)  # how long after a run its outcome still speaks for the time
_CERTAIN = {"confirmed", "declared"}
_AS_LINK = {"failed": "last_known", "no_run": "last_known"}  # other states keep their name


def _text(value):
    return "" if value is None else str(value)


def _far(link):
    return link["b_device"], None if link["b_device"] is not None else link["b_identity"]


def _order(link):
    far = _far(link)
    return (
        link["method"],
        _text(link["a_device"]),
        far[0] is None,
        _text(far[0]),
        _text(far[1]),
        _text(link["a_port"]),
        _text(link["b_port"]),
        _text(link["id"]),
    )


def _covered(rows, at, kept_since):
    """(state, reason, latest success at or before `at`) from one device and method's periods."""
    began = [p for p in rows if p["start"] <= at]
    if not began:
        return "not_recorded", None, None
    seen = max((min(p["last"], at) for p in began if p["ok"]), default=None)
    latest = max(began, key=lambda p: p["start"])
    if at <= latest["last"] + NEAR:
        return ("confirmed", None, seen) if latest["ok"] else ("failed", latest["reason"], seen)
    if kept_since is not None and at < kept_since:
        return "expired", None, seen
    return "no_run", None, seen


def as_of(at, links, periods, *, kept_since=None, recorded=METHODS, expected=()) -> dict:
    """The links that held at `at`, each with a confidence, and what cannot be vouched for.

    confidence is "confirmed" inside a successful period that saw the link, "declared" for a
    declared method, "last_known" when discovery was failing, absent or no longer saw it,
    "not_recorded" only before the first period, and "expired" when the run records for that
    time are no longer kept (`at` is older than `kept_since` and no kept period covers it).
    last_confirmed is the latest confirmation known at or before `at`.

    unknown rows are {device, method, state, reason}. state "method_not_recorded" (device
    None) means no recorder exists for that kind of link, so nothing is claimed about any
    device. Otherwise the state is "not_recorded", "expired", "failed" (with the period's
    reason) or "no_run" for that device and method. `expected` lists (device, method) pairs
    that should have runs, so that one with none reads as not recorded.
    """
    by_pair = {}
    for p in periods:
        by_pair.setdefault((p["device_id"], p["method"]), []).append(p)
    cover = {}

    def covered(pair):
        if pair not in cover:
            cover[pair] = _covered(by_pair.get(pair, ()), at, kept_since)
        return cover[pair]

    held = []
    for link in links:
        if link["valid_from"] > at or (link["valid_to"] is not None and link["valid_to"] <= at):
            continue
        if link["method"] in DECLARED:
            held.append({**link, "confidence": "declared"})
            continue
        state, _, seen = covered((link["a_device"], link["method"]))
        last = link["last_confirmed"]
        if last is not None and last > at:
            last = seen
        if state == "confirmed" and (last is None or last < at - NEAR):
            state = "no_run"
        held.append({**link, "confidence": _AS_LINK.get(state, state), "last_confirmed": last})
    held.sort(key=_order)

    unknown = [
        dict(device=None, method=m, state="method_not_recorded", reason=None)
        for m in METHODS - set(recorded)
    ]
    pairs = {*by_pair, *map(tuple, expected), *((r["a_device"], r["method"]) for r in held)}
    for pair in pairs:
        if pair[1] in DECLARED or pair[1] not in recorded:
            continue
        state, reason, _ = covered(pair)
        if state != "confirmed":
            unknown.append(dict(device=pair[0], method=pair[1], state=state, reason=reason))
    unknown.sort(key=lambda u: (u["method"], u["device"] is not None, _text(u["device"])))
    return dict(links=held, unknown=unknown)


def compare(before, after) -> dict:
    """What differs between two `as_of` results: {added, removed, changed, uncertain}.

    Links are matched on method, a_device and far end. The same ends with different ports are
    one change. A link on both sides with the same ports is no difference, whatever its
    confidence. A difference goes to uncertain, with the states that put it there, when a link
    in it is neither confirmed nor declared or when either side has an unknown row for that
    device and method or for the method as a whole.
    """

    def grouped(view):
        found = {}
        for link in view["links"]:
            found.setdefault((link["method"], link["a_device"], *_far(link)), []).append(link)
        doubts = {}
        for u in view["unknown"]:
            doubts.setdefault((u["device"], u["method"]), set()).add(u["state"])
        return found, doubts

    def ports(rows):
        return {(r["a_port"], r["b_port"]) for r in rows}

    (old, old_doubts), (new, new_doubts) = grouped(before), grouped(after)
    out = dict(added=[], removed=[], changed=[], uncertain=[])
    for key in sorted(
        {*old, *new}, key=lambda k: (k[0], _text(k[1]), k[2] is None, *map(_text, k[2:]))
    ):
        was, now = old.get(key, []), new.get(key, [])
        if ports(was) == ports(now):
            continue
        change = "added" if not was else "removed" if not now else "changed"
        why = {r["confidence"] for r in (*was, *now)} - _CERTAIN
        for doubts in (old_doubts, new_doubts):
            why |= doubts.get((key[1], key[0]), set()) | doubts.get((None, key[0]), set())
        if why:
            out["uncertain"].append(dict(change=change, before=was, after=now, why=sorted(why)))
        elif change == "changed":
            out["changed"].append(dict(before=was, after=now))
        else:
            out[change] += was or now
    return out
