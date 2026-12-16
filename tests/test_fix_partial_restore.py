"""One PV that can't be set must not keep sddspvasaverestore from restoring the others.

The second server ("other_ioc") stops and starts while the client and the first one keep running.
"""

from __future__ import annotations

import os
from types import SimpleNamespace

import pytest

from test_fix_final_values import _text, ioc, server
from test_fix_setpoints import _array, _matrix
from test_fix_unsafe_values import _eventually, _sdds, _waveform, posix_only
from test_ioc_compatibility import IOC
from test_release_workflows import _running

providers = pytest.mark.parametrize("provider", ["ca", "pva"])


@pytest.fixture(scope="module")
def other_server(server, tmp_path_factory):
  instance = IOC(server.bin_dir, tmp_path_factory.mktemp("other_ioc"))
  instance.prefix = f"second:{os.getpid()}:"
  try:
    yield instance
  finally:
    instance.stop()
    instance.repeater.terminate()
    instance.repeater.wait(timeout=5)
    instance.log.close()
    instance.repeater_log.close()


@pytest.fixture
def other_ioc(other_server):
  """It is not running when a test begins."""
  other_server.stop()
  return other_server


@pytest.fixture
def client(ioc, other_ioc):
  """Environment of programs that reach both servers with Channel Access, but only other_ioc with PVAccess.

  PVAccess uses only one of several servers with the same address.
  """
  address = "EPICS_CA_ADDR_LIST"
  return SimpleNamespace(env=dict(ioc.env, **{
    address: f"{ioc.env[address]} {other_ioc.env[address]}", "EPICS_PVA_ADDR_LIST": other_ioc.env["EPICS_PVA_ADDR_LIST"]}))


def _restore_file(path, default, rows):
  """rows holds (PV, value, present number of elements) for each PV, and another provider in some rows.

  A waveform has its values in a file of its own.
  """
  columns = [("ControlName", "string"), ("ValueString", "string"), ("IndirectName", "string"), ("CAError", "character"),
             ("Provider", "string"), ("ExpectNumeric", "character"), ("ExpectFieldType", "string"), ("ExpectElements", "long")]
  table = []
  for pv, value, elements, *other_provider in rows:
    provider = (*other_provider, default)[0]
    if elements > 1:
      _waveform(path.parent / f"{path.name}.{pv}", pv, "double", value)
      table.append((pv, "WaveformPV", pv, "n", provider, "y", "scalarArray", elements))
    else:
      table.append((pv, value, "-", "n", provider, "y", "scalar", 1))
  return _sdds(path, columns, [((), table)])


BAD_ROWS = {
  "not connected": ("missing", "5", 1),
  "waveform not connected": ("missing", [1.0, 2.0], 2),
  "out of range": ("integer", "3000000000", 1),
  "waveform out of range": ("waveSHORT", [1.0, 70000.0], 2),
  "not a number": ("integer", "word", 1),
  "unknown state": ("enum", "NOSUCHSTATE", 1),
}


@providers
@pytest.mark.parametrize("bad", BAD_ROWS.values(), ids=BAD_ROWS)
@pytest.mark.parametrize("position", [0, 3], ids=["first", "last"])
def test_restore_sets_the_other_pvs(ioc, tmp_path, provider, bad, position):
  name, value, elements = bad
  ioc.put("other", 0)
  ioc.put("text", "old")
  ioc.put("integer", 17)
  ioc.put("enum", "ON")
  ioc.run("sddswput", _waveform(tmp_path / "old.sdds", ioc.pv("waveSHORT"), "double", [3.0, 4.0]))
  ioc.run("sddswput", _waveform(tmp_path / "old.sdds", ioc.pv("waveDOUBLE"), "double", [0.0, 0.0]))
  rows = [(ioc.pv("other"), "6", 1), (ioc.pv("text"), "new", 1), (ioc.pv("waveDOUBLE"), [7.0, 8.0], 2)]
  rows.insert(position, (ioc.pv(name), value, elements))
  snapshot, log = _restore_file(tmp_path / "in.sdds", provider, rows), tmp_path / "restore.log"
  options = [f"-waveform=rootname={snapshot}", f"-logFile={log}", "-pendIOTime=1"]

  result = ioc.run("sddspvasaverestore", snapshot, "-restore", *options, check=False)

  assert result.returncode == 1, _text(result)
  assert ioc.pv(name) in _text(result)
  assert ioc.pv(name) in log.read_text()
  assert ioc.value("other") == 6, _text(result)
  assert ioc.get("text") == "new"
  assert _array(ioc, "waveDOUBLE") == [7, 8]
  assert (ioc.value("integer"), ioc.get("enum"), _array(ioc, "waveSHORT")) == (17, "ON", [3, 4])


def _daemon(ioc, snapshot, log):
  return [snapshot, "-restore", "-daemon", f'-triggerPV={ioc.pv("trigger")},ca', "-interval=0.1", "-pendIOTime=2", f"-logFile={log}"]


def _cycle(ioc, log):
  """Let the daemon restore once. Returns what it adds to its log file."""
  before = len(log.read_text()) if log.exists() else 0
  ioc.put("other", 0)
  ioc.put("trigger", 1)
  _eventually(lambda: ioc.value("trigger") == 0, log)
  return log.read_text()[before:]


@posix_only
@providers
def test_restore_daemon_sets_a_pv_that_connects_later(ioc, other_ioc, client, tmp_path, provider):
  """It ended if a PV was not connected. Without a reading, it could not set the PV later either."""
  pv, log = other_ioc.pv("double"), tmp_path / "restore.log"
  snapshot = _restore_file(tmp_path / "in.sdds", provider, [(pv, "5", 1), (ioc.pv("other"), "6", 1, "ca")])
  ioc.put("trigger", 1)
  ioc.put("other", 0)
  with _running(client, tmp_path, "sddspvasaverestore", *_daemon(ioc, snapshot, log)) as (process, _):
    _eventually(lambda: ioc.value("trigger") == 0, log) # the first restore does not wait for the trigger
    assert ioc.value("other") == 6, log.read_text()
    for _ in range(2):
      assert pv in _cycle(ioc, log), log.read_text()
      assert ioc.value("other") == 6

      other_ioc.start()
      _eventually(lambda: pv not in _cycle(ioc, log), log)
      assert float(other_ioc.get("double")) == 5
      assert ioc.value("other") == 6

      other_ioc.stop()
    assert process.poll() is None, log.read_text()


@posix_only
@providers
def test_restore_daemon_reports_each_restore_by_itself(ioc, tmp_path, provider):
  """A failure of an earlier restore was taken for one of the present restore, which had set nothing at all."""
  source, log = tmp_path / "in.sdds", tmp_path / "restore.log"
  rows = {name: (ioc.pv(name), value, 1) for name, value in
          [("locked", "5"), ("missing", "5"), ("integer", "3000000000"), ("other", "6")]}

  def use(*names):
    new = _restore_file(tmp_path / "new.sdds", provider, [rows[name] for name in names])
    new.replace(source)

  use("locked", "other")
  ioc.put("trigger", 1)
  ioc.put("other", 0)
  ioc.put("integer", 17)
  with _running(ioc, tmp_path, "sddspvasaverestore", *_daemon(ioc, source, log)) as (process, _):
    _eventually(lambda: ioc.value("trigger") == 0, log)
    for bad in ("locked", "missing", "integer", None, "locked", "integer", None):
      use(*filter(None, [bad, "other"]))
      report = _cycle(ioc, log)
      assert ioc.value("other") == 6, report
      errors = [line for line in report.splitlines() if line.startswith("Error")]
      assert all(ioc.pv(bad) in line for line in errors) if bad else not errors, report
      assert bool(errors) == bool(bad), report
    assert process.poll() is None, log.read_text()
  assert ioc.value("integer") == 17


@pytest.mark.parametrize("program,prefix", [("sddscontrollaw", ""), ("sddspvacontrollaw", ""), ("sddspvacontrollaw", "pva://")],
                         ids=["sddscontrollaw", "sddspvacontrollaw-ca", "sddspvacontrollaw-pva"])
@pytest.mark.parametrize("matched", [3, 2], ids=["all in the matrix", "d3 not in the matrix"])
@pytest.mark.parametrize("mode", ["-integral", "-proportional"])
def test_control_law_stops_without_its_waveform(ioc, other_ioc, client, tmp_path, program, prefix, matched, mode):
  """Only the PV that is written is lost. sddspvacontrollaw kept running, but it never wrote the waveform again."""
  other_ioc.start()
  ioc.put("double", 1)
  ioc.run("sddswput", _waveform(tmp_path / "read.sdds", ioc.pv("waveDOUBLE"), "double", [11.0, 12.0, 13.0]))
  written = other_ioc.pv("waveDOUBLE")
  waveforms = _sdds(tmp_path / "actuators.sdds", [("DeviceName", "string"), ("Index", "long")],
                    [((ioc.pv("waveDOUBLE"), prefix + written), [("d1", 0), ("d2", 1), ("d3", 2)])],
                    [("ReadWaveformPV", "string"), ("WriteWaveformPV", "string")])
  matrix = _matrix(ioc, tmp_path, ["d1", "d2", "d3"][:matched])
  with _running(client, tmp_path, program, matrix, tmp_path / "output.sdds", mode, "-gain=0.1", "-steps=1000", "-interval=0.1",
                "-pendIOTime=2", f"-waveforms={waveforms},actuator") as (process, log):
    _eventually(lambda: len(_array(other_ioc, "waveDOUBLE")) == 3, log)
    other_ioc.stop()
    assert process.wait(timeout=30) == 1, log.read_text()
  if program == "sddspvacontrollaw":
    assert written in log.read_text()
