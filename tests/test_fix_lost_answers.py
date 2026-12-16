"""PVAccess programs must not wait for an answer that will never come.

An IOC that is suspended still receives requests, but it does not answer them. If it is then
killed, the requests that were under way are lost, and the EPICS libraries do not report that.
"""

from __future__ import annotations

from contextlib import contextmanager
import os
import signal
import time
from types import SimpleNamespace

import pytest

from test_fix_event_logs import _pause
from test_fix_setpoints import _matrix
from test_fix_unsafe_values import _eventually
from test_hardware_moves import MoveIOC, ioc, server
from test_logger_files import _table
from test_logger_missing_samples import PRESET, RECONNECT, _pva_monitors
from test_release_workflows import _running

# Reads wait for -pendIOtime, but at least this long. See GetPVAValues.
SHORTEST_LIMIT = 5


@contextmanager
def _suspended(ioc):
  """The connections stay open, but nothing is answered."""
  _pause(ioc.process)
  try:
    time.sleep(0.5) # the program sends its next request
    yield
  finally:
    if os.name == "nt":
      import ctypes
      ctypes.windll.ntdll.NtResumeProcess(ctypes.c_void_p(int(ioc.process._handle)))
    else:
      ioc.process.send_signal(signal.SIGCONT)


def _lose_requests(ioc):
  with _suspended(ioc):
    ioc.process.kill()
    ioc.process.wait(timeout=10)


@pytest.fixture
def other_server(server, tmp_path):
  instance = MoveIOC(server.bin_dir, tmp_path)
  instance.prefix += "other:"
  try:
    instance.start()
    yield instance
  finally:
    instance.process.kill()
    instance.process.wait(timeout=10)
    instance.repeater.terminate()
    instance.repeater.wait(timeout=5)
    instance.log.close()
    instance.repeater_log.close()


def _logger(client, tmp_path, names, *options, providers={}):
  source = _pva_monitors(tmp_path / "source.sdds", names, "pva", "n")
  for name, provider in providers.items():
    source.write_text(source.read_text().replace(f" {name} pva ", f" {name} {provider} "))
  return _running(client, tmp_path, "sddspvalogger", source, tmp_path / "log.sdds", "-sampleInterval=0.05", "-logInterval=1",
                  "-flushInterval=1", "-pendIOtime=0.5", *options)


def _samples(tmp_path, log):
  """Wait for the first samples."""
  _eventually((tmp_path / "log.sdds").exists, log)
  time.sleep(1.5)


# --- Reads --------------------------------------------------------------------------------------

def test_pvalogger_goes_on_after_a_lost_request(ioc, tmp_path):
  """It waited forever, also after the IOC was back."""
  with _logger(ioc, tmp_path, {"V": ioc.pv("preset")}, f"-time={5 + RECONNECT}", "-onerror=skip") as (process, log):
    _samples(tmp_path, log)
    _lose_requests(ioc)
    ioc.start()
    restart = time.time()
    assert process.wait(timeout=40) == 0, log.read_text()
  rows = _table(tmp_path / "log.sdds", "Time", "V")
  assert {value for _, value in rows} == {2 * PRESET}
  assert rows[-1][0] > restart, "no sample after the IOC was back"


def test_pvalogger_ends_while_the_ioc_hangs(ioc, tmp_path):
  with _logger(ioc, tmp_path, {"V": ioc.pv("preset")}, "-time=4", "-onerror=skip") as (process, log):
    _samples(tmp_path, log)
    with _suspended(ioc):
      assert process.wait(timeout=4 + 2 * SHORTEST_LIMIT) == 0, log.read_text()
  assert 'did not respond to the "get" request' in log.read_text()


def test_pvalogger_waits_for_an_ioc_that_is_slow(ioc, tmp_path):
  """This is longer than -pendIOtime, which is often set for the connections only."""
  with _logger(ioc, tmp_path, {"V": ioc.pv("preset")}, "-time=6", "-onerror=usezero") as (process, log):
    _samples(tmp_path, log)
    with _suspended(ioc):
      time.sleep(SHORTEST_LIMIT - 2.5)
    assert process.wait(timeout=20) == 0, log.read_text()
  assert set(_table(tmp_path / "log.sdds", "V", "CAerrors")) == {(2 * PRESET, 0)}, log.read_text()


def test_pvalogger_with_an_ioc_that_stops_while_it_waits_for_another(ioc, other_server, tmp_path):
  """The value of the first IOC has arrived, but the program has not used it yet. It ended with an exception."""
  address = "EPICS_CA_ADDR_LIST"
  both = SimpleNamespace(env=dict(ioc.env, **{address: f"{ioc.env[address]} {other_server.env[address]}"}))
  names = {"first": ioc.pv("preset"), "second": other_server.pv("preset")}
  with _logger(both, tmp_path, names, "-time=8", "-onerror=usezero", providers={"second": "ca"}) as (process, log):
    _samples(tmp_path, log)
    with _suspended(other_server):
      ioc.stop()
      time.sleep(1) # the program notices it
    assert process.wait(timeout=20) == 0, log.read_text()
  rows = _table(tmp_path / "log.sdds", "first", "second", "CAerrors")
  assert rows[0] == (2 * PRESET, 2 * PRESET, 0), rows
  assert rows[-1] == (0, 2 * PRESET, 1), rows


def test_control_law_ends_after_a_lost_request(ioc, tmp_path):
  ioc.reset(50)
  ioc.put("double", 1)
  names = SimpleNamespace(pv=lambda name: "pva://" + ioc.pv(name))
  with _running(ioc, tmp_path, "sddspvacontrollaw", _matrix(names, tmp_path, [names.pv("move")]), tmp_path / "output.sdds",
                "-gain=0.001", "-steps=100000", "-interval=0.01") as (process, log):
    _eventually(lambda: ioc.value("move") < 49.99, log)
    _lose_requests(ioc)
    assert process.wait(timeout=20) == 1, log.read_text()
  assert ioc.pv("") in log.read_text(), "the message does not name the PV"


# --- Writes -------------------------------------------------------------------------------------

def _ramp(ioc, tmp_path):
  """Nothing is read during a ramp of cavput."""
  return _running(ioc, tmp_path, "cavput", f"-list={ioc.pv('move')}=100", "-provider=pva", "-ramp=steps=150,pause=0.02",
                  "-pendIoTime=1")


def test_ramp_ends_after_a_lost_request(ioc, tmp_path):
  ioc.reset(0)
  with _ramp(ioc, tmp_path) as (process, log):
    _eventually(lambda: ioc.value("move") > 1, log)
    _lose_requests(ioc)
    assert process.wait(timeout=20) == 1, log.read_text()
  assert f"no answer from {ioc.pv('move')}" in log.read_text()


def test_ramp_waits_for_an_ioc_that_is_slow(ioc, tmp_path):
  """A server may answer only after the new value is reached, so there is no time limit while it is connected."""
  ioc.reset(0)
  with _ramp(ioc, tmp_path) as (process, log):
    _eventually(lambda: ioc.value("move") > 1, log)
    with _suspended(ioc):
      time.sleep(SHORTEST_LIMIT + 2)
    assert process.wait(timeout=30) == 0, log.read_text()
  assert ioc.value("move") == 100
