"""pygit2-based git store for versioned config backup storage.

All functions in this module are synchronous (pygit2 is C bindings over libgit2).
Callers running in an async context MUST wrap calls in:
    loop.run_in_executor(None, func, *args)
or:
    asyncio.get_event_loop().run_in_executor(None, func, *args)

See Pitfall 3 in 04-RESEARCH.md — blocking pygit2 in async context stalls
the event loop and causes timeouts for other concurrent requests.

Git layout:
    {GIT_STORE_PATH}/{tenant_id}.git/   <- bare repo per tenant
        objects/ refs/ HEAD              <- standard bare git structure
        {device_id}/                     <- device subtree
            export.rsc                   <- text export (/export compact)
            backup.bin                   <- binary system backup
"""

import difflib
import fcntl
import shutil
from contextlib import contextmanager
from pathlib import Path
from typing import Optional

import pygit2

from app.config import settings


@contextmanager
def _writing(tenant_id: str):
    """One writer at a time for an organization's repo, across threads and API workers.

    Two writers would each read HEAD and build a root tree without the other's device, and
    libgit2 refuses the second commit. The kernel drops the lock if a worker dies.
    """
    root = Path(settings.GIT_STORE_PATH)
    root.mkdir(parents=True, exist_ok=True)
    with open(root / f"{tenant_id}.lock", "w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        yield


# =========================================================================
# PUBLIC API
# =========================================================================


def _repo_path(tenant_id: str) -> Path:
    return Path(settings.GIT_STORE_PATH) / f"{tenant_id}.git"


def _get_or_create_repo(tenant_id: str) -> pygit2.Repository:
    """Open the tenant's bare repo, creating it on first use. Call inside _writing.

    A new repo is made under another name and moved into place, so a reader, who takes no
    lock, never opens half of one.
    """
    path = _repo_path(tenant_id)
    if not path.exists():
        making = path.with_suffix(".new")
        shutil.rmtree(making, ignore_errors=True)
        pygit2.init_repository(str(making), bare=True)
        making.rename(path)
    return pygit2.Repository(str(path))


def commit_backup(
    tenant_id: str,
    device_id: str,
    export_text: str,
    binary_backup: bytes,
    message: str,
) -> str:
    """Write a backup pair (export.rsc + backup.bin) as a git commit.

    Creates or updates the device subdirectory in the tenant's bare repo.
    Preserves other devices' subdirectories by merging the device subtree
    into the existing root tree.

    Per-tenant locking (_writing) prevents the TreeBuilder race condition when
    two devices in the same tenant back up concurrently.

    Args:
        tenant_id:      Tenant UUID as string.
        device_id:      Device UUID as string (becomes a subdirectory in the repo).
        export_text:    Text output of /export compact.
        binary_backup:  Raw bytes from /system backup save.
        message:        Commit message (format: "{trigger}: {hostname} ({ip}) at {ts}").

    Returns:
        The hex commit SHA string (40 characters).
    """
    with _writing(tenant_id):
        repo = _get_or_create_repo(tenant_id)

        # Create blobs from content
        export_oid = repo.create_blob(export_text.encode("utf-8"))
        binary_oid = repo.create_blob(binary_backup)

        # Build device subtree: {device_id}/export.rsc and {device_id}/backup.bin
        device_builder = repo.TreeBuilder()
        device_builder.insert("export.rsc", export_oid, pygit2.GIT_FILEMODE_BLOB)
        device_builder.insert("backup.bin", binary_oid, pygit2.GIT_FILEMODE_BLOB)
        device_tree_oid = device_builder.write()

        # Merge device subtree into root tree, preserving all other device subtrees.
        # If the repo has no commits yet, start with an empty root tree.
        root_ref = repo.references.get("refs/heads/main")
        parent_commit: Optional[pygit2.Commit] = None

        if root_ref is not None:
            try:
                parent_commit = repo.get(root_ref.target)
                root_builder = repo.TreeBuilder(parent_commit.tree)
            except Exception:
                root_builder = repo.TreeBuilder()
        else:
            root_builder = repo.TreeBuilder()

        root_builder.insert(device_id, device_tree_oid, pygit2.GIT_FILEMODE_TREE)
        root_tree_oid = root_builder.write()

        # Author signature — no real identity, portal service account
        author = pygit2.Signature("The Other Dude", "backup@tod.local")

        parents = [root_ref.target] if root_ref is not None else []

        commit_oid = repo.create_commit(
            "refs/heads/main",
            author,
            author,
            message,
            root_tree_oid,
            parents,
        )

        return str(commit_oid)


def available_files(tenant_id: str, device_id: str, shas: list[str]) -> dict[str, list[str]]:
    """Inspect only the requested device's file headers, without creating a store."""
    path = _repo_path(tenant_id)
    if not shas or not path.is_dir():
        return {}
    try:
        repo = pygit2.Repository(str(path))
    except (OSError, pygit2.GitError):
        return {}

    files: dict[str, list[str]] = {}
    for sha in shas:
        try:
            commit = repo.get(sha)
            if not isinstance(commit, pygit2.Commit):
                continue
            tree = commit.tree[device_id]
            if not isinstance(tree, pygit2.Tree):
                continue
        except (KeyError, ValueError, pygit2.GitError):
            continue
        files[sha] = []
        for entry in tree:
            if entry.name not in ("export.rsc", "backup.bin"):
                continue
            try:
                kind, size = repo.odb.read_header(entry.id)
            except (KeyError, pygit2.GitError):
                continue
            if kind == pygit2.GIT_OBJECT_BLOB and size:
                files[sha].append(entry.name)
    return files


def read_file(
    tenant_id: str,
    commit_sha: str,
    device_id: str,
    filename: str,
) -> bytes:
    """Read a file blob from a specific backup commit.

    Navigates the tree: root -> device_id subtree -> filename.

    Args:
        tenant_id:   Tenant UUID as string.
        commit_sha:  Full or abbreviated git commit SHA.
        device_id:   Device UUID as string (subdirectory name in the repo).
        filename:    File to read: "export.rsc" or "backup.bin".

    Returns:
        Raw bytes of the file content.

    Raises:
        KeyError:     If device_id subtree or filename does not exist in commit.
        pygit2.GitError: If commit_sha is not found.
    """
    if not _repo_path(tenant_id).exists():
        raise KeyError(f"No backups are stored for tenant {tenant_id!r}")
    repo = pygit2.Repository(str(_repo_path(tenant_id)))

    commit_obj = repo.get(commit_sha)
    if commit_obj is None:
        raise KeyError(f"Commit {commit_sha!r} not found in tenant {tenant_id!r} repo")

    # Navigate: root tree -> device subtree -> file blob
    device_entry = commit_obj.tree[device_id]
    device_tree = repo.get(device_entry.id)
    file_entry = device_tree[filename]
    file_blob = repo.get(file_entry.id)

    return file_blob.data


def list_device_commits(
    tenant_id: str,
    device_id: str,
) -> list[dict]:
    """Walk commit history and return commits that include the device subtree.

    Walks commits newest-first. Returns only commits where the device_id
    subtree is present in the root tree (the device had a backup in that commit).

    Args:
        tenant_id:  Tenant UUID as string.
        device_id:  Device UUID as string.

    Returns:
        List of dicts (newest first):
            [{"sha": str, "message": str, "timestamp": int}, ...]
        Empty list if no commits or device has never been backed up.
    """
    if not _repo_path(tenant_id).exists():
        return []
    repo = pygit2.Repository(str(_repo_path(tenant_id)))

    # If there are no commits, return empty list immediately.
    # Use refs/heads/main explicitly rather than repo.head (which defaults to
    # refs/heads/master — wrong when the repo uses 'main' as the default branch).
    main_ref = repo.references.get("refs/heads/main")
    if main_ref is None:
        return []
    head_target = main_ref.target

    results = []
    walker = repo.walk(head_target, pygit2.GIT_SORT_TIME)

    for commit in walker:
        # Check if device_id subtree exists in this commit's root tree.
        try:
            device_entry = commit.tree[device_id]
        except KeyError:
            # Device not present in this commit at all — skip.
            continue

        # Only include this commit if it actually changed the device's subtree
        # vs its parent. This prevents every subsequent backup (for any device
        # in the same tenant) from appearing in all devices' histories.
        if commit.parents:
            parent = commit.parents[0]
            try:
                parent_device_entry = parent.tree[device_id]
                if parent_device_entry.id == device_entry.id:
                    # Device subtree unchanged in this commit — skip.
                    continue
            except KeyError:
                # Device wasn't in parent but is in this commit — it's the first entry.
                pass

        results.append(
            {
                "sha": str(commit.id),
                "message": commit.message.strip(),
                "timestamp": commit.commit_time,
            }
        )

    return results


def compute_line_delta(old_text: str, new_text: str) -> tuple[int, int]:
    """Compute (lines_added, lines_removed) between two text versions.

    Uses difflib.SequenceMatcher to efficiently compute the line-count delta
    without generating a full unified diff. This is faster than
    difflib.unified_diff for large config files.

    For the first backup (no prior version), pass old_text="" to get
    (total_lines, 0) as the delta.

    Args:
        old_text:  Previous export.rsc content (empty string for first backup).
        new_text:  New export.rsc content.

    Returns:
        Tuple of (lines_added, lines_removed).
    """
    old_lines = old_text.splitlines() if old_text else []
    new_lines = new_text.splitlines() if new_text else []

    if not old_lines and not new_lines:
        return (0, 0)

    # For first backup (empty old), all lines are "added".
    if not old_lines:
        return (len(new_lines), 0)

    # For deletion of all content, all lines are "removed".
    if not new_lines:
        return (0, len(old_lines))

    matcher = difflib.SequenceMatcher(None, old_lines, new_lines, autojunk=False)

    lines_added = 0
    lines_removed = 0

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "replace":
            lines_removed += i2 - i1
            lines_added += j2 - j1
        elif tag == "delete":
            lines_removed += i2 - i1
        elif tag == "insert":
            lines_added += j2 - j1
        # "equal" — no change

    return (lines_added, lines_removed)
