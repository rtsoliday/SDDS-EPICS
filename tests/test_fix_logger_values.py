"""Loggers must keep every value that they read, and must not log values that they did not read.

No row or image is lost when a file is closed or changed, a quiet output file does not stop
the others, and a PV that is lost leaves a gap instead of a copy of its last value.
"""

from __future__ import annotations

import ctypes
import os
from pathlib import Path
import time

import pytest

from conftest import _invoke, _sdds_executable
from test_fix_unsafe_values import _eventually, _sdds, _table, _waveform
from test_glitchlogger_rollover import _midnight_timezone
from test_ioc_compatibility import IOC, ROOT, epics_bin
from test_release_workflows import _running

# fresh, freshText and freshWave have no value until a test writes one.  counter rises by 1 every 0.1 s.
# cam is an area detector with images of ROWS by COLUMNS.
RECORDS = '''
record(ao,"$(P)fresh") { field(PREC,"6") }
record(stringout,"$(P)freshText") {}
record(calc,"$(P)counter") { field(SCAN,".1 second") field(INPA,"$(P)counter") field(CALC,"A+1") }
record(ao,"$(P)quiet") { field(VAL,"3") field(PINI,"YES") }
record(waveform,"$(P)cam:ArrayData") { field(FTVL,"DOUBLE") field(NELM,"12") }
record(longout,"$(P)cam:ArraySize0_RBV") { field(VAL,"4") field(PINI,"YES") }
record(longout,"$(P)cam:ArraySize1_RBV") { field(VAL,"3") field(PINI,"YES") }
record(longout,"$(P)cam:UniqueId_RBV") { field(VAL,"0") field(PINI,"YES") }
record(ao,"$(P)cam:TimeStamp_RBV") { field(VAL,"0") field(PINI,"YES") }
'''
ROWS, COLUMNS = 4, 3
# A client needs up to this time to find a restarted IOC again, as in test_logger_missing_samples.
RECONNECT = 12


class LoggerIOC(IOC):

  def __init__(self, bin_dir, directory):
    super().__init__(bin_dir, directory)
    self.env.update(LOG_HOST="127.0.0.1", LOG_PORT="59999")
    with self.db.open("a") as stream:
      stream.write(RECORDS)


@pytest.fixture(scope="module")
def server(tmp_path_factory):
  bin_dir = epics_bin(Path(os.environ.get("EPICS_BASE", ROOT.parent / "epics-base")).resolve())
  if bin_dir is None:
    pytest.skip("these tests require a built softIocPVA; set EPICS_BASE (and EPICS_HOST_ARCH)")
  instance = LoggerIOC(bin_dir, tmp_path_factory.mktemp("logger_ioc"))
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
  server.env.pop("TZ", None)
  yield server
  server.env.pop("TZ", None)


def _texts(path, column):
  """Read a column of strings."""
  result = _invoke([str(_sdds_executable("sdds2stream")), str(path), f"-columns={column}"], dict(os.environ))
  assert result.returncode == 0, result.stderr
  return [line.strip().strip('"') for line in result.stdout.splitlines() if line.strip()]


def _parameters(path, *names):
  """Read parameters as one row of numbers for each page."""
  result = _invoke([str(_sdds_executable("sdds2stream")), str(path), f"-parameters={','.join(names)}"], dict(os.environ))
  assert result.returncode == 0, result.stderr
  values = [float(value) for value in result.stdout.split()]
  return [tuple(values[i:i + len(names)]) for i in range(0, len(values), len(names))]


def _logs(tmp_path):
  return sorted(tmp_path.glob("log*"))


def _sleep_until(moment):
  time.sleep(max(0, moment - time.time()))


# --- sddslogonchange ----------------------------------------------------------------------------

def _changes(ioc, path, **elements):
  """Input for sddslogonchange. elements maps each PV to its length, or to None for a scalar."""
  return _sdds(path, [("ControlName", "string"), ("ReadbackName", "string"), ("ExpectFieldType", "string"), ("ExpectElements", "long")],
               [((), [(ioc.pv(name), name, "scalarArray" if length else "scalar", length or 1) for name, length in elements.items()])])


def _change_logger(ioc, tmp_path, source, output, *options):
  return _running(ioc, tmp_path, "sddslogonchange", source.as_posix(), output.as_posix(), "-pendEventTime=0.1",
                  "-connectTimeout=2", *options)


def test_change_logger_keeps_the_value_of_an_unchanged_pv(ioc, tmp_path):
  ioc.put("double", 5)
  ioc.put("text", "held")
  ioc.put("integer", 1)
  source, output = _changes(ioc, tmp_path / "in.sdds", double=None, text=None, integer=None), tmp_path / "out.sdds"
  with _change_logger(ioc, tmp_path, source, output, "-sddslogger", "-timeDuration=4") as (process, log):
    _eventually(output.exists, log)
    time.sleep(1)
    for value in (2, 3, 4):
      ioc.put("integer", value)
    assert process.wait(timeout=20) == 0, log.read_text()
  assert _table(output, "double,integer") == [(5, 2), (5, 3), (5, 4)]
  assert _texts(output, "text") == ["held"] * 3


def test_change_logger_starts_with_complete_rows(ioc, tmp_path):
  """The first events come one after the other, and each one writes a row with all PVs."""
  ioc.put("double", 5)
  ioc.put("text", "held")
  ioc.put("integer", 1)
  source, output = _changes(ioc, tmp_path / "in.sdds", double=None, text=None, integer=None), tmp_path / "out.sdds"
  with _change_logger(ioc, tmp_path, source, output, "-sddslogger", "-logInitialValues", "-timeDuration=3") as (process, log):
    assert process.wait(timeout=20) == 0, log.read_text()
  assert set(_table(output, "double,integer")) == {(5, 1)}
  assert set(_texts(output, "text")) == {"held"}


def test_change_logger_knows_changes_that_it_does_not_log(ioc, tmp_path):
  """integer changes without an alarm, and is not logged.  Then double goes into an alarm, which is."""
  ioc.put("double", 5)
  ioc.put("integer", 1)
  source, output = _changes(ioc, tmp_path / "in.sdds", double=None, integer=None), tmp_path / "out.sdds"
  with _change_logger(ioc, tmp_path, source, output, "-sddslogger", "-requireChange=severity", "-timeDuration=4") as (process, log):
    _eventually(output.exists, log)
    time.sleep(1)
    ioc.put("integer", 2)
    ioc.put("integer", 3)
    ioc.put("double", 95)
    assert process.wait(timeout=20) == 0, log.read_text()
  assert _table(output, "double,integer") == [(95, 3)]


def test_change_logger_still_compares_with_the_last_logged_value(ioc, tmp_path):
  """An alarm without a new value is logged if the value had changed since the last row of the PV."""
  ioc.put("double", 5)
  source, output = _changes(ioc, tmp_path / "in.sdds", double=None), tmp_path / "out.sdds"
  try:
    with _change_logger(ioc, tmp_path, source, output, "-explicit", "-logInitialValues", "-requireChange=severity",
                        "-timeDuration=4") as (process, log):
      _eventually(output.exists, log)
      time.sleep(1)
      ioc.put("double", 6)
      ioc.put("double.HIHI", 5.5)
      ioc.put("double.PROC", 1)
      assert process.wait(timeout=20) == 0, log.read_text()
  finally:
    ioc.put("double.HIHI", 90)
    ioc.put("double.PROC", 1)
  assert _table(output, "Value") == [(5,), (6,)]


def test_change_logger_keeps_the_first_value_of_a_new_record(ioc, tmp_path):
  """The change from "no value yet" to the first value is not logged, but later rows need that value."""
  ioc.stop()
  ioc.ensure_running()
  ioc.put("integer", 1)
  source, output = _changes(ioc, tmp_path / "in.sdds", fresh=None, freshText=None, integer=None), tmp_path / "out.sdds"
  with _change_logger(ioc, tmp_path, source, output, "-sddslogger", "-timeDuration=4") as (process, log):
    _eventually(output.exists, log)
    time.sleep(1)
    ioc.put("fresh", 7)
    ioc.put("freshText", "seven")
    time.sleep(0.3)
    ioc.put("integer", 2)
    assert process.wait(timeout=20) == 0, log.read_text()
  assert _table(output, "fresh,integer") == [(7, 2)]
  assert _texts(output, "freshText") == ["seven"]


def test_change_logger_starts_the_day_with_the_present_values(ioc, tmp_path):
  ioc.put("double", 5)
  ioc.put("text", "held")
  ioc.run("sddswput", _waveform(tmp_path / "wave.sdds", ioc.pv("waveDOUBLE"), "double", [11.0, 12.0, 13.0]))
  source = _changes(ioc, tmp_path / "in.sdds", double=None, text=None, waveDOUBLE=3)
  ioc.env["TZ"], boundary = _midnight_timezone(4)
  with _change_logger(ioc, tmp_path, source, tmp_path / "log", "-dailyFiles", "-explicit", "-timeDuration=6") as (process, log):
    assert process.wait(timeout=20) == 0, log.read_text()
  assert time.time() > boundary
  before, after = _logs(tmp_path)
  assert _texts(before, "ControlName") == []
  names = [ioc.pv(name) for name in ("double", "text", "waveDOUBLE", "waveDOUBLE", "waveDOUBLE")]
  assert _texts(after, "ControlName") == names
  assert _texts(after, "StringValue") == ["", "held", "", "", ""]
  values = _table(after, "Value,WaveformIndex,WaveformLength")
  assert values[0] == (5, -1, 0)
  assert values[2:] == [(11, 0, 3), (12, 1, 3), (13, 2, 3)]


# --- sddslogger ---------------------------------------------------------------------------------

def _inputs(ioc, tmp_path, band=0.5, **files):
  """Input and output names for sddslogger. files maps the name of each output to its PV."""
  names = []
  for name, pv in files.items():
    source = _sdds(tmp_path / f"in_{name}.sdds", [("ControlName", "string"), ("ReadbackName", "string"), ("DeadBand", "double")],
                   [((), [(ioc.pv(pv), "V", band)])])
    names += [source, tmp_path / name]
  return names


# SDDS does not write binary long double columns where they have no more digits than double, as on Apple silicon.
needs_long_double = pytest.mark.skipif(ctypes.sizeof(ctypes.c_longdouble) == ctypes.sizeof(ctypes.c_double),
                                       reason="-highTimePrecision needs a long double that is larger than double")


@pytest.mark.parametrize("precision", [pytest.param((), id="double"),
                                       pytest.param(("-highTimePrecision",), id="long-double", marks=needs_long_double)])
def test_logger_averages_distinct_strobes(ioc, tmp_path, precision):
  """One strobe supplies just one sample, even before a row is ready."""
  ioc.put("integer", 100)
  ioc.put("double", 4)
  with _running(ioc, tmp_path, "sddslogger", *_inputs(ioc, tmp_path, output="double"),
                f"-dataStrobePV={ioc.pv('integer')}", "-steps=2", "-logInterval=2",
                "-verbose", *precision) as (process, log):
    _eventually(lambda: "setup trigger" in log.read_text(), log)
    ioc.wait_for_ca_monitor(process)
    ioc.put("integer", 101)
    _eventually(lambda: "Step 0. Reading" in log.read_text(), log)
    ioc.put("double", 10)
    assert "Step 1. Reading" not in log.read_text(), log.read_text()
    ioc.put("integer", 102)
    assert process.wait(timeout=10) == 0, log.read_text()
  assert _table(tmp_path / "output", "Step,Time,V,MissedStrobes") == [(1, 102, 7, 0)]


def test_rejected_sample_consumes_one_strobe(ioc, tmp_path):
  """Retaking a step after a failed condition must use the next strobe."""
  conditions = _sdds(tmp_path / "conditions.sdds",
                     [("ControlName", "string"), ("LowerLimit", "double"), ("UpperLimit", "double")],
                     [((), [(ioc.pv("double"), 1, 3)])])
  ioc.put("integer", 100)
  ioc.put("double", 0)
  with _running(ioc, tmp_path, "sddslogger", *_inputs(ioc, tmp_path, output="double"),
                f"-dataStrobePV={ioc.pv('integer')}", "-steps=1", "-verbose",
                f"-conditions={conditions},allMustPass,retakeStep") as (process, log):
    _eventually(lambda: "setup trigger" in log.read_text(), log)
    ioc.wait_for_ca_monitor(process)
    ioc.put("integer", 101)
    _eventually(lambda: "failed condition test" in log.read_text(), log)
    ioc.put("double", 2)
    ioc.put("integer", 102)
    assert process.wait(timeout=10) == 0, log.read_text()
    assert log.read_text().count("failed condition test") == 1
  assert _table(tmp_path / "output", "Step,Time,V") == [(0, 102, 2)]


def test_quiet_file_does_not_stop_the_others(ioc, tmp_path):
  """counter changes between all samples, quiet never does."""
  ioc.run("sddslogger", *_inputs(ioc, tmp_path, first="quiet", second="counter", third="quiet"), "-steps=20", "-sampleInterval=0.25",
          timeout=30)
  values = [value for value, in _table(tmp_path / "second", "V")]
  assert len(values) == 20 and all(later > earlier for earlier, later in zip(values, values[1:]))
  for name in ("first", "third"):
    assert _table(tmp_path / name, "V") == [(3,)]


def test_dead_band_holds_for_each_file(ioc, tmp_path):
  """Each file is compared with its own last row: small changes of one add up, whatever the others do."""
  ioc.put("double", 0)
  ioc.put("integer", 0)
  with _running(ioc, tmp_path, "sddslogger", *(path.as_posix() for path in _inputs(ioc, tmp_path, band=1.5, a="double", b="integer")),
                "-time=8", "-sampleInterval=0.1", "-enforceTimeLimit") as (process, log):
    _eventually((tmp_path / "b").exists, log)
    time.sleep(0.5)
    for name, value in [("double", 1), ("integer", 2), ("double", 2), ("integer", 3), ("integer", 4)]:
      ioc.put(name, value)
      time.sleep(0.4)
    assert process.wait(timeout=20) == 0, log.read_text()
  assert _table(tmp_path / "a", "V") == [(0,), (2,)]
  assert _table(tmp_path / "b", "V") == [(0,), (2,), (4,)]


def test_quiet_file_does_not_stop_averages(ioc, tmp_path):
  """Each row of the changing file is the average of 3 samples."""
  ioc.run("sddslogger", *_inputs(ioc, tmp_path, first="quiet", second="counter"), "-steps=15", "-sampleInterval=0.25",
          "-logInterval=3", timeout=30)
  steps = [step for step, in _table(tmp_path / "second", "Step")]
  assert steps == [2, 5, 8, 11, 14]
  assert _table(tmp_path / "first", "Step,V") == [(2, 3)]


@pytest.mark.parametrize("flush", [1, 4])
def test_quiet_files_among_many(ioc, tmp_path, flush):
  """With more than 40 files the logger closes each one between writes."""
  files = {f"quiet{i}": "quiet" for i in range(40)}
  ioc.run("sddslogger", *_inputs(ioc, tmp_path, changing="counter", **files), "-steps=10", "-sampleInterval=0.25",
          f"-flushInterval={flush}", timeout=60)
  assert len(_table(tmp_path / "changing", "V")) == 10
  assert {tuple(_table(tmp_path / name, "V")) for name in files} == {((3,),)}


def test_row_limit_counts_the_rows_of_the_fullest_file(ioc, tmp_path):
  ioc.run("sddslogger", *_inputs(ioc, tmp_path, log_a="counter", quiet="quiet"), "-steps=12", "-sampleInterval=0.25",
          "-generations=rowlimit=5", timeout=30)
  assert [len(_table(path, "V")) for path in sorted(tmp_path.glob("log_a-*"))] == [5, 5, 2]
  assert [len(_table(path, "V")) for path in sorted(tmp_path.glob("quiet-*"))] == [1, 0, 0]


@pytest.mark.parametrize("kind", ["dailyFiles", "monthlyFiles"])
@pytest.mark.parametrize("limit", ["rowlimit=5", "timelimit=1"])
def test_erase_keeps_the_files_of_the_same_run(ioc, tmp_path, kind, limit):
  source, _ = _inputs(ioc, tmp_path, log="counter")
  arguments = [source, tmp_path / "log", "-sampleInterval=0.25", f"-{kind}={limit}", "-erase"]
  ioc.run("sddslogger", *arguments, "-steps=2")
  first, = _logs(tmp_path)
  ioc.run("sddslogger", *arguments, "-steps=12", timeout=30)
  files = _logs(tmp_path)
  assert len(files) >= 3 and files[0] == first
  assert [path.name for path in files[1:]] == [f"{first.name}.{i:04}" for i in range(1, len(files))]
  steps = [int(step) for path in files for step, in _table(path, "Step")]
  assert steps == list(range(12)), "rows were lost, or the file of the earlier run was not erased"


def test_erase_does_not_number_the_file_of_a_new_day(ioc, tmp_path):
  source, _ = _inputs(ioc, tmp_path, log="counter")
  ioc.env["TZ"], boundary = _midnight_timezone(3)
  ioc.run("sddslogger", source, tmp_path / "log", "-steps=24", "-sampleInterval=0.25", "-dailyFiles", "-erase", timeout=30)
  files = _logs(tmp_path)
  assert len(files) == 2 and all("." not in path.name for path in files)
  times = [[moment for moment, in _table(path, "Time")] for path in files]
  assert sum(map(len, times)) == 24
  assert max(times[0]) < boundary <= min(times[1]) + 0.01


# --- sddsmonitor --------------------------------------------------------------------------------

def _monitors(ioc, path, *names):
  return _sdds(path, [("ControlName", "string"), ("ReadbackName", "string")], [((), [(ioc.pv(name), name) for name in names])])


@pytest.mark.parametrize("interval", [1, 1000])
def test_monitor_writes_its_rows_at_midnight(ioc, tmp_path, interval):
  ioc.env["TZ"], boundary = _midnight_timezone(4)
  ioc.run("sddsmonitor", _monitors(ioc, tmp_path / "in.sdds", "counter"), tmp_path / "log", "-interval=0.2", "-steps=40",
          "-dailyFiles", f"-updateInterval={interval}", timeout=30)
  before, after = (_table(path, "Step,Time") for path in _logs(tmp_path))
  assert [step for step, _ in before + after] == list(range(40))
  assert before[-1][1] < boundary <= after[0][1] + 0.01


def test_monitor_writes_rows_after_a_trigger_at_midnight(ioc, tmp_path):
  """The trigger comes 2 s before midnight, and 20 rows are wanted after it, which takes 4 s."""
  ioc.put("double", 0)
  ioc.env["TZ"], boundary = _midnight_timezone(5)
  with _running(ioc, tmp_path, "sddsmonitor", _monitors(ioc, tmp_path / "in.sdds", "counter").as_posix(), (tmp_path / "log").as_posix(),
                "-interval=0.2", "-time=10", "-enforceTimeLimit", "-dailyFiles",
                f"-trigger={ioc.pv('double')},level=0.5,slope=+,before=3,after=20") as (process, log):
    _sleep_until(boundary - 2)
    ioc.put("double", 1)
    assert process.wait(timeout=30) == 0, log.read_text()
  rows = [_table(path, "Step,PostTrigger") for path in _logs(tmp_path)]
  assert len(rows) == 2 and all(rows), rows
  steps = [step for step, _ in rows[0] + rows[1]]
  assert steps == [steps[0] + i for i in range(24)]


# --- names of the output files ------------------------------------------------------------------

@pytest.mark.parametrize("program,option", [
  ("sddsmonitor", "-dailyFiles"), ("sddsmonitor", "-generations"),
  ("sddslogger", "-dailyFiles"), ("sddslogger", "-dailyFiles=timetag"), ("sddslogger", "-monthlyFiles"), ("sddslogger", "-generations"),
  ("sddslogonchange", "-dailyFiles"),
])
def test_long_output_names(ioc, tmp_path, program, option):
  """Daily and monthly files crashed the loggers if the output name had 72 or more characters."""
  output = tmp_path / ("log_100%d_" + 120 * "x")
  if program == "sddslogonchange":
    source, options = _changes(ioc, tmp_path / "in.sdds", counter=None), ["-timeDuration=2", "-pendEventTime=0.1", "-sddslogger"]
  else:
    source = _monitors(ioc, tmp_path / "in.sdds", "counter")
    options = ["-steps=3", "-interval=0.2" if program == "sddsmonitor" else "-sampleInterval=0.2"]
  ioc.run(program, source, output, option, *options)
  path, = _logs(tmp_path)
  assert path.name.startswith(output.name + "-")
  assert len(_table(path, "counter")) >= 3


# --- sddsimagemonitor ---------------------------------------------------------------------------

def _image(number):
  """One column after the other. The first 4 values are metadata."""
  return [float(100 * number + i) for i in range(ROWS * COLUMNS)]


def _show(ioc, tmp_path, number):
  """The time and the number go last, because they tell the monitor that there is a new image."""
  ioc.run("sddswput", _waveform(tmp_path / "image.sdds", ioc.pv("cam:ArrayData"), "double", _image(number)))
  ioc.put("cam:TimeStamp_RBV", 1000 + number)
  ioc.put("cam:UniqueId_RBV", number)


@pytest.mark.parametrize("layout", [[], ["-singleColumn"]], ids=["columns", "single column"])
@pytest.mark.parametrize("flush", [1, 2, 3, 5])
def test_image_monitor_keeps_every_image(ioc, tmp_path, flush, layout):
  """5 images. With 2 and 3 the last write has fewer images than the others."""
  output = tmp_path / "out.sdds"
  _show(ioc, tmp_path, 1)
  with _running(ioc, tmp_path, "sddsimagemonitor", output.as_posix(), f"-PVnames={ioc.pv('cam')}", "-steps=5", "-interval=0.1",
                "-retakeStep", "-verbose", "-dataType=double", f"-flushSteps={flush}", *layout) as (process, log):
    for number in range(1, 6):
      if number > 1:
        _show(ioc, tmp_path, number)
      _eventually(lambda: log.read_text().count("reading image waveform done") >= number, log)
    assert process.wait(timeout=20) == 0, log.read_text()

  assert _parameters(output, "ImageUniqueID", "ImageTime") == [(number, 1000 + number) for number in range(1, 6)]
  if layout:
    # They were taken from another place in memory.
    assert _parameters(output, "IndexDimension", "IndexMinimum", "IndexMaximum") == [(ROWS, 0, ROWS - 1)] * 5
  for number in range(1, 6):
    values = [64.0] * 4 + _image(number)[4:]
    if layout:
      expected = [(value,) for value in values]
    else:
      expected = [(row, *values[row::ROWS]) for row in range(ROWS)]
    result = _invoke([str(_sdds_executable("sdds2stream")), str(output), f"-page={number}",
                      "-columns=" + ("Waveform" if layout else "Index,HLine0,HLine1,HLine2")], dict(os.environ))
    assert result.returncode == 0, result.stderr
    assert [tuple(map(float, line.split())) for line in result.stdout.splitlines() if line.strip()] == expected, f"image {number}"


@pytest.mark.parametrize("layout", [[], ["-singleColumn"]], ids=["columns", "single column"])
def test_image_monitor_axis_parameters(ioc, tmp_path, layout):
  """Each option describes its own axis."""
  def monitor(name, *options):
    ioc.run("sddsimagemonitor", tmp_path / name, f"-PVnames={ioc.pv('cam')}", "-steps=1", *layout, *options)
    return [_parameters(tmp_path / name, *(f"{axis}{field}" for field in ("Dimension", "Interval", "Minimum", "Maximum")))
            for axis in ("X", "Y")]

  x = f"-xParameter=dimension={COLUMNS},name=X,interval=0.5,minimum=1,maximum=2"
  y = f"-yParameter=dimension={ROWS},name=Y,interval=0.25,minimum=3,maximum=3.75"
  expected = [[(COLUMNS, 0.5, 1, 2)], [(ROWS, 0.25, 3, 3.75)]]
  assert monitor("xy.sdds", x, y) == expected
  assert monitor("yx.sdds", y, x) == expected
  result = ioc.run("sddsimagemonitor", tmp_path / "none.sdds", f"-PVnames={ioc.pv('cam')}", "-steps=1", "-xParameter=name=X", check=False)
  assert result.returncode and "invalid -xParameter syntax/values" in result.stderr


# --- BPS16monitor -------------------------------------------------------------------------------

def test_waveform_monitor_leaves_a_gap_for_a_lost_pv(ioc, tmp_path):
  """The IOC stops and starts again with another waveform."""
  def put(first):
    ioc.run("sddswput", _waveform(tmp_path / "wave.sdds", ioc.pv("waveSHORT"), "short", [first + i for i in range(16)]))

  put(1)
  source, output = _monitors(ioc, tmp_path / "in.sdds", "waveSHORT"), tmp_path / "out.sdds"
  steps = 2 * (4 + RECONNECT + 4)
  try:
    with _running(ioc, tmp_path, "BPS16monitor", output.as_posix(), f"-assignments={source.as_posix()}", f"-steps={steps}", "-interval=0.5",
                  "-waveformLength=16", "-logWaveforms", "-pendIOtime=1", "-verbose") as (process, log):
      _eventually(lambda: log.read_text().count("Reading waveforms...done") >= 3, log)
      ioc.stop()
      stopped = time.time()
      time.sleep(4)
      assert process.poll() is None, "the steps were used up while the IOC was away"
      restarted = time.time()
      ioc.start()
      put(101)
      replaced = time.time()
      assert process.wait(timeout=steps) == 0, log.read_text()
  finally:
    ioc.ensure_running()

  first = [row[0] for row in _table(output, "waveSHORT")[::16]]
  pages = [(moment, gap, value) for (moment, gap), value in zip(_parameters(output, "Time", "GapInData"), first)]
  during = [page for page in pages if stopped + 0.5 < page[0] < restarted]
  assert not during, "a lost PV was logged with its last waveform"
  before = [page for page in pages if page[0] < stopped + 0.5]
  after = [page for page in pages if page[0] >= restarted]
  assert before and {value for _, _, value in before} == {1}
  assert after and after[0][1] == 1 and {gap for _, gap, _ in after[1:]} <= {0}
  assert {value for moment, _, value in after if moment > replaced + 0.5} == {101}
