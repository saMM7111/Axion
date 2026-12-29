import sys
from time import monotonic

import pytest
from traci.exceptions import FatalTraCIError

from axion import simulation


def test_unresponsive_sumo_child_is_reaped(monkeypatch, tmp_path) -> None:
    command = [sys.executable, "-c", """
import socket
import sys
import time

with socket.socket() as listener:
    listener.bind(('127.0.0.1', int(sys.argv[-1])))
    listener.listen(1)
    client, _ = listener.accept()
    with client:
        time.sleep(30)
"""]
    popen = simulation.subprocess.Popen
    processes = []

    def capture_child(*args, **kwargs):
        process = popen(*args, **kwargs)
        processes.append(process)
        return process

    monkeypatch.setattr(simulation.subprocess, "Popen", capture_child)
    monkeypatch.setattr(simulation, "SUMO_IO_TIMEOUT", 0.2)
    monkeypatch.setattr(simulation, "SUMO_EXIT_TIMEOUT", 0.4)
    start = monotonic()
    with pytest.raises(FatalTraCIError):
        with simulation.sumo_connection(command, tmp_path / "sumo.log") as connection:
            connection.getVersion()

    assert processes[0].returncode is not None
    assert monotonic() - start < 5
