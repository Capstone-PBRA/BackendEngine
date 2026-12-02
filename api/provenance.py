"""What a stored run was computed with: engine version and defaults-file hash.

A run is written once and must stay reproducible (Phase 3 6.3), so it records
the code and the defaults that produced it. Both are read once per process.

engine_version comes from PBRA_ENGINE_VERSION, which CI stamps at build time.
The local fallback reads .git/HEAD directly rather than shelling out to git:
the deployed container has neither git nor a .git directory
"""
import hashlib
import os
from functools import lru_cache
from pathlib import Path

from api.settings import PREFIX, ROOT

UNKNOWN = "unknown"


def _sha_from_git_dir(git_dir: Path) -> str | None:
    """The commit HEAD points at, read straight from the files in .git/."""
    head = git_dir / "HEAD"
    if not head.is_file():
        return None
    text = head.read_text(encoding="utf-8").strip()
    if not text.startswith("ref:"):
        # Detached HEAD: the file holds the commit id itself.
        return text or None
    ref = text.removeprefix("ref:").strip()
    loose = git_dir / ref
    if loose.is_file():
        return loose.read_text(encoding="utf-8").strip() or None
    # A branch that has been packed has no loose file; find it in packed-refs.
    packed = git_dir / "packed-refs"
    if packed.is_file():
        for line in packed.read_text(encoding="utf-8").splitlines():
            if line.endswith(" " + ref):
                return line.split(" ", 1)[0]
    return None


@lru_cache(maxsize=1)
def engine_version() -> str:
    """Short commit id of the running code, or "unknown" if it cannot be told."""
    stamped = os.environ.get(PREFIX + "ENGINE_VERSION")
    if stamped:
        # The container is stamped with the full commit id (Dockerfile GIT_SHA);
        # shorten it so a run records the same form wherever it was made.
        return stamped[:12]
    sha = _sha_from_git_dir(ROOT / ".git")
    return sha[:12] if sha else UNKNOWN


@lru_cache(maxsize=1)
def defaults_hash(path: Path) -> str:
    """Hash of the defaults file as bytes, so an edited default is visible.

    Hashing the raw bytes rather than the parsed yaml means a changed comment
    also changes the hash. That is wanted: the comments carry the sources and
    the review tags that the Assumptions page reports (E3).
    """
    return hashlib.sha256(path.read_bytes()).hexdigest()[:12]
