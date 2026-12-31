"""A text search examines a bounded number of rows per request and says how far it looked."""

import json
from datetime import datetime, timedelta

import pytest
from sqlalchemy import text

from app.routers import telemetry

from .test_telemetry_events_api import logs  # noqa: F401

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


async def walk(s, **params):
    """Follow next to the end. Returns the pages."""
    pages, cursor = [], None
    while True:
        r = await s["get"](**params, **({"cursor": cursor} if cursor else {}))
        assert r.status_code == 200, r.text
        pages.append(r.json())
        cursor = pages[-1]["next"]
        if not cursor:
            return pages
        assert len(pages) < 20


async def test_text_search_is_bounded_and_resumable(logs, monkeypatch):  # noqa: F811
    s = logs
    monkeypatch.setattr(telemetry, "SCAN", 4)
    # Newest first: ages 10..100. Needles at ages 10, 60 and 100.
    for n in range(1, 11):
        await s["add"]("needle here" if n in (1, 6, 10) else "ordinary line", age=n * 10)
    await s["add"]("needle of another organization", tenant=s["other"], dev=s["theirs"], age=15)

    first = (await s["get"](text="needle")).json()
    assert [i["message"] for i in first["items"]] == ["needle here"]
    # Four rows examined. More remain, so the page is short and says where it stopped.
    assert first["next"] and datetime.fromisoformat(first["searched_to"]) == s["now"] - timedelta(
        seconds=40
    )

    pages = await walk(s, text="needle")
    assert [len(p["items"]) for p in pages] == [1, 1, 1]
    assert pages[-1]["next"] is None
    # The whole range was searched, back to its start.
    assert datetime.fromisoformat(pages[-1]["searched_to"]) <= s["now"] - timedelta(hours=23)
    ids = [i["id"] for p in pages for i in p["items"]]
    assert len(set(ids)) == 3

    # A page can be empty while older rows are still unexamined.
    empty = await walk(s, text="needle", to=(s["now"] - timedelta(seconds=15)).isoformat())
    assert [len(p["items"]) for p in empty] == [0, 1, 1] and empty[0]["next"]

    # More matches than the page holds inside one scan: the cursor follows the last match.
    monkeypatch.setattr(telemetry, "SCAN", 100)
    pages = await walk(s, text="needle", limit=2)
    assert [len(p["items"]) for p in pages] == [2, 1]
    assert [i["id"] for p in pages for i in p["items"]] == ids
    assert datetime.fromisoformat(pages[0]["searched_to"]) == s["now"] - timedelta(seconds=60)

    # The bound counts only rows this caller may read, with the other filters applied first.
    monkeypatch.setattr(telemetry, "SCAN", 4)
    one = await walk(s, text="needle", device_id=str(s["second"].id))
    assert [len(p["items"]) for p in one] == [0] and one[0]["next"] is None


async def test_a_match_at_the_scan_edge_can_also_be_the_lookahead(logs, monkeypatch):  # noqa: F811
    monkeypatch.setattr(telemetry, "SCAN", 4)
    one = await logs["add"]("second third", age=1)
    two = await logs["add"]("third", age=2)
    await logs["add"]("ordinary line", age=3)
    edge = await logs["add"]("first second third", age=4)
    older = await logs["add"]("first second third later", age=5)

    # A short page resumes after the scan edge. When a third match fills the lookahead,
    # resume after the second displayed match so the third is still on the next page.
    for word, expected in (
        ("first", [[edge], [older]]),
        ("second", [[one, edge], [older]]),
        ("third", [[one, two], [edge, older]]),
        ("later", [[], [older]]),
    ):
        pages = await walk(logs, text=word, limit=2)
        assert [[item["id"] for item in page["items"]] for page in pages] == expected


def rows_read(node):
    """The most rows any one step of a plan took from the log table."""
    here = 0
    if node.get("Relation Name", "").startswith(("telemetry_events", "_hyper")):
        here = node["Actual Rows"] * node["Actual Loops"] + node.get("Rows Removed by Filter", 0)
    return max([here, *map(rows_read, node.get("Plans", []))])


@pytest.mark.parametrize("word,reads_all", [("needle", False), ("absent", True)])
async def test_a_common_word_stops_at_a_full_page(logs, word, reads_all):  # noqa: F811
    """Every line held the word, and one page still read 100,000 of them."""
    s = logs
    db, tenant = s["db"], s["owner"]["tenant_id"]
    await db.execute(
        text("""INSERT INTO telemetry_events(received_at,id,tenant_id,source,match,binding_id,
                binding_revision,message,source_address,collector)
            SELECT CAST(:now AS timestamptz)-n*interval '1 s',gen_random_uuid(),CAST(:t AS uuid),
                'syslog','bound',gen_random_uuid(),1,'needle '||n,'192.0.2.21','main'
            FROM generate_series(1,5000) n"""),
        dict(now=s["now"], t=tenant),
    )
    await db.execute(text("ANALYZE telemetry_events"))
    where = ["tenant_id=:t", "received_at>=:start", "received_at<=:stop"]
    plan = await db.scalar(
        text("EXPLAIN (ANALYZE, FORMAT JSON) " + telemetry.bounded_search(where)),
        dict(
            t=tenant, start=s["now"] - timedelta(hours=23), stop=s["now"],
            pattern=f"%{word}%", scan=4000, limit=51,
        ),
    )  # fmt: skip
    read = rows_read((plan if isinstance(plan, list) else json.loads(plan))[0]["Plan"])
    assert read >= 4000 if reads_all else read < 500


async def test_reads_without_text_report_how_far_they_reached(logs):  # noqa: F811
    s = logs
    for n in range(1, 4):
        await s["add"](f"line {n}", age=n * 10)
    page = (await s["get"](limit=2)).json()
    assert page["next"] and datetime.fromisoformat(page["searched_to"]) == s["now"] - timedelta(
        seconds=20
    )
    last = (await s["get"](limit=2, cursor=page["next"])).json()
    assert [i["message"] for i in last["items"]] == ["line 3"] and last["next"] is None
    assert datetime.fromisoformat(last["searched_to"]) <= s["now"] - timedelta(hours=23)
