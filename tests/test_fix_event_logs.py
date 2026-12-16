"""Loggers that follow events must keep every event, at the right time, and must keep running.

Covers sddssynchlog, sddslogonchange and sddsalarmlog, the waits of sddsvmonitor after a lost
connection, the glitch threshold of sddsmonitor, and the sleep function for Windows.
"""

from __future__ import annotations

import os
from pathlib import Path
import re
import time
from types import SimpleNamespace

import pytest

from conftest import _invoke, _sdds_executable
from test_cli_option_inventory import REPOSITORY_ROOT
from test_fix_logger_values import RECONNECT, LoggerIOC, _texts
from test_fix_unsafe_values import _eventually, _sdds, _table
from test_glitchlogger_rollover import _midnight_timezone
from test_ioc_compatibility import ROOT, epics_bin
from test_release_workflows import _running

FAST = 100
# tick rises by 1 every 0.1 s, and slow follows at the same time.  Every second time, history gets
# its last four values.  step rises three times in a row every 0.1 s.  swing goes from no alarm to
# a minor one and back.
RECORDS = '''
record(calc,"$(P)tick") { field(SCAN,".1 second") field(INPA,"$(P)tick") field(CALC,"A+1") field(FLNK,"$(P)tock") }
record(calc,"$(P)tock") { field(INPA,"$(P)tick") field(CALC,"A+1000") field(FLNK,"$(P)slow") }
record(calc,"$(P)slow") { field(INPA,"$(P)tick") field(CALC,"A*0.5") field(FLNK,"$(P)half") }
record(calcout,"$(P)half") { field(INPA,"$(P)tick") field(CALC,"A%2") field(OOPT,"When Zero") field(OUT,"$(P)history.PROC PP") }
record(compress,"$(P)history") { field(ALG,"Circular Buffer") field(NSAM,"4") field(INP,"$(P)tick NPP") }
record(fanout,"$(P)thrice") { field(SCAN,".1 second") field(LNK1,"$(P)step") field(LNK2,"$(P)step") field(LNK3,"$(P)step") }
record(calc,"$(P)step") { field(INPA,"$(P)step") field(CALC,"A+1") }
record(calc,"$(P)swing") { field(SCAN,".2 second") field(INPA,"$(P)swing") field(CALC,"1-A") field(HIGH,"1") field(HSV,"MINOR") }
''' + "".join(f'record(calc,"$(P)fast{i}") {{ field(SCAN,".1 second") field(INPA,"$(P)fast{i}") field(CALC,"A+1") }}\n'
              for i in range(FAST))


class EventIOC(LoggerIOC):

  def __init__(self, bin_dir, directory):
    super().__init__(bin_dir, directory)
    with self.db.open("a") as stream:
      stream.write(RECORDS)


@pytest.fixture(scope="module")
def server(tmp_path_factory):
  bin_dir = epics_bin(Path(os.environ.get("EPICS_BASE", ROOT.parent / "epics-base")).resolve())
  if bin_dir is None:
    pytest.skip("these tests require a built softIocPVA; set EPICS_BASE (and EPICS_HOST_ARCH)")
  instance = EventIOC(bin_dir, tmp_path_factory.mktemp("event_ioc"))
  try:
    instance.start()
    yield instance
  finally:
    instance.stop()
    instance.repeater.terminate()
    instance.repeater.wait(timeout=5)
    instance.log.close()
    instance.repeater_log.close()


@pytest.fixture
def ioc(server):
  server.ensure_running()
  return server


def _controls(ioc, path, *names, **columns):
  """Input file with one row for each PV. columns: name=(type, value of each PV)."""
  return _sdds(path, [("ControlName", "string"), ("ReadbackName", "string"), ("ReadbackUnits", "string"),
                      *((name, kind) for name, (kind, _) in columns.items())],
               [((), [(ioc.pv(name), name, "", *(values[i] for _, values in columns.values())) for i, name in enumerate(names)])])


def _steps(values):
  """Differences between neighbours."""
  return {b - a for a, b in zip(values, values[1:])}


# --- sddssynchlog -------------------------------------------------------------------------------

def _synchlog(ioc, tmp_path, *arguments, scalars=("tick", "tock"), timeout=40):
  output = tmp_path / "output.sdds"
  ioc.run("sddssynchlog", _controls(ioc, tmp_path / "controls.sdds", *scalars), output, "-synchInterval=0.05",
          "-precision=double", "-connectTimeout=5", "-timeLimit=30", *arguments, timeout=timeout)
  return output


@pytest.mark.parametrize("samples,options", [(10, []), (30, ["-pendEventTime=0.2"]), (1, ["-pendEventTime=0.5"]),
                                             (3, ["-pendEventTime=2"])], ids=["default", "long", "one", "few"])
def test_synchlog_takes_the_samples_that_were_asked_for(ioc, tmp_path, samples, options):
  """With the default -pendEventTime, more samples arrived than the page had rows for, and nothing was written."""
  rows = _table(_synchlog(ioc, tmp_path, f"-samples={samples}", *options), "Sample,tick,tock")
  assert [row[0] for row in rows] == list(range(samples))
  assert _steps([row[1] for row in rows]) <= {1}
  assert {row[2] - row[1] for row in rows} == {1000}


def test_synchlog_with_slow_data_and_several_steps(ioc, tmp_path):
  """slow changes at the same times as tick, so the interpolated value is known for every sample."""
  slow = _controls(ioc, tmp_path / "slow.sdds", "slow", "quiet", ScaleFactor=("double", [4.0, 2.0]))
  output = _synchlog(ioc, tmp_path, "-samples=8", "-steps=3", "-interval=1", "-pendEventTime=0.2", f"-slowData={slow}")
  rows = _table(output, "Sample,tick,slow,quiet")
  assert [row[0] for row in rows] == list(range(8)) * 3
  for step in range(3):
    page = rows[8 * step:8 * step + 8]
    assert _steps([row[1] for row in page]) == {1}
    # The first value of a PV has no useful time, so that the first samples may be less exact.
    assert [row[2] for row in page[2:]] == pytest.approx([2 * row[1] for row in page[2:]], abs=0.2)
  # quiet, 3, did not change during the run
  assert {row[3] for row in rows} == {6}


def test_synchlog_with_waveforms(ioc, tmp_path):
  """history changes at every second change of tick. Only these samples count."""
  waveforms = _sdds(tmp_path / "waveforms.sdds", [("WaveformPV", "string"), ("WaveformName", "string")],
                    [((4,), [(ioc.pv("history"), "history")])], [("WaveformLength", "long")])
  output = _synchlog(ioc, tmp_path, "-samples=6", "-pendEventTime=0.2", f"-waveformData={waveforms}", scalars=["tick"])
  result = _invoke([str(_sdds_executable("sdds2stream")), str(output), "-parameters=tick"], dict(os.environ))
  ticks = [float(value) for value in result.stdout.split()]
  assert len(ticks) == 6 and _steps(ticks) == {2}
  values = [row[0] for row in _table(output, "history")]
  assert values == [tick + offset for tick in ticks for offset in (-6, -4, -2, 0)]


# --- sddslogonchange and sddsalarmlog -----------------------------------------------------------

event_programs = pytest.mark.parametrize("program", ["sddslogonchange", "sddsalarmlog"])


def _log(ioc, tmp_path, program, source, *options, name="output.sdds"):
  return _running(ioc, tmp_path, program, source.as_posix(), (tmp_path / name).as_posix(), "-pendEventTime=0.1",
                  "-connectTimeout=5", *options)


@pytest.fixture
def alarm(ioc):
  """Raise a MAJOR alarm on a record, without a change of its value."""
  changed = []

  def raise_alarm(name):
    changed.append(name)
    ioc.put(f"{name}.DISS", "MAJOR")
    ioc.put(f"{name}.DISA", 1)
    ioc.put(f"{name}.PROC", 1)

  yield raise_alarm
  for name in changed:
    ioc.put(f"{name}.DISA", 0)
    ioc.put(f"{name}.PROC", 1)


@pytest.mark.parametrize("name", ["double", "text", "waveDOUBLE"])
@pytest.mark.parametrize("options,severities", [(["-logAlarms"], [0, 2]), (["-logAlarms", "-requireChange=both"], [0, 2]), ([], [0])],
                         ids=["logAlarms", "requireChange", "values only"])
def test_alarm_is_logged_without_a_change_of_the_value(ioc, alarm, tmp_path, name, options, severities):
  length = 16 if name.startswith("wave") else 1
  ioc.put(name, 5)
  source = _controls(ioc, tmp_path / "controls.sdds", name, ExpectFieldType=("string", ["scalarArray" if length > 1 else "scalar"]),
                     ExpectElements=("long", [length]))
  with _log(ioc, tmp_path, "sddslogonchange", source, "-logInitialValues", "-timeDuration=4", *options) as (process, log):
    time.sleep(2)
    alarm(name)
    assert process.wait(timeout=20) == 0, log.read_text()
  output = tmp_path / "output.sdds"
  rows = len(severities)
  assert _table(output, "WaveformLength") == [(length if length > 1 else 0,)] * length * rows
  if options:
    assert [row[0] for row in _table(output, "AlarmSeverityIndex")] == [value for value in severities for _ in range(length)]
  if name == "text":
    assert _texts(output, "StringValue") == ["5"] * rows
  else:
    values = [row[0] for row in _table(output, "Value")]
    assert values[::length] == [5] * rows


@event_programs
def test_alarm_is_logged_if_its_related_value_cannot_be_read(ioc, alarm, tmp_path, program):
  source = _controls(ioc, tmp_path / "controls.sdds", "double", "swing", RelatedControlName=("string", [ioc.pv("guarded")] * 2))
  ioc.put("double", 5)
  options = ["-timeDuration=4"] + (["-logAlarms", "-logInitialValues"] if program == "sddslogonchange" else [])
  ioc.set_guarded_read(False)
  try:
    time.sleep(0.5)
    with _log(ioc, tmp_path, program, source, *options) as (process, log):
      time.sleep(2)
      alarm("double")
      assert process.wait(timeout=20) == 0, log.read_text()
  finally:
    ioc.set_guarded_read(True)
  output = tmp_path / "output.sdds"
  rows = _table(output, "ControlNameIndex,AlarmSeverityIndex")
  texts = _texts(output, "RelatedValueString")
  assert (0, 2) in rows, log.read_text()
  # swing changes 5 times per second
  swing = [severity for index, severity in rows if index == 1]
  assert len(swing) >= 10 and set(swing[::2]) | {0, 1} == {0, 1} and swing[::2] != swing[1::2][:len(swing[::2])], rows
  # The reason takes the place of the value.
  assert len(texts) == len(rows) and all(texts), texts


@pytest.fixture
def other_server(server, tmp_path):
  instance = EventIOC(server.bin_dir, tmp_path)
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


def _pause(process):
  """Stop a server without the end of its connections."""
  if os.name == "nt":
    import ctypes
    assert ctypes.windll.ntdll.NtSuspendProcess(ctypes.c_void_p(int(process._handle))) == 0
  else:
    import signal
    process.send_signal(signal.SIGSTOP)


@event_programs
@pytest.mark.parametrize("lost,reason", [(False, "timeout"), (True, "disconnect")])
def test_alarm_is_logged_if_the_server_of_its_related_value_hangs(ioc, other_server, alarm, tmp_path, program, lost, reason):
  """The request was sent, but the answer never comes, or it comes when the connection ends."""
  address = "EPICS_CA_ADDR_LIST"
  both = SimpleNamespace(env=dict(ioc.env, **{address: f"{ioc.env[address]} {other_server.env[address]}"}))
  ioc.put("double", 5)
  source = _controls(ioc, tmp_path / "controls.sdds", "double", RelatedControlName=("string", [other_server.pv("quiet")]))
  options = ["-timeDuration=6"] + (["-logAlarms"] if program == "sddslogonchange" else [])
  with _log(both, tmp_path, program, source, *options) as (process, log):
    time.sleep(2)
    _pause(other_server.process)
    alarm("double")
    if lost:
      other_server.process.kill()
    # The CA library waits 30 s for a server that hangs before it closes the connection.
    assert process.wait(timeout=60) == 0, log.read_text()
  assert _table(tmp_path / "output.sdds", "ControlNameIndex,AlarmSeverityIndex") == [(0, 2)], log.read_text()
  assert reason in _texts(tmp_path / "output.sdds", "RelatedValueString")[0]


def test_rapid_changes_with_a_related_value_are_all_logged(ioc, tmp_path):
  """A change that came before the answer for the last one was logged twice, and the last one never."""
  source = _controls(ioc, tmp_path / "controls.sdds", "step", RelatedControlName=("string", [ioc.pv("quiet")]))
  with _log(ioc, tmp_path, "sddslogonchange", source, "-logInitialValues", "-timeDuration=3") as (process, log):
    assert process.wait(timeout=20) == 0, log.read_text()
  values = [row[0] for row in _table(tmp_path / "output.sdds", "Value")]
  assert len(values) > 60 and _steps(values) == {1}, values
  assert set(_texts(tmp_path / "output.sdds", "RelatedValueString")) == {"3"}


ZONES = pytest.mark.parametrize("zone", ["UTC0", "CST6CDT", "PST8PDT"])


@ZONES
@pytest.mark.parametrize("name,options", [("tick", []), ("text", []), ("waveDOUBLE", []), ("tick", ["-sddslogger"])])
def test_ioc_time_does_not_depend_on_the_time_zone(ioc, tmp_path, zone, name, options):
  length = 16 if name.startswith("wave") else 1
  source = _controls(ioc, tmp_path / "controls.sdds", name, ExpectFieldType=("string", ["scalarArray" if length > 1 else "scalar"]),
                     ExpectElements=("long", [length]))
  client = SimpleNamespace(env=dict(ioc.env, TZ=zone))
  with _log(client, tmp_path, "sddslogonchange", source, "-timeDuration=2", "-includeTimeOfDay", *options) as (process, log):
    time.sleep(1)
    if name != "tick":
      ioc.put(name, time.time() % 1000)
    now = time.time()
    assert process.wait(timeout=20) == 0, log.read_text()
  output = tmp_path / "output.sdds"
  times = _table(output, "Time,TimeWS")
  assert times
  for ioc_time, client_time in times:
    assert ioc_time == pytest.approx(now, abs=5) and client_time == pytest.approx(now, abs=5)
  if not options:
    for ioc_hour, client_hour in _table(output, "TimeOfDay,TimeOfDayWS"):
      assert ioc_hour == pytest.approx(client_hour, abs=0.002)


@ZONES
def test_alarm_time_does_not_depend_on_the_time_zone(ioc, tmp_path, zone):
  client = SimpleNamespace(env=dict(ioc.env, TZ=zone))
  source = _controls(ioc, tmp_path / "controls.sdds", "swing")
  with _log(client, tmp_path, "sddsalarmlog", source, "-timeDuration=2") as (process, log):
    assert process.wait(timeout=20) == 0, log.read_text()
  hours = _table(tmp_path / "output.sdds", "TimeOfDay,TimeOfDayWS")
  assert len(hours) > 3
  for ioc_hour, client_hour in hours:
    assert ioc_hour == pytest.approx(client_hour, abs=0.002)


@ZONES
def test_synchlog_time_does_not_depend_on_the_time_zone(ioc, tmp_path, monkeypatch, zone):
  monkeypatch.setitem(ioc.env, "TZ", zone)
  stamps = tmp_path / "stamps.sdds"
  output = _synchlog(ioc, tmp_path, "-samples=3", "-pendEventTime=0.3", f"-saveTimeStamps={stamps}")
  now = time.time()
  assert [row[0] for row in _table(output, "Time")] == pytest.approx([now] * 3, abs=5)
  assert _table(stamps, ioc.pv("tick"))[0][0] == pytest.approx(now, abs=5)


def _fast_values(paths, count=FAST):
  """Values of each of the fast PVs, in the order of the files."""
  values = {index: [] for index in range(count)}
  for path in paths:
    for index, value in _table(path, "ControlNameIndex,Value"):
      values[int(index)].append(value)
  return values


def test_changes_are_kept_while_the_file_is_written(ioc, tmp_path):
  """1000 changes per second, and the file is written at least every 0.01 s."""
  source = _controls(ioc, tmp_path / "controls.sdds", *(f"fast{i}" for i in range(FAST)))
  arguments = [source.as_posix(), (tmp_path / "output.sdds").as_posix(), "-pendEventTime=0.01", "-connectTimeout=5",
               "-timeDuration=8", "-logInitialValues"]
  with _running(ioc, tmp_path, "sddslogonchange", *arguments) as (process, log):
    assert process.wait(timeout=40) == 0, log.read_text()
  for index, values in _fast_values([tmp_path / "output.sdds"]).items():
    assert len(values) > 60 and _steps(values) == {1}, f"fast{index}: {values}"


def test_changes_at_midnight_are_kept(ioc, tmp_path):
  """The changes that came while the file of the new day was set up were dropped."""
  zone, boundary = _midnight_timezone(6)
  client = SimpleNamespace(env=dict(ioc.env, TZ=zone))
  source = _controls(ioc, tmp_path / "controls.sdds", *(f"fast{i}" for i in range(FAST)))
  with _log(client, tmp_path, "sddslogonchange", source, "-logInitialValues", "-dailyFiles", "-timeDuration=9", name="log") as (process, log):
    _eventually(lambda: list(tmp_path.glob("log-*")), log, timeout=5)
    assert time.time() < boundary - 1, "the program started too late"
    assert process.wait(timeout=40) == 0, log.read_text()
  files = sorted(tmp_path.glob("log-*"), key=lambda path: path.stat().st_mtime)
  assert len(files) == 2, files
  for index, values in _fast_values(files).items():
    # The new file starts with the present value, which the old one may have already.
    assert len(values) > 60 and _steps(values) <= {0, 1} and len(values) - len(set(values)) <= 1, f"fast{index}: {values}"


# --- sddsvmonitor -------------------------------------------------------------------------------

def _vectors(ioc, tmp_path):
  roots = _sdds(tmp_path / "roots.sdds", [("Rootname", "string")], [((), [(ioc.prefix,)])])
  suffixes = _sdds(tmp_path / "suffixes.sdds", [("Suffix", "string")], [((), [("tick",)])])
  return [tmp_path / "output.sdds", f"-rootname={roots.as_posix()}", f"-suffix={suffixes.as_posix()}", "-onCAerror=skippage", "-pendIOtime=2"]


def test_vector_monitor_keeps_its_interval_without_a_connection(ioc, tmp_path):
  """All steps were used up within a moment, so that nothing was logged when the PVs came back."""
  arguments = [*_vectors(ioc, tmp_path), f"-steps={2 * (RECONNECT + 12)}", "-interval=0.5"]
  with _running(ioc, tmp_path, "sddsvmonitor", *arguments) as (process, log):
    _eventually(lambda: arguments[0].exists(), log)
    time.sleep(2)
    ioc.stop()
    time.sleep(2)
    ioc.start()
    started = time.time()
    assert process.wait(timeout=RECONNECT + 40) == 0, log.read_text()
  times = [float(text) for text in _parameter(arguments[0], "Time")]
  assert times[-1] - times[0] == pytest.approx(RECONNECT + 11.5, abs=3)
  assert sum(value > started for value in times) >= 5, "nothing was logged after the PVs came back"


def test_vector_monitor_without_a_connection_ends_on_time(ioc, tmp_path):
  arguments = [*_vectors(ioc, tmp_path), "-time=6", "-enforceTimeLimit", "-interval=0.5"]
  try:
    with _running(ioc, tmp_path, "sddsvmonitor", *arguments) as (process, log):
      start = time.monotonic()
      _eventually(lambda: arguments[0].exists(), log)
      time.sleep(2)
      ioc.stop()
      assert process.wait(timeout=30) == 0, log.read_text()
      assert time.monotonic() - start == pytest.approx(6, abs=2.5)
  finally:
    ioc.ensure_running()
  assert len(_parameter(arguments[0], "Time")) >= 3


def _parameter(path, name):
  result = _invoke([str(_sdds_executable("sdds2stream")), str(path), f"-parameters={name}"], dict(os.environ))
  assert result.returncode == 0, result.stderr
  return result.stdout.split()


# --- sddsmonitor --------------------------------------------------------------------------------

@pytest.mark.parametrize("sign", [1, -1], ids=["positive", "negative"])
def test_glitch_fraction_uses_the_size_of_the_baseline(ioc, tmp_path, sign):
  """No glitch was found if the baseline was negative."""
  ioc.put("double", 10 * sign)
  arguments = [_controls(ioc, tmp_path / "controls.sdds", "double"), tmp_path / "output.sdds", "-interval=0.1", "-steps=50",
               "-precision=double", f'-glitch={ioc.pv("double")},fraction=0.5,before=3,after=3,baseline=5']
  with _running(ioc, tmp_path, "sddsmonitor", *arguments) as (process, log):
    time.sleep(2)
    ioc.put("double", 12 * sign) # a change by a fifth is none
    time.sleep(1)
    ioc.put("double", 30 * sign)
    assert process.wait(timeout=20) == 0, log.read_text()
  values = [row[0] for row in _table(arguments[1], "double")]
  assert 30 * sign in values and 12 * sign in values and 10 * sign not in values, values


# --- Sleep function for Windows -----------------------------------------------------------------

def test_there_is_one_sleep_function_for_windows():
  """Three of five copies took seconds for nanoseconds, so that the programs did not wait.

  The tests of sddspvalogger and sddspvaglitchlogger check the waiting times themselves.
  """
  sources = [path for path in REPOSITORY_ROOT.glob("*/*") if path.suffix in (".c", ".cc", ".h")]
  text = {path.name: path.read_text(encoding="utf-8", errors="replace") for path in sources}
  definitions = [name for name in text if re.search(r"^.*\bint\s+nanosleep\s*\([^;]*\{", text[name], re.MULTILINE)]
  assert definitions == ["pvaThreadSleep.h"]
  users = {name for name in text if "nanosleep(" in text[name] and name.endswith(".cc")}
  assert {"sddscainfo.cc", "sddspermissive.cc", "sddspvacontrollaw.cc", "sddspvaglitchlogger.cc", "sddspvalogger.cc"} <= users
  for name in users:
    assert '#include "pvaThreadSleep.h"' in text[name], name
