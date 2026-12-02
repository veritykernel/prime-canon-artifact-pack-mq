"""Bounded, descriptor-relative YAML access for repository render updates."""

from __future__ import annotations

import hashlib
import os
import secrets
import stat
from pathlib import Path


MAX_YAML_BYTES = 16 * 1024 * 1024
DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
READ_FLAGS = os.O_RDONLY | os.O_NOFOLLOW


def _parent_fd(repo: Path, path: Path) -> tuple[int, str]:
    if not repo.is_absolute():
        raise SystemExit("unsafe repository YAML path")
    try:
        parts = path.relative_to(repo).parts
    except ValueError as exc:
        raise SystemExit("unsafe repository YAML path") from exc
    components = (*repo.parts[1:], *parts[:-1])
    if not parts or any(part in ("", ".", "..") for part in (*components, parts[-1])):
        raise SystemExit("unsafe repository YAML path")
    fd: int | None = None
    try:
        fd = os.open("/", DIR_FLAGS)
        for component in components:
            next_fd = os.open(component, DIR_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = next_fd
        return fd, parts[-1]
    except OSError as exc:
        if fd is not None:
            os.close(fd)
        raise SystemExit(f"unsafe repository YAML parent: {exc}") from exc


def _read_regular(parent_fd: int, name: str) -> bytes:
    try:
        fd = os.open(name, READ_FLAGS, dir_fd=parent_fd)
    except OSError as exc:
        raise SystemExit(f"unsafe repository YAML leaf: {exc}") from exc
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_YAML_BYTES:
            raise SystemExit("repository YAML must be a bounded regular file")
        raw = stream.read(MAX_YAML_BYTES + 1)
    if len(raw) > MAX_YAML_BYTES:
        raise SystemExit("repository YAML exceeds byte limit")
    return raw


def read_repo_yaml(repo: Path, path: Path) -> bytes:
    parent_fd, name = _parent_fd(repo, path)
    try:
        return _read_regular(parent_fd, name)
    finally:
        os.close(parent_fd)


def replace_repo_yaml(
    repo: Path, path: Path, raw: bytes, *, expected_sha256: str | None = None
) -> None:
    if len(raw) > MAX_YAML_BYTES:
        raise SystemExit("repository YAML output exceeds byte limit")
    parent_fd, name = _parent_fd(repo, path)
    temp_name = f".{name}.{secrets.token_hex(12)}.tmp"
    created = False
    try:
        try:
            prior = _read_regular(parent_fd, name)
        except SystemExit as exc:
            if expected_sha256 is not None or not isinstance(exc.__cause__, FileNotFoundError):
                raise
        else:
            if expected_sha256 is not None and hashlib.sha256(prior).hexdigest() != expected_sha256:
                raise SystemExit("repository YAML changed after read")
        fd = os.open(
            temp_name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
            0o644, dir_fd=parent_fd,
        )
        created = True
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        # Replacing a directory entry never follows a swapped final symlink.
        os.replace(temp_name, name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
    finally:
        if created:
            try:
                os.unlink(temp_name, dir_fd=parent_fd)
            except FileNotFoundError:
                pass
        os.close(parent_fd)
