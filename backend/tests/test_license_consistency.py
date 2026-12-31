"""Keep the grant, installation limits, prices and release metadata consistent."""

import json
import re
from pathlib import Path

import pytest

from app.config import settings

REPO_ROOT = Path(__file__).resolve().parents[2]

# The published licensing page is built from the version 10 copy; both must agree.
LICENSING_PAGES = ("docs/9.16/licensing.md", "docs/10/licensing.md")


def _read(relative_path: str) -> str:
    path = REPO_ROOT / relative_path
    if not path.is_file():
        pytest.fail(
            f"{relative_path} does not exist at {path}. If it was moved or renamed, "
            f"update this test -- it is the only thing keeping the device cap and "
            f"the version string in agreement across the repo."
        )
    return path.read_text(encoding="utf-8")


def _search(relative_path: str, pattern: str, what: str) -> str:
    """Find the one capture of ``pattern``, failing loudly if the wording moved."""
    text = _read(relative_path)
    matches = re.findall(pattern, text)
    if not matches:
        pytest.fail(
            f"Could not find {what} in {relative_path} using /{pattern}/. The wording "
            f"has changed. Fix the pattern rather than deleting the check -- without "
            f"it, that file can drift out of agreement with the others unnoticed."
        )
    unique = set(matches)
    if len(unique) > 1:
        pytest.fail(
            f"{relative_path} states {what} more than once and inconsistently: "
            f"{sorted(unique)}. The file disagrees with itself."
        )
    return matches[0]


def _device_cap_sources() -> list[tuple[str, str]]:
    """Every place the free-tier device cap is written down. (label, value)."""
    return [
        (
            "LICENSE (Additional Use Grant, legally operative)",
            _search("LICENSE", r"manage up to ([\d,]+) devices", "the device grant"),
        ),
        (
            "LICENSE (commercial-license threshold)",
            _search(
                "LICENSE", r"exceeding ([\d,]+) (?:such|managed) devices", "the paid threshold"
            ),
        ),
        (
            "backend/app/config.py (LICENSE_DEVICES, what the code reports)",
            str(settings.LICENSE_DEVICES),
        ),
        *[
            (path, _search(path, r"affiliated networks, up to ([0-9,]+) devices", "free tier"))
            for path in ("README.md", "docs/website/index.html", *LICENSING_PAGES)
        ],
        (
            "docs/website/index.html (licence section and structured offer)",
            _search(
                "docs/website/index.html",
                r"up to and including ([\d,]+) managed devices",
                "the inclusive device limit",
            ),
        ),
    ]


def test_paid_production_starts_one_device_after_the_free_limit():
    for path in ("README.md", "docs/website/index.html", *LICENSING_PAGES):
        value = _search(
            path, r"affiliated networks, ([0-9,]+) or more devices", "first paid device"
        )
        assert int(value.replace(",", "")) == settings.LICENSE_DEVICES + 1


def test_the_free_tier_device_cap_is_the_same_number_everywhere():
    sources = _device_cap_sources()
    normalised = [(label, int(value.replace(",", ""))) for label, value in sources]
    values = {count for _, count in normalised}

    if len(values) > 1:
        table = "\n".join(f"    {count:>6}  {label}" for label, count in normalised)
        pytest.fail(
            "The free-tier device cap disagrees between sources.\n\n"
            f"{table}\n\n"
            "LICENSE is the legally operative document -- whatever it says is correct, "
            "and the others must be brought to match it. Do not 'fix' this by editing "
            "LICENSE to match the code; that changes the terms customers are bound by."
        )


def test_the_license_version_matches_the_repo_version():
    repo_version = _read("VERSION").strip()
    license_version = _search(
        "LICENSE", r"Licensed Work:\s+The Other Dude v([\d.]+)", "the Licensed Work version"
    )

    assert license_version == repo_version, (
        "LICENSE's version string is stale.\n\n"
        f"    {repo_version:>10}  VERSION\n"
        f"    {license_version:>10}  LICENSE (Licensed Work line)\n\n"
        "Run scripts/bump_version.py --check to check the release metadata."
    )


def test_offer_prices_match_customer_limits():
    from app.license import msp_quote

    page = _read("docs/website/index.html")
    offers = next(
        data["offers"]
        for block in re.findall(r'<script type="application/ld\+json">(.*?)</script>', page, re.S)
        if "offers" in (data := json.loads(block))
    )
    assert {o["name"]: int(o["price"]) for o in offers} == {
        "Community (BSL 1.1)": 0,
        "Commercial license": 499,
        "MSP Starter": msp_quote(10)[2],
        "MSP Professional": msp_quote(50)[2],
        "MSP Unlimited": msp_quote(80)[2],
    }
    for doc in (page, _read("README.md"), *map(_read, LICENSING_PAGES)):
        for price in ("$149", "$499", "$1,499", "$2,999", "$50"):
            assert price in doc
    grant = " ".join(_read("LICENSE").split())
    assert "requires an MSP license from the Licensor at any device count" in grant
    assert "may not offer or resell access" in grant
    assert "ISPs and WISPs may not give subscribers access" in grant
    for text in (grant, page, _read("README.md"), *map(_read, LICENSING_PAGES)):
        assert "up to two named IT staff per managed customer" in text
        assert "restricted to that customer" in text
