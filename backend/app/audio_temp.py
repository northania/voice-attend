"""Private decoder paths, with recovery for interrupted processes."""

import asyncio
import os
from contextlib import contextmanager
from pathlib import Path
from shutil import rmtree
from tempfile import TemporaryDirectory, gettempdir
from time import time

PREFIX = "voiceattend-audio-lease-"
LEASE_FILE = ".lease"
ORPHAN_GRACE_SECONDS = 3600


def lock_file(handle) -> None:
    if os.name == "nt":
        import msvcrt

        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


@contextmanager
def temporary_audio_directory():
    with TemporaryDirectory(prefix=PREFIX) as name:
        directory = Path(name)
        with (directory / LEASE_FILE).open("xb") as lease:
            lease.write(b"1")
            lease.flush()
            lock_file(lease)
            yield directory


def remove_orphaned_audio(root: Path, now: float) -> None:
    for directory in root.glob(f"{PREFIX}*"):
        lease = directory / LEASE_FILE
        try:
            if directory.is_symlink() or lease.is_symlink():
                continue
            if not lease.is_file() or now - lease.stat().st_mtime < ORPHAN_GRACE_SECONDS:
                continue
            # A live decoder keeps the lease locked. Closing the probe handle
            # before deletion permits cleanup on Windows.
            with lease.open("r+b") as handle:
                lock_file(handle)
        except OSError:
            continue
        rmtree(directory, ignore_errors=True)


async def recover_audio_files() -> None:
    while True:
        await asyncio.to_thread(remove_orphaned_audio, Path(gettempdir()), time())
        await asyncio.sleep(300)
