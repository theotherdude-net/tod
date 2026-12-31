"""The first backups of an organization can come together, from threads and from API workers."""

import multiprocessing
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pygit2
import pytest

from app.config import settings
from app.services import git_store


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "GIT_STORE_PATH", str(tmp_path))
    return tmp_path


def _commit(args):
    path, tenant, device = args
    settings.GIT_STORE_PATH = path
    return git_store.commit_backup(tenant, device, f"/export {device}", b"binary", "manual")


def test_a_half_made_store_is_never_opened(store, monkeypatch):
    """A second backup that arrives while the store is being made waits or sees all of it."""
    real, seen = pygit2.init_repository, []

    def slow(path, bare):
        import pathlib

        pathlib.Path(path).mkdir(parents=True)  # as libgit2 does before it writes HEAD
        with ThreadPoolExecutor(1) as pool:
            seen.append(pool.submit(git_store.list_device_commits, "org", "device").exception())
        return real(path, bare=bare)

    monkeypatch.setattr(pygit2, "init_repository", slow)
    git_store.commit_backup("org", "device", "/export", b"binary", "manual")
    assert seen == [None]


def test_threads_of_a_new_organization_all_keep_their_backup(store):
    ready = Barrier(8)

    def back_up(n):
        ready.wait()
        git_store.list_device_commits("org", f"device-{n}")
        return git_store.commit_backup("org", f"device-{n}", f"/export {n}", b"binary", "manual")

    with ThreadPoolExecutor(8) as pool:
        shas = list(pool.map(back_up, range(8)))
    assert len(set(shas)) == 8
    head = pygit2.Repository(str(store / "org.git")).references["refs/heads/main"].peel()
    assert sorted(e.name for e in head.tree) == sorted(f"device-{n}" for n in range(8))


def test_workers_do_not_lose_each_others_backups(store):
    with multiprocessing.get_context("spawn").Pool(4) as pool:
        pool.map(_commit, [(str(store), "org", f"device-{n}") for n in range(24)], chunksize=1)
    head = pygit2.Repository(str(store / "org.git")).references["refs/heads/main"].peel()
    assert len(head.tree) == 24


def test_reading_does_not_make_a_store(store):
    assert git_store.list_device_commits("org", "device") == []
    with pytest.raises(KeyError):
        git_store.read_file("org", "0" * 40, "device", "export.rsc")
    assert list(store.iterdir()) == []
