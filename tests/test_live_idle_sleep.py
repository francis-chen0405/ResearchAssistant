"""The Mac sleep guard is scoped to the live worker, including exceptional exits."""

import os
import subprocess
from unittest.mock import patch

import pytest

from researchassistant.platform_support import idle_sleep


def test_worker_exception_releases_sleep_guard() -> None:
    with (
        patch.object(idle_sleep.sys, "platform", "darwin"),
        patch.object(idle_sleep.subprocess, "Popen") as launch,
    ):
        with pytest.raises(RuntimeError, match="cancelled"), idle_sleep.prevent_idle_sleep():
            launch.assert_called_once_with(
                ["/usr/bin/caffeinate", "-i", "-w", str(os.getpid())],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env={},
            )
            launch.return_value.terminate.assert_not_called()
            raise RuntimeError("cancelled")
        launch.return_value.terminate.assert_called_once()
        launch.return_value.wait.assert_called_once_with(timeout=1)


def test_sleep_guard_is_optional() -> None:
    with patch.object(idle_sleep.subprocess, "Popen", side_effect=OSError) as launch:
        with patch.object(idle_sleep.sys, "platform", "linux"), idle_sleep.prevent_idle_sleep():
            launch.assert_not_called()
        with patch.object(idle_sleep.sys, "platform", "darwin"), idle_sleep.prevent_idle_sleep():
            launch.assert_called_once()
