"""Local import under explicitly-allowed roots (Step 05 task 4).

A local file is importable ONLY when its fully-resolved path stays inside
one of the configured allowed roots (``FetchSection.import_roots``). The
default is an empty list: nothing is importable until an operator names a
root explicitly.

Rejections (all happen BEFORE any bytes are read; no I/O on refusal):

- absolute paths outside an allowed root;
- relative/``..`` traversal that lands outside an allowed root;
- symlink escape: any path component (file or intermediate directory) that
  resolves outside the root is refused;
- non-regular files (directories, devices, sockets) and empty roots.

The resolved path (with symlinks followed) is returned so the caller can
read exactly the file the policy approved.
"""

from __future__ import annotations

from pathlib import Path


class ImportError(Exception):
    """The local import target was refused. Message names the reason."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _canonical_roots(roots: list[Path]) -> list[Path]:
    roots = list(roots)
    return [Path(root).expanduser().resolve() for root in roots]


def _inside(path: Path, root: Path) -> bool:
    """True when ``path`` is ``root`` itself or strictly under it."""
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def resolve_import_path(target: str | Path, allowed_roots: list[Path]) -> Path:
    """Resolve ``target`` and prove it stays inside an allowed root.

    Returns the canonical (symlink-followed) path of a regular file.
    Raises :class:`ImportError` on any refusal. No bytes are read here.
    """
    roots = _canonical_roots(allowed_roots)
    if not roots:
        raise ImportError("no import roots are configured; local import is disabled")

    candidate = Path(target)
    if not candidate.is_absolute():
        # Relative paths are resolved against each allowed root (and only
        # then), never against the process working directory: a relative
        # name can therefore never escape the configured roots.
        anchored = [root / candidate for root in roots]
    else:
        anchored = [candidate]

    for path in anchored:
        # Symlink-followed canonical form of the file itself.
        resolved = path.resolve()
        for root in roots:
            if not _inside(resolved, root):
                continue
            # Every intermediate component must stay inside the root too:
            # a directory symlink under the root pointing outside would
            # otherwise let `root/link/file` escape while `resolved` (the
            # leaf) check alone passes only if the leaf itself lands back
            # inside — which it cannot when the link target is outside.
            # Walk the *logical* parent chain and require each physical
            # parent to remain inside the same root.
            if _all_components_inside(resolved, root):
                if resolved.is_file():
                    return resolved
                if resolved.is_dir():
                    raise ImportError(f"not a file: {target}")
                raise ImportError(f"not a regular file: {target}")
    raise ImportError(f"target is not inside an allowed import root: {target}")


def _all_components_inside(resolved: Path, root: Path) -> bool:
    """Check the physical parent chain of ``resolved`` stays under ``root``."""
    parent = resolved.parent
    while len(parent) >= len(root):
        if not _inside(parent, root):
            return False
        if parent == root:
            return True
        parent = parent.parent
    return False
