import argparse
import re
import os
import stat
import tarfile
import tempfile
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from content_platform.project_audit import (
    FORBIDDEN_NAME_PATTERNS,
    IGNORED_EXACT,
    IGNORED_PARTS,
    audit_project,
)


EXCLUDE_PARTS = set(IGNORED_PARTS) | {".git", "__pycache__", ".pytest_cache", ".mypy_cache"}
EXCLUDE_SUFFIXES = {".pyc", ".db", ".sqlite", ".sqlite3", ".log"}


def should_skip(path: Path):
    # The canonical public rulebook is tracked alongside ignored runtime data.
    if path == Path("data/platform_rules_2026.md"):
        return False
    if any(part in EXCLUDE_PARTS for part in path.parts):
        return True
    if path.name in IGNORED_EXACT:
        return True
    lowered = path.as_posix().casefold()
    if any(re.search(pattern, lowered) for pattern in FORBIDDEN_NAME_PATTERNS):
        return True
    if path.suffix.casefold() in EXCLUDE_SUFFIXES:
        return True
    return False


def clean_commit(source: Path) -> str:
    def git(*args):
        return subprocess.check_output(["git", "--no-optional-locks", *args], cwd=source)
    if Path(os.fsdecode(git("rev-parse", "--show-toplevel").strip())).resolve() != source:
        raise ValueError("source must be a repository root")
    commit = git("rev-parse", "--verify", "HEAD^{commit}").decode().strip()
    if git("status", "--porcelain=v1", "--untracked-files=all"):
        raise ValueError("release requires a clean committed worktree")
    return commit


def export_bundle(source: Path, target: Path):
    """Stream the exact approved commit. No filesystem glob or untracked overlay."""
    source = source.resolve(strict=True)
    commit = clean_commit(source)
    if target.is_symlink() or target.exists():
        raise FileExistsError("release destination must be new")
    target = target.resolve()
    if target.is_relative_to(source):
        raise ValueError("keep release output outside source")
    target.parent.mkdir(parents=True, exist_ok=True)
    copied = 0
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        root = Path(tmp)
        cmd = ["git", "--no-replace-objects", "archive", "--format=tar", commit]
        with subprocess.Popen(cmd, stdout=subprocess.PIPE, cwd=source) as proc:
            with tarfile.open(fileobj=proc.stdout, mode="r|") as archive:
                for item in archive:
                    relative = Path(item.name)
                    if relative.is_absolute() or ".." in relative.parts or "\\" in item.name:
                        raise ValueError("invalid archive path")
                    if item.isdir() or should_skip(relative):
                        continue
                    if not item.isfile():
                        raise ValueError("archive must contain regular files only")
                    path = root / relative
                    path.parent.mkdir(parents=True, exist_ok=True)
                    with archive.extractfile(item) as src, path.open("xb") as dst:
                        while block := src.read(1024 * 1024):
                            dst.write(block)
                    path.chmod(0o755 if item.mode & stat.S_IXUSR else 0o644)
                    copied += 1
            if proc.wait():
                raise ValueError("git archive failed")
        if not copied or not audit_project(root)["ok"]:
            raise ValueError("release audit failed")
        if clean_commit(source) != commit:
            raise ValueError("source changed during export")
        root.rename(target)
    return {"ok": True, "commit": commit, "files": copied}


def main():
    parser = argparse.ArgumentParser(description="Export a clean publishable project bundle")
    parser.add_argument("--source", default=str(ROOT))
    parser.add_argument("--target", required=True)
    args = parser.parse_args()
    result = export_bundle(Path(args.source), Path(args.target))
    print(result)


if __name__ == "__main__":
    main()
