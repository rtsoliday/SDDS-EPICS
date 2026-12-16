"""Values that were lost, not finite or not representable must not be used as if they were good.

Two local servers are used, so that one can hang or stop while the other keeps
running: the sddsSoftIOC of the session, and a softIocPVA (the ioc fixture).
"""

from __future__ import annotations

from contextlib import contextmanager
import os
import signal
import subprocess
import time
from types import SimpleNamespace

import pytest

from conftest import SoftIOC, _invoke, _executable, _sdds_executable, _unused_udp_port
from test_ioc_compatibility import ioc
from test_release_workflows import _running
from test_sdds6_validation import _pv_server_executable

posix_only = pytest.mark.skipif(os.name == "nt", reason="POSIX signal delivery")
control_programs = pytest.mark.parametrize("program", ["sddscontrollaw", "sddspvacontrollaw"])


def _sdds(path, columns, pages, parameters=()):
  """Write an ASCII file. pages holds (parameter values, rows) pairs."""
  def text(value):
    return f'"{value}"' if isinstance(value, str) else repr(value)
  lines = ["SDDS1"]
  lines += [f"&parameter name={name}, type={kind} &end" for name, kind in parameters]
  lines += [f"&column name={name}, type={kind} &end" for name, kind in columns]
  lines.append("&data mode=ascii &end")
  for values, rows in pages:
    lines += [text(value) for value in values] + [str(len(rows))]
    lines += [" ".join(text(value) for value in row) for row in rows]
  path.write_text("\n".join(lines) + "\n")
  return path


def _table(path, columns):
  """Read columns as rows of numbers."""
  result = _invoke([str(_sdds_executable("sdds2stream")), str(path), f"-columns={columns}"], dict(os.environ))
  assert result.returncode == 0, result.stderr
  return [tuple(map(float, line.split())) for line in result.stdout.splitlines() if line.strip()]


def _eventually(condition, log, timeout=30):
  deadline = time.monotonic() + timeout
  while time.monotonic() < deadline:
    if condition():
      return
    time.sleep(0.1)
  pytest.fail(f"expected state was not reached: {log.read_text()}")


@contextmanager
def _hung(ioc):
  """Stop the IOC from answering while its connections stay open."""
  ioc.process.send_signal(signal.SIGSTOP)
  try:
    yield
  finally:
    ioc.process.send_signal(signal.SIGCONT)


@pytest.fixture
def both(soft_ioc: SoftIOC, ioc):
  """Client environment that reaches both servers."""
  ioc.ensure_running()
  address = "EPICS_CA_ADDR_LIST"
  return SimpleNamespace(env=dict(ioc.env, **{
    address: f"{soft_ioc.environment[address]} {ioc.env[address]}",
    "LOG_HOST": "127.0.0.1", "LOG_PORT": "59999",
  }))


class RunControl:
  """The fields of a run control record, served as separate PVs."""

  FIELDS = {"SEM": "int", "HBT": "float", "USER": "string", "HOST": "string", "PID": "string",
            "DESC": "string", "STRT": "string", "ABRT": "int", "SUSP": "int", "HBTO": "int",
            "MSG": "string", "ALRM": "int"}

  def __init__(self, directory):
    executable = _pv_server_executable("sddspcas")
    self.name = f"pytest:rc:{os.getpid()}"
    port = _unused_udp_port()
    self.address = f"127.0.0.1:{port}"
    runtime = directory / "runcontrol"
    runtime.mkdir()
    self.env = dict(os.environ, EPICS_CA_AUTO_ADDR_LIST="NO", EPICS_CA_ADDR_LIST=self.address,
                    EPICS_CA_SERVER_PORT=str(port), EPICS_CAS_INTF_ADDR_LIST="127.0.0.1",
                    XDG_RUNTIME_DIR=str(runtime))
    definitions = _sdds(runtime / "pvs.sdds", [("ControlName", "string"), ("Type", "string")],
                        [((), [(self.name, "double"),
                               *((f"{self.name}.{field}", kind) for field, kind in self.FIELDS.items())])])
    self.log = (runtime / "server.log").open("w")
    self.process = subprocess.Popen([str(executable), str(definitions), "-standalone", "-executionTime=300"],
                                    env=self.env, stdout=self.log, stderr=subprocess.STDOUT)

  def start(self):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline and self.process.poll() is None:
      if self._client("cavput", f"-list={self.name}.SEM=1", "-pendIoTime=0.5").returncode == 0:
        return
      time.sleep(0.1)
    pytest.fail("run control server did not start")

  def _client(self, program, *arguments):
    return _invoke([str(_executable(program)), *arguments], self.env)

  def get(self, field):
    return self._client("cavget", f"-list={self.name}.{field}", "-noQuotes", "-pendIoTime=2").stdout.strip()

  def stop(self):
    if self.process.poll() is None:
      self.process.terminate()
      try:
        self.process.wait(timeout=5)
      except subprocess.TimeoutExpired:
        self.process.kill()
        self.process.wait(timeout=5)
    self.log.close()


@pytest.fixture
def run_control(tmp_path):
  server = RunControl(tmp_path)
  try:
    server.start()
    yield server
  finally:
    server.stop()


# --- 64-bit integer waveforms --------------------------------------------------------------------

BIG = 2**53


def _waveform(path, pv, kind, values):
  return _sdds(path, [("Waveform", kind)], [((pv,), [(value,) for value in values])], [("WaveformPV", "string")])


def _pva_waveform(ioc, tmp_path, name):
  output = tmp_path / "readback.sdds"
  ioc.run("sddswget", f"-PVnames={ioc.pv(name)}", output, "-provider=pva")
  result = ioc.run(_sdds_executable("sdds2stream"), output, "-columns=Waveform")
  return list(map(int, result.stdout.split()))


@pytest.mark.parametrize("kind,values", [("long64", [1, -4, BIG, 0, -BIG]), ("ulong64", [1, 4, BIG, 0, 5]),
                                         ("ulong", [1, 2**32 - 1, 0, 3, 5])])
@pytest.mark.parametrize("method", ["sddswput", "sddscasr"])
def test_wide_integer_waveform_is_written_exactly(ioc, tmp_path, method, kind, values):
  if method == "sddscasr" and os.name == "nt":
    pytest.skip("per-PV snapshot filenames contain colons from the test IOC PV names")
  ioc.ensure_running()
  pv = ioc.pv("waveINT64")
  ioc.run("sddswput", _waveform(tmp_path / "reset.sdds", pv, "double", [9.0] * 5))
  source = _waveform(tmp_path / f"wave.{pv}", pv, kind, values)

  if method == "sddswput":
    ioc.run("sddswput", source)
  else:
    snapshot = _sdds(tmp_path / "snapshot.sdds",
                     [("ControlName", "string"), ("ValueString", "string"), ("IndirectName", "string"),
                      ("CAError", "character")], [((), [(pv, "waveform", pv, "n")])])
    ioc.run("sddscasr", snapshot, "-restore", f"-waveform=rootname={tmp_path / 'wave'}", "-pendIOtime=2")

  assert _pva_waveform(ioc, tmp_path, "waveINT64") == values


@pytest.mark.parametrize("kind", ["long64", "ulong64"])
def test_waveform_monitor_reads_wide_integers(ioc, tmp_path, kind):
  ioc.ensure_running()
  pv, output = ioc.pv("waveINT64"), tmp_path / "monitor.sdds"
  values = [1, 4, BIG, 0, 5]
  ioc.run("sddswput", _waveform(tmp_path / "wave.sdds", pv, "long64", values))

  ioc.run("sddswmonitor", output, f"-PVnames={pv}", f"-dataType={kind}", "-steps=1", "-pendIOtime=2")

  result = ioc.run(_sdds_executable("sdds2stream"), output, f"-columns={pv}")
  assert list(map(int, result.stdout.split()))[:5] == values


@pytest.mark.parametrize("target,kind,value", [
  ("waveINT64", "long64", BIG + 1),   # Channel Access carries it as a double
  ("waveLONG", "long64", 3000000000), # does not fit the record
  ("waveLONG", "ulong", 3000000000),
  ("waveSHORT", "ushort", 40000),
  ("waveSHORT", "long", 40000),
  ("waveUSHORT", "ulong", 70000),
  ("waveINT64", "ulong64", 2**63),
  ("waveFLOAT", "ulong", 2**24 + 1),
])
def test_waveform_that_cannot_be_written_exactly_is_refused(ioc, tmp_path, target, kind, value):
  ioc.ensure_running()
  pv = ioc.pv(target)
  ioc.run("sddswput", _waveform(tmp_path / "before.sdds", pv, "short", [7, 8]))

  result = ioc.run("sddswput", _waveform(tmp_path / "wave.sdds", pv, kind, [1, value]), check=False)

  assert result.returncode == 1
  assert str(value) in result.stderr and pv in result.stderr
  if target == "waveFLOAT":
    assert list(map(float, ioc.get(target).split(",")[1:])) == [7, 8]
  else:
    assert _pva_waveform(ioc, tmp_path, target) == [7, 8]


# --- Lifetime program: trigger PV lost and found -------------------------------------------------

def test_lifetime_survives_loss_of_trigger_pv(soft_ioc, ioc, both, tmp_path):
  """An injection that happened while the trigger PV was gone must not be inside a fit."""
  source, output = tmp_path / "input.sdds", tmp_path / "lifetime.sdds"
  _sdds(source, [("ControlName", "string")], [((), [(soft_ioc.pv("range1"),)])])
  soft_ioc.put("double", "0")    # lifetime
  soft_ioc.put("range2", "1000") # injection period: no periodic update
  soft_ioc.put("range1", "1000")
  arguments = [source, output, "-sumSuffix=range1", "-minimumBPMs=1", "-minimumSamples=4",
               f'-triggerPV={ioc.pv("preset")}', f'-periodPV={soft_ioc.pv("range2")}',
               f'-lifetimePV={soft_ioc.pv("double")}', "-sampleInterval=0.02", "-stepThreshold=0",
               "-holdoff=0.1", "-units=s", "-verbose", "-pendIOtime=1"]

  def decay(start):
    for step in range(12):
      soft_ioc.put("range1", repr(start * (1 - 0.01 * step)))
      time.sleep(0.03)

  try:
    with _running(both, tmp_path, "sumSignalLifetime", *arguments) as (process, log):
      _eventually(output.exists, log)
      decay(1000)
      ioc.stop()
      _eventually(lambda: "disconnected; no lifetime updates" in log.read_text(), log)
      decay(5000) # the missed injection
      ioc.start()
      _eventually(lambda: "reconnected" in log.read_text() or process.poll() is not None, log)
      time.sleep(0.5)
      assert process.poll() is None, log.read_text()
      assert float(soft_ioc.get("double")) == 0, "the reconnection was taken for an injection"
      decay(5000)
      ioc.put("preset", 124)
      _eventually(lambda: float(soft_ioc.get("double")) != 0, log)
      time.sleep(0.2)
      process.send_signal(signal.SIGTERM if os.name == "nt" else signal.SIGINT)
      process.wait(timeout=10)
      text = log.read_text()
  finally:
    ioc.ensure_running()
  assert text.count("Injection update: lifetime") == 1, text
  # A fit across the missed injection would give a negative lifetime.
  assert float(soft_ioc.get("double")) > 0, text
  assert text.count("disconnected; no lifetime updates") == 1, text


# --- Control programs ----------------------------------------------------------------------------

@pytest.fixture
def matrix(soft_ioc, tmp_path):
  return _sdds(tmp_path / "matrix.sdds", [("CorrectorNames", "string"), (soft_ioc.pv("range1"), "double")],
               [((), [(soft_ioc.pv("double"), 1.0)])])


@control_programs
def test_control_law_stops_when_run_control_is_lost(soft_ioc, both, run_control, matrix, tmp_path, program):
  soft_ioc.put("range1", "0.001")
  soft_ioc.put("double", "0")
  both.env["EPICS_CA_ADDR_LIST"] += " " + run_control.address
  # A pause between corrections was skipped when the ping failed, so corrections ran freely.
  with _running(both, tmp_path, program, matrix, tmp_path / "output.sdds", "-steps=1000000", "-interval=1",
                "-gain=1", f"-runControlPV=string={run_control.name},pingTimeout=20",
                "-runControlDescription=string=test") as (process, log):
    _eventually(lambda: float(soft_ioc.get("double")) != 0 or process.poll() is not None, log)
    assert process.poll() is None, log.read_text()
    before = float(soft_ioc.get("double"))
    run_control.stop()
    assert process.wait(timeout=15) == 1, log.read_text()
  applied = round((before - float(soft_ioc.get("double"))) / 0.001)
  assert 0 <= applied <= 3, log.read_text()
  assert "Problem pinging the run control record" in log.read_text()


@control_programs
@pytest.mark.parametrize("value", ["nan", "inf"])
def test_control_law_does_not_use_nonfinite_readback(soft_ioc, matrix, tmp_path, program, value):
  soft_ioc.put("range1", value)
  soft_ioc.put("double", "3")
  try:
    result = soft_ioc.invoke(program, str(matrix), str(tmp_path / "output.sdds"), "-steps=2", "-interval=0.1",
                             "-gain=0.5", timeout=20)
  finally:
    soft_ioc.put("range1", "0")

  assert result.returncode == 1, result.stderr
  assert f"value for {soft_ioc.pv('range1')} is NaN or Inf" in result.stderr
  assert float(soft_ioc.get("double")) == 3


@control_programs
@pytest.mark.parametrize("order", [("bad",), ("bad", "good"), ("good", "bad")], ids="-".join)
@pytest.mark.parametrize("bad", [50.0, float("nan"), float("inf"), -float("inf")])
def test_control_law_applies_every_page_of_waveform_tests(soft_ioc, ioc, both, matrix, tmp_path, program, order, bad):
  ioc.run("sddswput", _waveform(tmp_path / "bad.sdds", ioc.pv("waveDOUBLE"), "double", [bad, 0.0]))
  ioc.run("sddswput", _waveform(tmp_path / "good.sdds", ioc.pv("waveFLOAT"), "double", [0.0, 0.0]))
  soft_ioc.put("range1", "1")
  soft_ioc.put("double", "0")
  pages = {"bad": ((ioc.pv("waveDOUBLE"),), [("d1", 0, -1.0, 1.0, 0), ("d2", 1, -1.0, 1.0, 0)]),
           "good": ((ioc.pv("waveFLOAT"),), [("d3", 0, -1.0, 1.0, 0), ("d4", 1, -1.0, 1.0, 0)])}
  tests = _sdds(tmp_path / "tests.sdds",
                [("DeviceName", "string"), ("Index", "long"), ("MinimumValue", "double"),
                 ("MaximumValue", "double"), ("Ignore", "short")],
                [pages[name] for name in order], [("WaveformPV", "string")])

  result = _invoke([str(_executable(program)), str(matrix), str(tmp_path / "output.sdds"), "-steps=3",
                    "-interval=0.2", "-gain=0.5", f"-waveforms={tests},test", "-verbose"], both.env, 20)

  assert f"number of waveform tests ={len(order)}" in result.stdout + result.stderr
  assert float(soft_ioc.get("double")) == 0, result.stderr


@pytest.mark.parametrize("program", ["sddsfeedforward", "sdds2dfeedforward"])
def test_feedforward_limits_each_actuator(soft_ioc, tmp_path, program):
  readbacks = [soft_ioc.pv("double"), soft_ioc.pv("skip")][:1 if program == "sddsfeedforward" else 2]
  actuators = {soft_ioc.pv("range1"): 100.0, soft_ioc.pv("range2"): 0.5}
  soft_ioc.put("double", "10")
  for name in ("skip", "range1", "range2"):
    soft_ioc.put(name, "0")
  if program == "sddsfeedforward":
    names, columns = ["ReadbackName"], ["ReadbackValue"]
    rows = {pv: [(0.0, 0.0), (10.0, change)] for pv, change in actuators.items()}
  else:
    names, columns = ["Readback1Name", "Readback2Name"], ["Readback1Value", "Readback2Value"]
    rows = {pv: [(0.0, 0.0, 0.0), (0.0, 10.0, 0.0), (10.0, 0.0, change), (10.0, 10.0, change)]
            for pv, change in actuators.items()}
  source = _sdds(tmp_path / "feedforward.sdds", [(name, "double") for name in columns + ["ActuatorValue"]],
                 [((*readbacks, pv, 1.0), rows[pv]) for pv in actuators],
                 [(name, "string") for name in names + ["ActuatorName"]] + [("ActuatorChangeLimit", "double")])

  soft_ioc.run(program, str(source), "-steps=1", "-interval=0.1")

  # The change of the first actuator is 100 times its limit, so the whole group is scaled by 1/100.
  assert float(soft_ioc.get("range1")) == pytest.approx(1)
  assert float(soft_ioc.get("range2")) == pytest.approx(0.005)


# --- Replies that do not arrive ------------------------------------------------------------------

@posix_only
@pytest.mark.parametrize("program,options,columns", [
  ("sddslogger", ["-sampleInterval=0.5", "-precision=double"], "signal,CAerrors"),
  ("sddsmonitor", ["-interval=0.5", "-precision=double"], "signal,CAerrors"),
  ("sddsstatmon", ["-interval=0.25", "-samplesPerStatistic=2", "-includeStatistics=mean", "-precision=double"],
   "signalMean,CAerrors"),
])
def test_loggers_report_unanswered_reads(ioc, tmp_path, program, options, columns):
  ioc.ensure_running()
  ioc.put("double", 5)
  source = _sdds(tmp_path / "input.sdds",
                 [("ControlName", "string"), ("ReadbackName", "string"), ("ReadbackUnits", "string"),
                  ("ScaleFactor", "double")], [((), [(ioc.pv("double"), "signal", "V", 10.0)])])
  output = tmp_path / "log.sdds"

  with _running(ioc, tmp_path, program, source, output, *options, "-steps=10", "-pendIOtime=0.4") as (process, log):
    _eventually(output.exists, log)
    time.sleep(1)
    with _hung(ioc):
      time.sleep(2)
    assert process.wait(timeout=30) == 0, log.read_text()

  rows = _table(output, columns)
  # Never an old value scaled again: zero with an error, or (sddsstatmon) read again until answered.
  expected = {(50.0, 0.0)} if program == "sddsstatmon" else {(50.0, 0.0), (0.0, 1.0)}
  assert set(rows) == expected, rows
  assert rows[0] == rows[-1] == (50.0, 0.0)


@posix_only
def test_logger_keeps_a_new_strobe_during_a_slow_read(soft_ioc, ioc, both, tmp_path):
  """Two more strobes arrive while the logger is reading the first sample."""
  source = _sdds(tmp_path / "input.sdds", [("ControlName", "string"), ("ReadbackName", "string")],
                 [((), [(ioc.pv("double"), "value")])])
  output = tmp_path / "log.sdds"
  soft_ioc.put("integer", "100")
  ioc.put("double", 4)
  with _running(both, tmp_path, "sddslogger", source, output, "-steps=2", "-pendIOtime=5",
                f"-dataStrobePV={soft_ioc.pv('integer')}") as (process, log):
    _eventually(lambda: "setup trigger" in log.read_text(), log)
    time.sleep(0.5)
    with _hung(ioc):
      soft_ioc.put("integer", "101")
      time.sleep(0.4)  # Allow the logger to claim 101 and start the blocked read.
      soft_ioc.put("integer", "102")
      soft_ioc.put("integer", "103")
      time.sleep(0.2)
    assert process.wait(timeout=10) == 0, log.read_text()
  assert _table(output, "Time,MissedStrobes,value") == [(101, 0, 4), (103, 1, 4)]


def test_logger_counts_errors_in_all_averaged_samples(soft_ioc, tmp_path):
  source = _sdds(tmp_path / "input.sdds",
                 [("ControlName", "string"), ("ReadbackName", "string"), ("ReadbackUnits", "string")],
                 [((), [(soft_ioc.pv("double"), "present", "V"), (soft_ioc.pv("absent"), "missing", "V")])])
  output = tmp_path / "log.sdds"

  soft_ioc.run("sddslogger", str(source), str(output), "-sampleInterval=0.05", "-logInterval=3", "-steps=6",
               "-pendIOtime=0.3", timeout=30)

  assert _table(output, "missing,CAerrors") == [(0.0, 3.0)] * 2


@posix_only
@pytest.mark.parametrize("program", ["sddswmonitor", "sddsvmonitor"])
def test_waveform_errors_are_kept_when_scalars_are_good(soft_ioc, ioc, both, tmp_path, program):
  ioc.ensure_running()
  scalars = _sdds(tmp_path / "scalars.sdds", [("ControlName", "string"), ("ReadbackName", "string")],
                  [((), [(soft_ioc.pv("double"), "scalar")])])
  output = tmp_path / "output.sdds"
  if program == "sddswmonitor":
    source = [output, f"-PVnames={ioc.pv('waveDOUBLE')}"]
  else:
    roots = _sdds(tmp_path / "roots.sdds", [("Rootname", "string")], [((), [(ioc.prefix,)])])
    suffixes = _sdds(tmp_path / "suffixes.sdds", [("Suffix", "string")], [((), [("double",)])])
    source = [output, f"-rootname={roots}", f"-suffix={suffixes}"]

  with _running(both, tmp_path, program, *source, f"-scalars={scalars}", "-steps=10", "-interval=0.5",
                "-pendIOtime=0.4") as (process, log):
    _eventually(output.exists, log)
    time.sleep(1)
    with _hung(ioc):
      time.sleep(2)
    assert process.wait(timeout=30) == 0, log.read_text()

  result = soft_ioc.run_sdds("sdds2stream", str(output), "-parameters=CAerrors")
  errors = list(map(int, result.stdout.split()))
  assert errors[0] == errors[-1] == 0 and max(errors) == 1, errors


@posix_only
@pytest.mark.parametrize("program", ["sddsfeedforward", "sdds2dfeedforward"])
def test_feedforward_holds_when_interlock_does_not_answer(soft_ioc, ioc, both, tmp_path, program):
  readback, actuator = soft_ioc.pv("range1"), soft_ioc.pv("range2")
  if program == "sddsfeedforward":
    source = _sdds(tmp_path / "feedforward.sdds", [("ReadbackValue", "double"), ("ActuatorValue", "double")],
                   [((readback, actuator), [(0.0, 0.0), (100.0, 100.0)])],
                   [("ReadbackName", "string"), ("ActuatorName", "string")])
  else:
    source = _sdds(tmp_path / "feedforward.sdds",
                   [("Readback1Value", "double"), ("Readback2Value", "double"), ("ActuatorValue", "double")],
                   [((readback, soft_ioc.pv("skip"), actuator),
                     [(0.0, 0.0, 0.0), (0.0, 10.0, 0.0), (100.0, 0.0, 100.0), (100.0, 10.0, 100.0)])],
                   [("Readback1Name", "string"), ("Readback2Name", "string"), ("ActuatorName", "string")])
  tests = _sdds(tmp_path / "tests.sdds",
                [("ControlName", "string"), ("MinimumValue", "double"), ("MaximumValue", "double")],
                [((), [(ioc.pv("double"), -1.0, 1.0)])])
  ioc.put("double", 0)
  soft_ioc.put("skip", "5")
  soft_ioc.put("range1", "1")
  soft_ioc.put("range2", "0")
  with _running(both, tmp_path, program, source, "-steps=1000", "-interval=0.2", "-pendIOtime=0.5",
                f"-testValues={tests}") as (process, log):
    _eventually(lambda: float(soft_ioc.get("range2")) == pytest.approx(1), log)
    with _hung(ioc):
      time.sleep(1.5)
      soft_ioc.put("range1", "2")
      time.sleep(2)
      assert float(soft_ioc.get("range2")) == pytest.approx(1), log.read_text()
    # It carries on once the interlock can be read again.
    _eventually(lambda: float(soft_ioc.get("range2")) == pytest.approx(2) or process.poll() is not None, log)
    assert process.poll() is None, log.read_text()


# --- sddspermissive ------------------------------------------------------------------------------

def test_permissive_alarms_for_nan_and_lost_pv(soft_ioc, ioc, both, run_control, tmp_path):
  source = _sdds(tmp_path / "permissive.sdds",
                 [("ControlName", "string"), ("Description", "string"), ("MinimumValue", "double"),
                  ("MaximumValue", "double")],
                 [((), [(soft_ioc.pv("range1"), "first bad", 0.0, 10.0), (ioc.pv("preset"), "second bad", 0.0, 200.0)])])
  soft_ioc.put("range1", "5")
  both.env["EPICS_CA_ADDR_LIST"] += " " + run_control.address

  def state():
    return run_control.get("MSG"), run_control.get("ALRM")

  try:
    with _running(both, tmp_path, "sddspermissive", source, "-verbose",
                  f"-runControlPV=string={run_control.name},pingTimeout=20") as (process, log):
      _eventually(lambda: "All PVs in range" in log.read_text() or state()[0] == "Running", log)
      soft_ioc.put("range1", "nan")
      _eventually(lambda: state() == ("first bad", "1"), log)
      soft_ioc.put("range1", "5")
      _eventually(lambda: state() == ("Running", "0"), log)
      ioc.stop() # no value arrives to report this
      _eventually(lambda: state() == ("second bad", "1"), log)
      ioc.start()
      _eventually(lambda: state() == ("Running", "0"), log, timeout=60)
      assert process.poll() is None, log.read_text()
      assert "preset is not connected" in log.read_text()
      assert "range1 is out of range" in log.read_text()
  finally:
    soft_ioc.put("range1", "0")
    ioc.ensure_running()


def test_permissive_mask_ends_when_mask_pv_is_lost(soft_ioc, ioc, both, run_control, tmp_path):
  source = _sdds(tmp_path / "permissive.sdds",
                 [("ControlName", "string"), ("Description", "string"), ("MinimumValue", "double"),
                  ("MaximumValue", "double")],
                 [((ioc.pv("preset"), 100.0, 200.0), [(soft_ioc.pv("range1"), "masked bad", 0.0, 10.0)])],
                 [("MaskControlName", "string"), ("MaskMinimumValue", "double"), ("MaskMaximumValue", "double")])
  soft_ioc.put("range1", "50") # out of range, but masked
  both.env["EPICS_CA_ADDR_LIST"] += " " + run_control.address

  def state():
    return run_control.get("MSG"), run_control.get("ALRM")

  try:
    with _running(both, tmp_path, "sddspermissive", source, "-verbose",
                  f"-runControlPV=string={run_control.name},pingTimeout=20") as (process, log):
      _eventually(lambda: state() == ("Running", "0"), log)
      ioc.stop()
      _eventually(lambda: state() == ("masked bad", "1"), log)
      ioc.start()
      _eventually(lambda: state() == ("Running", "0"), log, timeout=60)
      assert process.poll() is None, log.read_text()
  finally:
    soft_ioc.put("range1", "0")
    ioc.ensure_running()
