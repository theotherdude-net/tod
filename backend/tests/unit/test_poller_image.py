"""The poller image must start whatever file modes the source tree was checked out with."""

from pathlib import Path

RECIPE = Path(__file__).parents[3] / "poller" / "Dockerfile"


def test_the_entrypoint_gets_a_stated_mode_any_user_can_run():
    # The collector runs as an unprivileged user. `chmod +x` keeps the source file's group and
    # other bits, so a tree checked out under umask 077 built an image that could not start.
    text = RECIPE.read_text()
    assert "chmod 0555 /usr/local/bin/docker-entrypoint.sh" in text
    assert "chmod +x" not in text
