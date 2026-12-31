"""A new install or release must be able to revalidate its root-scoped worker."""

from pathlib import Path

import pytest

SPA = Path(__file__).resolve().parents[3] / "infrastructure/docker/nginx-spa.conf"


@pytest.mark.parametrize(
    "path,mime",
    [("sw.js", "application/javascript"), ("app.webmanifest", "application/manifest+json")],
)
def test_installation_assets_revalidate_without_losing_browser_policies(path, mime):
    conf = SPA.read_text()
    match = f"location = /{path} {{"
    assert match in conf
    block = conf.split(match, 1)[1].split("\n    }", 1)[0]
    assert mime in block
    assert 'set $asset_cache_control "no-cache";' in block
    assert "try_files $uri =404;" in block
    assert "add_header" not in block
    assert "expires 1y" not in block
