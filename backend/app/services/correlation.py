"""Group firing alerts under a likely upstream cause. Words and evidence, never a score.

Pure: no database, clock or model. The caller reads every row for ONE organization and passes
them in with the time. Tenant scope is the caller's job, so no tenant id is taken here. Ids are
opaque. Names, addresses and log text are never read, and devices are related only through
recorded links.

Rows are plain mappings. Extra keys are ignored.
  alerts    id, device_id, metric, fired_at, held_until. Firing alerts, those a maintenance
            window holds included: held_until is when that window ends, absent or None when
            none holds the alert. An alert with a key "held" is refused. "offline",
            "check:<id>" and "agent:<agent>:snmp:<device>" (an agent cannot reach the device)
            are failures. Any other metric is listed in a group of its own and proves nothing.
  links     id, a_device, b_device, b_port, method, confidence: what topology_at.as_of returns
            for the start of the incident. b_device is upstream of a_device, reached on its
            b_port. A "neighbor" link records no direction and is never followed (see below).
            Neither is a link whose far end is not a managed device. Confidence "declared" (set by a
            person) and "confirmed" are trusted, "last_known" is followed but never gives
            "likely", and anything else is not followed.
  health    device_id, at, up, interval_s (polling interval, may be absent)
  checks    id, device_id, state, since, passing, by_vantage: what checks.verdict returns
  events    id, device_id, port, kind, at. Only kind "link_down" with a port is used.
  vantages  id, devices, heartbeat_at, gaps [{start, stop}], max_silence_s (may be absent):
            each poller or agent, the devices whose failures it observed and how long it may
            stay silent. `watches` (may be absent: then `devices`) is every device it samples.
            `samples_recorded` false (may be absent: then true) says that what else the
            vantage watches, and whether it answered, is not recorded anywhere.
            A firing "agent:<id>:offline" alert is evidence that this agent is lost, and joins
            the group of the devices only it observes.

A group is one row: root, kind, level, members, evidence_for, evidence_against, missing,
rule_version, planned and paths. `paths` shows what was walked: for each failing device of
the group, first to fail first, the links from it up to the root in order, each with its id,
method and confidence. A link root's own link ends the path. At most MAX_EVIDENCE devices
are listed and then one row counts the rest; a path keeps the MAX_EVIDENCE links nearest
its device and `more` counts those left out. Groups where nothing was walked have none.

A failing device is a root only with another failing device behind it or a link-down record on
its parent's port. That record cannot tell a cut cable from a dead device, so the root is the
device and "cable_or_device_not_distinguished" is missing, unless the device answered or passed
a check after the port went down: then the root is the link and that answer is listed as
evidence for it. Evidence against a root is a good sample at or after its earliest failure
evidence.

Level "planned" replaces the level the evidence gives when maintenance holds every failure
alert of the root device, or every member. `planned` then says whether the root is held, when
the window ends, and which members are held and which are not. A held alert is a failure like
any other when grouping. A window that has ended holds nothing.

When exactly one vantage observes every failing device of a group and still reports, yet no
device it watches was up at or after the group's earliest failure evidence and no other
vantage reported on those devices since, "vantage_path_not_verified" is missing and the level
is at most "possible": a vantage that lost its own path would show the same. Where the
vantage's samples are not recorded the line is "vantage_watch_not_recorded" instead: it is
not known whether anything else behind it answered. The level is capped the same way.

A neighbor link does two things only. Where it names the same pair as a declared link that
was followed, it is listed as evidence that the declared link is current. And for a failed
device with no way up and no failed device behind it, a link-down event at the surviving end's
port inside the window gives a group for that one link: always "possible", never a device.

Bounds: sorting dominates, so work grows as n log n in the rows given, plus at most
MAX_DEPENDENTS healthy devices looked at for each group. Every alert comes back in exactly one
group. Each evidence list holds at most MAX_EVIDENCE rows and then one row that counts the rest.
"""

from bisect import bisect_left, bisect_right
from collections import defaultdict, deque
from datetime import timedelta

RULE_VERSION = 6
WINDOW = timedelta(minutes=5)
VANTAGE_SILENCE = timedelta(seconds=90)  # the silence after which collector health records a gap
MAX_EVIDENCE = 20
MAX_DEPENDENTS = 1000
LEVELS = ("likely", "possible", "unknown", "planned")
_TRUST = {"declared": 0, "confirmed": 1, "last_known": 2}


def _item(kind, id, at=None, **more):
    return dict(kind=kind, id=id, at=at, **more)


def _listed(items):
    unique = {
        (i["at"] is None, i["at"], i["kind"], str(i["id"]), i.get("place", "")): i for i in items
    }
    rows = [unique[key] for key in sorted(unique)]
    extra = len(rows) - MAX_EVIDENCE
    return rows[:MAX_EVIDENCE] + ([_item("more", None, count=extra)] if extra > 0 else [])


def failure_kind(alert):
    """The word for the failure this alert reports, or None when it reports none."""
    metric = alert["metric"] or ""
    if metric == "offline":
        return "offline"
    if metric.startswith("check:"):
        return "check_failed"
    if metric.startswith("agent:") and metric.split(":")[2:3] == ["snmp"]:
        return "agent_unreachable"
    return None


def _lost(vantage, moment, wait, now):
    """Evidence that this vantage was not watching when an alert fired at `moment`."""
    found = []
    beat = vantage.get("heartbeat_at")
    seconds = vantage.get("max_silence_s")
    silence = VANTAGE_SILENCE if seconds is None else timedelta(seconds=seconds)
    if beat is None or (now - beat > silence and moment >= beat):
        found.append(_item("no_heartbeat", vantage["id"], beat))
    for gap in vantage.get("gaps") or ():
        if gap["start"] <= moment <= (gap.get("stop") or now) + wait:
            found.append(_item("vantage_gap", vantage["id"], gap["start"]))
    return found


def correlate(now, alerts, links, health, checks, events, vantages) -> list[dict]:
    """Groups ordered by level, size, first alert and root. See the module text for the rows.

    likely needs direct evidence at the root, in time, over trusted links, with nothing
    against it. possible is a shared path that lacks one of those. unknown is no shared path.
    """
    failures = defaultdict(list)
    for a in alerts:
        if "held" in a:
            raise ValueError('an alert carries "held": pass held_until, the end of its window')
        if failure_kind(a):
            failures[a["device_id"]].append(a)
    first = {d: min(a["fired_at"] for a in rows) for d, rows in failures.items()}

    interval, last_up, known = {}, {}, set()
    for h in health:
        d = h["device_id"]
        known.add(d)
        if h.get("interval_s"):
            interval[d] = max(interval.get(d, 0), h["interval_s"])
        if h["up"] and h["at"] <= now and (d not in last_up or h["at"] > last_up[d]):
            last_up[d] = h["at"]

    checked = defaultdict(list)
    for check in checks:
        checked[check["device_id"]].append(check)

    def delay(devices):
        """The detection delay: the longest polling interval among the devices involved."""
        return timedelta(seconds=max((interval.get(d, 0) for d in devices), default=0))

    def member_ids(rows):
        return [a["id"] for a in sorted(rows, key=lambda a: (a["fired_at"], str(a["id"])))]

    out = []  # (group, first alert)

    def held(alert):
        until = alert.get("held_until")
        return until is not None and until > now

    def add(kind, root, level, rows, found=(), against=(), missing=(), paths=()):
        covered = [a for a in rows if held(a)]
        own = [a for a in rows if kind == "device" and a["device_id"] == root]
        root_held = bool(own) and all(held(a) for a in own)
        planned = None
        if root_held or len(covered) == len(rows):
            level = "planned"
            planned = dict(
                root_held=root_held,
                until=min(a["held_until"] for a in (own if root_held else covered)),
                held=member_ids(covered),
                not_held=member_ids([a for a in rows if not held(a)]),
            )
        out.append(
            (
                dict(
                    root=root,
                    kind=kind,
                    level=level,
                    members=member_ids(rows),
                    evidence_for=_listed(found),
                    evidence_against=_listed(against),
                    missing=_listed(missing),
                    rule_version=RULE_VERSION,
                    planned=planned,
                    paths=list(paths),
                ),
                min(a["fired_at"] for a in rows),
            )
        )

    # 2. The place that watches comes first.
    watchers = defaultdict(list)
    for v in vantages:
        for d in v["devices"]:
            watchers[d].append(v)
    gone = defaultdict(list)  # the product's own alert that an agent stopped reporting
    for a in alerts:
        parts = (a["metric"] or "").split(":")
        if len(parts) == 3 and parts[0] == "agent" and parts[2] == "offline":
            gone[parts[1]].append(a)
    notes = defaultdict(list)
    blind = {}
    for d in first:
        seen_by = watchers.get(d, ())
        for v in seen_by:
            found = _lost(v, first[d], delay([d]), now)
            found += [_item("agent_offline", a["id"], a["fired_at"]) for a in gone[str(v["id"])]]
            if found and len(seen_by) == 1:
                devices, evidence = blind.setdefault(v["id"], ([], []))
                devices.append(d)
                evidence.extend(found)
            for item in found:
                kind = "vantage_gap" if item["kind"] == "vantage_gap" else "silent_vantage"
                notes[d].append(_item(kind, v["id"], item["at"]))
    unseen, placed = set(), set()
    for vantage, (devices, evidence) in blind.items():
        unseen.update(devices)
        answering = [
            _item("health_up", d, last_up[d])
            for d in devices
            if d in last_up and last_up[d] > first[d]
        ]
        rows = [a for d in devices for a in failures[d]] + gone[str(vantage)]
        placed.update(a["id"] for a in gone[str(vantage)])
        # The agent's alert alone says it is lost now, not that it was when the failures began.
        silent = any(item["kind"] != "agent_offline" for item in evidence)
        level = "likely" if silent and not answering else "possible"
        named = [n for d in devices for n in notes[d]]
        add("vantage", vantage, level, rows, evidence, answering, named)
    failing = set(first) - unseen

    # 3. One way up for each device: operator links first, then confirmed neighbors.
    way, unrecorded, undirected = {}, defaultdict(list), set()
    seen_together, beside = defaultdict(list), defaultdict(list)
    for link in links:
        child, above = link["a_device"], link["b_device"]
        if link["method"] == "neighbor":
            undirected.update((child, above))
            if above is not None and child != above and link["confidence"] in _TRUST:
                if link["confidence"] == "confirmed":
                    seen_together[frozenset((child, above))].append(link)
                beside[child].append((above, link["b_port"], link))
                beside[above].append((child, link["a_port"], link))
            continue
        if above is None or child == above:
            continue
        trust = _TRUST.get(link["confidence"])
        if trust is None:
            unrecorded[child].append(link)
            continue
        key = (trust, str(above), str(link["id"]))
        if child not in way or key < way[child][0]:
            way[child] = (key, link)
    up = {child: link for child, (_, link) in way.items()}
    children = defaultdict(list)
    for child, link in up.items():
        children[link["b_device"]].append(child)

    def parent(device):
        return up[device]["b_device"] if device in up else None

    # 4. The highest failing ancestor inside the window. A loop ends where it would repeat.
    root_of, looped = {}, set()
    for d in sorted(failing, key=str):
        path, walked, current = [], set(), d
        while current in failing and current not in root_of and current not in walked:
            walked.add(current)
            path.append(current)
            current = parent(current)
        if current in walked:
            looped.add(path[-1])
        for member in reversed(path):
            top = root_of.get(parent(member), member)
            if abs(first[top] - first[member]) > WINDOW + delay([top, member]):
                top = member
            root_of[member] = top
    trees = defaultdict(list)
    for member, top in root_of.items():
        trees[top].append(member)

    def healthy(starts, members, since):
        """Dependents with no failure of their own that answered after `since`."""
        queue, visited, found, looked = deque(sorted(starts, key=str)), set(members), [], 0
        while queue:
            d = queue.popleft()
            if d in visited:
                continue
            visited.add(d)
            looked += 1
            if looked > MAX_DEPENDENTS:
                return found, True
            if d not in first and d in last_up and last_up[d] > since:
                found.append(_item("dependent_healthy", d, last_up[d]))
            queue.extend(sorted(children.get(d, ()), key=str))
        return found, False

    def lacking(devices):
        missing = [_item("no_history", d) for d in devices if d not in known]
        missing += [note for d in devices for note in notes.get(d, ())]
        missing += [_item("link_loop", d) for d in devices if d in looped]
        return missing

    def unverified(devices, since):
        """The one live vantage behind every failure here, when nothing shows its path works.

        Nothing shows it when no device it watches was up at or after `since`, and no other
        vantage reported on these devices since then.
        """
        views = [watchers.get(d, ()) for d in devices if d in first]
        if not views or any(len(view) != 1 or view[0] is not views[0][0] for view in views):
            return []
        vantage = views[0][0]
        for d in vantage.get("watches") or vantage["devices"]:
            if d in last_up and last_up[d] >= since:
                return []
        for d in devices:
            for check in checked.get(d, ()):
                for place, result in check["by_vantage"].items():
                    seen_at = (result or {}).get("at")
                    if str(place) != str(vantage["id"]) and seen_at and since <= seen_at <= now:
                        return []
        recorded = vantage.get("samples_recorded", True)
        kind = "vantage_path_not_verified" if recorded else "vantage_watch_not_recorded"
        return [_item(kind, vantage["id"])]

    def walked(devices, device, tops, loose):
        """For the devices that failed first, the links from each one up to the root."""
        beside_top = dict(zip(tops, loose, strict=False))
        order = sorted(devices, key=lambda d: (first[d], str(d)))
        paths = []
        for d in order[:MAX_EVIDENCE]:
            top, links, current = root_of[d], [], d
            while current != top and len(links) < len(trees[top]):
                links.append(up[current])
                current = parent(current)
            if top != device:
                links.append(beside_top.get(top) or up[top])
            hops = [
                dict(id=link["id"], method=link["method"], confidence=link["confidence"])
                for link in links[:MAX_EVIDENCE]
            ]
            paths.append(dict(device=d, links=hops, more=max(0, len(links) - MAX_EVIDENCE)))
        extra = len(order) - MAX_EVIDENCE
        return paths + ([_item("more", None, count=extra)] if extra > 0 else [])

    def shared(kind, root, device, tops, direct, starts, loose=(), port_only=False):
        """A group for the trees under `tops`. `device` is the root when the root is a device.

        `loose` holds the neighbor links the group rests on. They carry no direction.
        `port_only` says a link-down on the parent's port is all that tells cable from device.
        """
        devices = [d for top in tops for d in trees[top]]
        rows = [a for d in devices for a in failures[d]]
        used = [up[d] for d in devices if d != device and root_of[d] != d]
        used += [up[top] for top in tops if top in up and (top != device or port_only)]
        current = [
            _item("link_seen", n["id"], n.get("last_confirmed"))
            for link in used
            if link["confidence"] == "declared"
            for n in seen_together.get(frozenset((link["a_device"], link["b_device"])), ())
        ]
        used += loose
        symptoms = [a for a in rows if a["device_id"] != device]
        first_symptom = min(a["fired_at"] for a in rows)
        involved = [*devices, device if kind == "device" else root["device"]]
        wait = delay(involved)
        began = min((i["at"] for i in direct if i["at"] is not None), default=None)
        since = first_symptom if began is None else began

        against = []
        if kind == "device":
            if device in last_up and last_up[device] >= since:
                against.append(_item("health_up", device, last_up[device]))
            for check in checked.get(device, ()):
                for place in check.get("passing") or ():
                    seen_at = (check["by_vantage"].get(place) or {}).get("at")
                    if seen_at is not None and since <= seen_at <= now:
                        against.append(
                            _item("check_passing", check["id"], seen_at, place=str(place))
                        )
        if began is not None:
            against += [
                _item("symptom_first", a["id"], a["fired_at"])
                for a in symptoms
                if a["fired_at"] < began - wait
            ]
        dependents, cut_short = healthy(starts(devices), devices, since)
        against += dependents

        stale = [link for link in used if link["confidence"] == "last_known"]
        missing = [_item("stale_link", link["id"]) for link in stale]
        missing += [_item("direction_not_recorded", link["id"]) for link in loose]
        missing += lacking(involved if kind == "device" else devices)
        if port_only:
            missing.append(_item("cable_or_device_not_distinguished", device or root["device"]))
        one_path = unverified(involved, min(since, min(a["fired_at"] for a in rows)))
        missing += one_path
        if cut_short:
            missing.append(
                _item("dependents_unchecked", device if kind == "device" else root["device"])
            )
        likely = (
            began is not None
            and began <= first_symptom + wait
            and not stale
            and not against
            and not cut_short
            and not loose
            and not any(d in looped for d in devices)
            and not one_path
        )
        found = [*direct, *current]
        level = "likely" if likely else "possible"
        add(kind, root, level, rows, found, against, missing, walked(devices, device, tops, loose))

    def below(*parents):
        return lambda devices: [c for d in (*parents, *devices) for c in children.get(d, ())]

    def on_port(device, port):
        return lambda devices: [
            c
            for d in (device, *devices)
            for c in children.get(d, ())
            if d != device or up[c].get("b_port") == port
        ]

    # A link reported down on the parent's port is direct evidence for that one link.
    downs = defaultdict(list)
    for e in events:
        if e["kind"] == "link_down" and e.get("port") is not None:
            downs[(e["device_id"], e["port"])].append(e)
    for rows in downs.values():
        rows.sort(key=lambda e: (e["at"], str(e["id"])))
    cut, orphans, times = {}, defaultdict(list), {}

    def near(key, top):
        """Where the link-down events on that port lie that are close to this failure."""
        if key not in times:
            times[key] = [e["at"] for e in downs.get(key, ())]
        span = WINDOW + delay([key[0], top])
        low = bisect_left(times[key], first[top] - span)
        return low, bisect_right(times[key], first[top] + span)

    for top in sorted(trees, key=str):
        above = parent(top)
        if above is None:
            # No way up. A surviving neighbor that saw its port go down points at that link.
            for other, port, link in sorted(beside.get(top, ()), key=lambda b: str(b[:2])):
                low, high = near((other, port), top)
                if len(trees[top]) == 1 and other not in first and port is not None and low < high:
                    tops, spans, loose = cut.setdefault((other, port), ([], [], []))
                    tops.append(top)
                    spans.append((low, high))
                    loose.append(link)
                    break
            continue
        if above in first:
            continue
        key = (above, up[top].get("b_port"))
        low, high = near(key, top)
        if low < high:
            tops, spans, _ = cut.setdefault(key, ([], [], []))
            tops.append(top)
            spans.append((low, high))
        else:
            orphans[above].append(top)

    def own(top):
        """What the device's own alerts and checks say against it."""
        direct = [_item(failure_kind(a), a["id"], a["fired_at"]) for a in failures[top]]
        return direct + [
            _item("check_failing", c["id"], c.get("since"))
            for c in checked.get(top, ())
            if c["state"] == "failing"
        ]

    def alive(top, since):
        """What shows the device answered, or passed a check from anywhere, after `since`."""
        found = []
        if top in last_up and last_up[top] > since:
            found.append(_item("health_up", top, last_up[top]))
        for check in checked.get(top, ()):
            for place in check.get("passing") or ():
                seen_at = (check["by_vantage"].get(place) or {}).get("at")
                if seen_at is not None and since < seen_at <= now:
                    found.append(_item("check_passing", check["id"], seen_at, place=str(place)))
        return found

    done = set()
    for (above, port), (tops, spans, loose) in cut.items():
        direct, end = [], 0
        for low, high in sorted(spans):
            direct += downs[(above, port)][max(low, end) : high]
            end = max(end, high)
        last = direct[-1]["at"]
        direct = [_item("link_down", e["id"], e["at"]) for e in direct]
        root = dict(device=above, port=port)
        done.update(tops)
        answered = [item for top in tops for item in alive(top, last)]
        if loose:
            shared("link", root, None, tops, direct, on_port(above, port), loose)
        elif answered:
            shared("link", root, None, tops, direct + answered, on_port(above, port))
        elif len(tops) > 1:
            shared("link", root, None, tops, direct, on_port(above, port), port_only=True)
        else:
            (top,) = tops
            shared("device", top, top, tops, direct + own(top), below(), port_only=True)

    # 5. Children of one parent fail together and the parent has no failure of its own.
    for above in sorted(orphans, key=str):
        rows = sorted(orphans[above], key=lambda d: (first[d], str(d)))
        span = WINDOW + delay([above, *rows])
        start = 0
        while start < len(rows):
            stop = start
            while stop < len(rows) and first[rows[stop]] <= first[rows[start]] + span:
                stop += 1
            tops, start = rows[start:stop], stop
            if len(tops) < 2 or 2 * len(tops) < len(children[above]):
                continue
            ports = {up[d].get("b_port") for d in tops}
            port = ports.pop() if len(ports) == 1 else None
            if port is None:
                shared("device", above, above, tops, [], below(above))
            else:
                shared("link", dict(device=above, port=port), None, tops, [], on_port(above, port))
            done.update(tops)

    # A failing device with failing devices behind it, or alone with no shared path.
    alone = {}
    for top in sorted(trees, key=str):
        if top in done:
            continue
        if len(trees[top]) > 1:
            shared("device", top, top, [top], own(top), below())
        else:
            alone[top] = True
    for d in alone:
        missing = lacking([d]) + unverified([d], first[d])
        missing += [_item("link_not_recorded", link["id"]) for link in unrecorded.get(d, ())]
        if d not in up:
            missing.append(_item("no_upstream_link", d))
        if d in undirected:
            missing.append(_item("link_without_direction", d))
        for a in failures[d]:
            add("none", None, "unknown", [a], missing=missing)
    for a in alerts:
        if not failure_kind(a) and a["id"] not in placed:
            add("none", None, "unknown", [a])

    def rank(entry):
        group, began = entry
        root = group["root"]
        name = f"{root['device']}/{root['port']}" if group["kind"] == "link" else str(root or "")
        size = -len(group["members"])
        return LEVELS.index(group["level"]), size, began, name, str(group["members"][0])

    return [group for group, _ in sorted(out, key=rank)]
