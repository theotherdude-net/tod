"""Rank earlier incidents that were fixed, by how much of their signature this one shares.

Pure: no database, clock or model. The caller reads the candidates for ONE organization, only
those this reader may see, so no tenant id is taken here. A result is a lead to check against
current evidence, not a cause.

`current` and each candidate are mappings with:
  id          the incident
  signature   the tokens `signatures.signature` returns, in its order
  device_id   the incident's root device, or None
  site_id     that device's site, or None
and each candidate with `at`, when its resolution was written. Other keys are carried through.
"""

MIN_SHARED = 2
MOST = 5


def _run(a, b):
    """The longest stretch of neighbouring tokens found in both, in the same order."""
    longest, before = 0, [0] * (len(b) + 1)
    for token in a:
        ending = [0] + [before[i] + 1 if token == other else 0 for i, other in enumerate(b)]
        longest, before = max(longest, *ending), ending
    return longest


def rank(current, candidates) -> list[dict]:
    """At most MOST candidates, each with `shared` and `lacks`: this incident's tokens that
    the earlier one has and has not, in this incident's order.

    Tokens are compared whole. Order: more shared, longer unbroken run, same device, same
    site, newer, then id. One entry for each incident, from its newest resolution.
    """
    tokens = list(current["signature"])

    def same(row, key):
        return current[key] is not None and row[key] == current[key]

    found = []
    for row in candidates:
        theirs = set(row["signature"])
        shared = [token for token in tokens if token in theirs]
        if row["id"] != current["id"] and len(shared) >= MIN_SHARED:
            lacks = [token for token in tokens if token not in theirs]
            found.append(row | dict(shared=shared, lacks=lacks))
    # Stable sorts, the weakest rule first.
    found.sort(key=lambda row: str(row["id"]))
    found.sort(key=lambda row: row["at"], reverse=True)
    newest = {}
    for row in found:
        newest.setdefault(row["id"], row)
    return sorted(
        newest.values(),
        key=lambda row: (
            -len(row["shared"]),
            -_run(tokens, row["signature"]),
            not same(row, "device_id"),
            not same(row, "site_id"),
        ),
    )[:MOST]
