"""Check the history worker's offline guard without creating a large fixture."""

import socket

import pytest

from scripts.v3_benchmark_history import offline_worker


def test_worker_blocks_socket_and_dns() -> None:
    with offline_worker(), socket.socket() as connection:
        with pytest.raises(RuntimeError, match="network disabled"):
            connection.connect(("127.0.0.1", 1))
        with pytest.raises(RuntimeError, match="network disabled"):
            connection.connect_ex(("127.0.0.1", 1))
        with pytest.raises(RuntimeError, match="network disabled"):
            socket.getaddrinfo("example.org", 443)
