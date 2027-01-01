"""Keep a live Mac research worker awake without keeping its display on."""

import logging
import os
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager


@contextmanager
def prevent_idle_sleep() -> Iterator[None]:
    """Hold an idle-sleep assertion for this worker, bounded by the parent lifetime."""
    if sys.platform != "darwin":
        yield
        return

    try:
        guard = subprocess.Popen(
            ["/usr/bin/caffeinate", "-i", "-w", str(os.getpid())],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env={},
        )
    except OSError:
        logging.getLogger(__name__).warning("Could not prevent idle sleep during research")
        yield
        return
    try:
        yield
    finally:
        try:
            guard.terminate()
            try:
                guard.wait(timeout=1)
            except subprocess.TimeoutExpired:
                guard.kill()
                guard.wait(timeout=1)
        except (OSError, subprocess.TimeoutExpired):
            logging.getLogger(__name__).warning("Could not stop the research sleep guard")
