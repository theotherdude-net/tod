"""Several search terms over one evidence window, in one RKS process."""

import json
from unittest.mock import patch

import pytest

from app.services import rks_evidence

ITEMS = [
    {"kind": "alert", "facts": {"metric": "cpu_load"}},
    {"kind": "backup", "facts": {}},
    {"kind": "team_note", "facts": {"report": "Replaced the Optic after the alert"}},
]


def answering(found, broken=None):
    """Stand in for the RKS process: answer each search with the stored bodies it was told to find.

    `found` maps a query to the positions RKS returns for it. `broken` edits the replies.
    """

    def run(argv, **kwargs):
        commands = [json.loads(line)["command"] for line in kwargs["input"].splitlines()]
        bodies = [c["params"]["data"]["body"] for c in commands if c["method"] == "record.insert"]
        replies = []
        for c in commands:
            result = {}
            if c["method"] == "record.search":
                result = [{"data": {"body": bodies[i]}} for i in found[c["params"]["query"]]]
            replies.append(dict(version=1, ok=True, result=result))
        if broken:
            broken(replies)
        run.calls.append(commands)

        class Done:
            stdout = "\n".join(json.dumps(r) for r in replies)

        return Done

    run.calls = []
    return run


def test_every_term_is_answered_from_one_process():
    run = answering({"alert": [0, 2], "optic": [2], "backup": [1], "absent": []})
    with patch("app.services.rks_evidence.subprocess.run", run):
        answer = rks_evidence.matches_all(ITEMS, ["alert", "Optic", "backup", "absent"])
    assert answer == {"alert": [0, 2], "Optic": [2], "backup": [1], "absent": []}
    assert list(answer) == ["alert", "Optic", "backup", "absent"]
    assert len(run.calls) == 1
    # One table, each row stored once, then one search for each term. Still three methods.
    assert [c["method"] for c in run.calls[0]] == (
        ["table.create"] + ["record.insert"] * 3 + ["record.search"] * 4
    )
    searches = [c["params"] for c in run.calls[0][4:]]
    assert [s["query"] for s in searches] == ["alert", "optic", "backup", "absent"]
    assert all(s == dict(s, table="evidence", limit=200, offset=0) for s in searches)


def test_a_hit_counts_only_for_the_term_that_found_it():
    # RKS returns row 1 for "alert", which does not contain it, and nothing for "backup".
    run = answering({"alert": [0, 1], "backup": []})
    with patch("app.services.rks_evidence.subprocess.run", run):
        answer = rks_evidence.matches_all(ITEMS, ["alert", "backup"])
    assert answer == {"alert": [0], "backup": []}


def test_a_repeated_term_is_searched_once():
    run = answering({"alert": [0, 2]})
    with patch("app.services.rks_evidence.subprocess.run", run):
        answer = rks_evidence.matches_all(ITEMS, ["alert", "alert"])
    assert answer == {"alert": [0, 2]}
    assert [c["method"] for c in run.calls[0]].count("record.search") == 1


def test_one_term_search_is_the_same_call():
    run = answering({"alert": [0, 2]})
    with patch("app.services.rks_evidence.subprocess.run", run):
        assert rks_evidence.matches(ITEMS, "alert") == [0, 2]
        assert rks_evidence.matches_all(ITEMS, ["alert"]) == {"alert": [0, 2]}
    assert run.calls[0] == run.calls[1]
    with patch("app.services.rks_evidence.matches_all", return_value={"Alert": [7]}) as every:
        assert rks_evidence.matches(ITEMS, "Alert") == [7]
    every.assert_called_once_with(ITEMS, ["Alert"])


@pytest.mark.parametrize(
    "items,terms",
    [
        (ITEMS, []),
        (ITEMS, ["term %d" % i for i in range(rks_evidence.MAX_TERMS + 1)]),
        (ITEMS, ["alert", ""]),
        (ITEMS, ["alert", "x" * 81]),
        (ITEMS, ["alert", "two\nlines"]),
        ([{}] * 201, ["alert"]),
    ],
    ids=["no-terms", "too-many-terms", "empty-term", "long-term", "unprintable", "too-many-rows"],
)
def test_bounds_are_checked_before_any_process_starts(items, terms):
    with patch("app.services.rks_evidence.subprocess.run") as run:
        with pytest.raises(ValueError):
            rks_evidence.matches_all(items, terms)
    run.assert_not_called()


def test_the_most_terms_allowed_are_all_answered():
    terms = ["term %d" % i for i in range(rks_evidence.MAX_TERMS)]
    run = answering({term: [] for term in terms})
    with patch("app.services.rks_evidence.subprocess.run", run):
        assert rks_evidence.matches_all(ITEMS, terms) == {term: [] for term in terms}


@pytest.mark.parametrize(
    "broken",
    [
        lambda replies: replies.pop(),
        lambda replies: replies[-2].update(ok=False),
        lambda replies: replies[0].update(version=2),
    ],
    ids=["a-reply-missing", "a-search-refused", "another-version"],
)
def test_an_incomplete_or_refused_answer_gives_no_matches(broken):
    run = answering({"alert": [0], "backup": [1]}, broken)
    with patch("app.services.rks_evidence.subprocess.run", run):
        with pytest.raises(ValueError):
            rks_evidence.matches_all(ITEMS, ["alert", "backup"])
