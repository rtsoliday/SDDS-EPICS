"""Loggers must keep every row: existing files, rows in memory, and data around midnight.

A process-local TZ offset puts midnight a few seconds ahead, as in test_glitchlogger_rollover.
"""

from __future__ import annotations

import os
from pathlib import Path
import signal
import time

import pytest

from conftest import _invoke, _sdds_executable
from test_fix_unsafe_values import _eventually, _sdds, posix_only
from test_glitchlogger_rollover import _midnight_timezone
from test_ioc_compatibility import ioc
from test_release_workflows import _running

needs_tz = pytest.mark.skipif(not hasattr(time, "tzset"), reason="POSIX TZ offsets are required")


@pytest.fixture(autouse=True)
def _values(ioc):
  ioc.ensure_running()
  ioc.env.update(LOG_HOST="127.0.0.1", LOG_PORT="59999")
  ioc.env.pop("TZ", None)
  ioc.put("double", 1)
  ioc.put("integer", 2)
  ioc.put("int64", 0)
  yield
  ioc.env.pop("TZ", None)


def _table(path, *columns):
  """Rows of all pages."""
  result = _invoke([str(_sdds_executable("sdds2stream")), str(path), f"-columns={','.join(columns)}"], dict(os.environ))
  assert result.returncode == 0, result.stderr
  return [tuple(map(float, line.split())) for line in result.stdout.splitlines() if line.strip()]


def _pages(path):
  result = _invoke([str(_sdds_executable("sdds2stream")), str(path), "-npages=bare"], dict(os.environ))
  return int(result.stdout)


def _sleep_until(moment):
  time.sleep(max(0, moment - time.time()))


# --- sddslogger ---------------------------------------------------------------------------------

def _monitors(ioc, path, **names):
  """names maps ReadbackName to the PV."""
  return _sdds(path, [("ControlName", "string"), ("ReadbackName", "string")],
               [((), [(ioc.pv(pv), name) for name, pv in names.items()])])


@pytest.mark.parametrize("order", [(0, 1, 2), (2, 1, 0), (1, 2, 0)])
@pytest.mark.parametrize("option,pages", [("-append", 2), ("-append=toPage", 1)])
def test_append_keeps_existing_files_if_another_is_missing(ioc, tmp_path, order, option, pages):
  source = _monitors(ioc, tmp_path / "source.sdds", a="double", b="integer")
  outputs = [tmp_path / f"output{i}.sdds" for i in range(3)]
  for path in outputs[:2]: # the third one does not exist yet
    ioc.run("sddslogger", source, path, "-steps=5", "-sampleInterval=0.02")
  ioc.put("double", 7)

  files = [file for i in order for file in (source, outputs[i])]
  ioc.run("sddslogger", *files, "-steps=2", "-sampleInterval=0.02", option)

  for path in outputs[:2]:
    assert _table(path, "a", "b") == [(1, 2)] * 5 + [(7, 2)] * 2
    assert _pages(path) == pages
  assert _table(outputs[2], "a", "b") == [(7, 2)] * 2


@posix_only
@pytest.mark.parametrize("count", [16, 17, 200])
def test_one_file_per_pv_with_many_pvs(ioc, tmp_path, monkeypatch, count):
  """With more than 16 PVs, the logger used memory that was never set: it crashed, or lost files."""
  # glibc fills new memory with this, so that the result does not depend on what was there.
  monkeypatch.setitem(ioc.env, "MALLOC_PERTURB_", "165")
  names = [f"R{i}" for i in range(count)]
  source = _monitors(ioc, tmp_path / "source.sdds", **dict.fromkeys(names, "double"))
  output = tmp_path / "output"
  output.mkdir()

  ioc.run("sddslogger", source, f"-onePvPerFile={output}", "-steps=3", "-sampleInterval=0.02", timeout=30)

  assert sorted(path.name for path in output.iterdir()) == sorted(names)
  for name in (names[0], names[-1]):
    assert _table(output / name / "log", name) == [(1,)] * 3


def test_append_to_many_files(ioc, tmp_path):
  """With more than 40 files the logger closes each one between writes."""
  source = _monitors(ioc, tmp_path / "source.sdds", a="double")
  outputs = [tmp_path / f"output{i}.sdds" for i in range(42)]
  files = [file for path in outputs for file in (source, path)]
  ioc.run("sddslogger", *files[:82], "-steps=3", "-sampleInterval=0.02", timeout=60)
  ioc.put("double", 7)
  for option in ("-append", "-append=toPage"):
    ioc.run("sddslogger", *files, "-steps=2", "-sampleInterval=0.02", option, timeout=60)
  assert {tuple(_table(path, "a")) for path in outputs[:41]} == {((1,),) * 3 + ((7,),) * 4}
  assert _table(outputs[41], "a") == [(7,)] * 4


def test_append_gives_each_file_its_own_time_of_day(ioc, tmp_path):
  """TimeOfDay counts from the start of the file, which differs between old and new files."""
  source = _monitors(ioc, tmp_path / "source.sdds", a="double")
  old, new = tmp_path / "old.sdds", tmp_path / "new.sdds"
  ioc.run("sddslogger", source, old, "-steps=1", "-sampleInterval=0.02")
  # Move the start of the old file back by 30 hours.
  shifted = tmp_path / "shifted.sdds"
  result = _invoke([str(_sdds_executable("sddsprocess")), str(old), str(shifted),
                    "-redefine=parameter,StartTime,StartTime 108000 -,type=double"], dict(os.environ))
  assert result.returncode == 0, result.stderr
  ioc.run("sddslogger", source, shifted, source, new, "-steps=2", "-sampleInterval=0.02", "-append")
  first = _table(new, "TimeOfDay", "DayOfMonth")[0]
  for row in _table(shifted, "TimeOfDay", "DayOfMonth")[1:]:
    assert row == (pytest.approx(first[0] + 30, abs=0.02), pytest.approx(first[1] + 1.25, abs=0.01))


def test_append_with_other_columns_leaves_the_file_unchanged(ioc, tmp_path):
  output = tmp_path / "output.sdds"
  ioc.run("sddslogger", _monitors(ioc, tmp_path / "first.sdds", a="double"), output, "-steps=2", "-sampleInterval=0.02")
  content = output.read_bytes()
  result = ioc.run("sddslogger", _monitors(ioc, tmp_path / "second.sdds", b="integer"), output,
                   "-steps=2", "-sampleInterval=0.02", "-append", check=False)
  assert result.returncode == 1 and "doesn't match" in result.stdout
  assert output.read_bytes() == content


@pytest.mark.parametrize("option", ["-append", "-append=toPage"])
def test_append_keeps_the_daily_file_at_a_time_limit(ioc, tmp_path, option):
  """The file name does not change within a day, so the logger returns to the same file."""
  source = _monitors(ioc, tmp_path / "source.sdds", a="double")
  ioc.run("sddslogger", source, tmp_path / "log", "-steps=16", "-sampleInterval=0.1", option, "-dailyFiles=timelimit=0.5")
  outputs = list(tmp_path.glob("log*"))
  assert len(outputs) == 1
  rows = _table(outputs[0], "a", "Time")
  assert len(rows) == 16
  assert [time for _, time in rows] == sorted(time for _, time in rows)


@needs_tz
def test_values_keep_their_names_after_midnight(ioc, tmp_path):
  """The file of the first day has its columns in the other order than a new file."""
  ioc.env["TZ"], boundary = _midnight_timezone(5)
  swapped = _monitors(ioc, tmp_path / "swapped.sdds", b="integer", a="double")
  source = _monitors(ioc, tmp_path / "source.sdds", a="double", b="integer")
  options = ("-sampleInterval=0.1", "-append", "-dailyFiles")
  ioc.run("sddslogger", swapped, tmp_path / "log", "-steps=3", *options)
  assert time.time() < boundary - 1, "Logger startup missed the test midnight"
  ioc.run("sddslogger", source, tmp_path / "log", "-time=7", *options, timeout=30)
  outputs = sorted(tmp_path.glob("log*"))
  assert len(outputs) == 2
  for path in outputs:
    rows = _table(path, "a", "b")
    assert len(rows) > 5 and set(rows) == {(1, 2)}, path


# --- sddspvalogger ------------------------------------------------------------------------------

def _pva_monitors(ioc, path, provider="ca"):
  columns = [("ControlName", "string"), ("ReadbackName", "string"), ("Provider", "string"),
             ("ExpectNumeric", "character"), ("ExpectFieldType", "string"), ("ExpectElements", "long")]
  path.write_text("SDDS1\n" + "".join(f"&column name={name}, type={kind} &end\n" for name, kind in columns)
                  + "&data mode=ascii, no_row_counts=1 &end\n"
                  + f"{ioc.pv('double')} V {provider} y scalar 1\n")
  return path


def _gate(ioc, path):
  """Log only while the PV "integer" is 2."""
  _sdds(path, [("ControlName", "string"), ("Provider", "string"), ("LowerLimit", "double"), ("UpperLimit", "double")],
        [((), [(ioc.pv("integer"), "ca", 1.5, 2.5)])])
  return f"-conditions={path},allMustPass"


def _trigger(ioc, path):
  _sdds(path, [("TriggerControlName", "string"), ("Provider", "string"), ("TransitionThreshold", "double"),
               ("TransitionDirection", "short")], [((), [(ioc.pv("int64"), "ca", 0.5, 1)])])
  return f"-triggerFile={path}"


@pytest.mark.parametrize("flush", [1, 7, 10, 1000])
@pytest.mark.parametrize("option", [[], ["-append"]], ids=["new", "append"])
def test_pvalogger_writes_all_rows_at_the_end(ioc, tmp_path, flush, option):
  source, output = _pva_monitors(ioc, tmp_path / "source.sdds"), tmp_path / "output.sdds"
  expected = 0
  for _ in range(2 if option else 1):
    ioc.run("sddspvalogger", source, output, "-steps=25", "-sampleInterval=0.02", f"-flushInterval={flush}", *option)
    expected += 25
  assert _table(output, "V") == [(1,)] * expected
  assert _pages(output) == 1


@posix_only
@pytest.mark.parametrize("number", [signal.SIGINT, signal.SIGTERM])
def test_pvalogger_writes_all_rows_after_a_signal(ioc, tmp_path, number):
  source, output = _pva_monitors(ioc, tmp_path / "source.sdds"), tmp_path / "output.sdds"
  with _running(ioc, tmp_path, "sddspvalogger", source, output, "-time=60", "-sampleInterval=0.1",
                "-flushInterval=1000", "-verbose") as (process, log):
    # stdout is not a terminal, so wait for the file and then for some samples
    _eventually(output.exists, log)
    time.sleep(1.5)
    process.send_signal(number)
    process.wait(timeout=10)
  assert len(_table(output, "V")) >= 10


@pytest.mark.parametrize("name", ["log", "log" + 120 * "x"], ids=["short", "long"])
@pytest.mark.parametrize("options", [["-generations=rowlimit=10"], ["-dailyFiles=rowlimit=10"], ["-monthlyFiles=rowlimit=10"]],
                         ids=["generations", "daily", "monthly"])
def test_pvalogger_writes_all_rows_when_it_changes_files(ioc, tmp_path, options, name):
  source = _pva_monitors(ioc, tmp_path / "source.sdds")
  ioc.run("sddspvalogger", source, tmp_path / name, "-steps=25", "-sampleInterval=0.02", "-flushInterval=7", *options)
  assert [len(_table(path, "V")) for path in sorted(tmp_path.glob("log*"))] == [10, 10, 5]


@needs_tz
@pytest.mark.parametrize("option", [[], ["-append"]], ids=["new", "append"])
def test_pvalogger_continues_if_the_day_starts_with_a_skipped_step(ioc, tmp_path, option):
  ioc.env["TZ"], boundary = _midnight_timezone(5)
  source, gate = _pva_monitors(ioc, tmp_path / "source.sdds"), _gate(ioc, tmp_path / "gate.sdds")
  with _running(ioc, tmp_path, "sddspvalogger", source, tmp_path / "log", gate, "-dailyFiles", "-time=9",
                "-sampleInterval=0.1", "-flushInterval=1000", *option) as (process, log):
    _sleep_until(boundary - 1)
    ioc.put("integer", 0)
    _sleep_until(boundary + 1)
    ioc.put("integer", 2)
    assert process.wait(timeout=20) == 0, log.read_text()
  before, after = (_table(path, "Time") for path in sorted(tmp_path.glob("log*")))
  assert len(before) > 10 and max(before)[0] < boundary
  assert len(after) > 10 and min(after)[0] > boundary + 0.8


@needs_tz
@pytest.mark.parametrize("before_samples", [5, 30])
def test_pvalogger_keeps_a_capture_that_spans_midnight(ioc, tmp_path, before_samples):
  """Triggers 1 s before and 3 s after midnight; the first capture ends after midnight."""
  ioc.env["TZ"], boundary = _midnight_timezone(6)
  source, trigger = _pva_monitors(ioc, tmp_path / "source.sdds"), _trigger(ioc, tmp_path / "trigger.sdds")
  with _running(ioc, tmp_path, "sddspvalogger", source, tmp_path / "log", trigger, "-dailyFiles", "-time=13",
                f"-circularBuffer=before={before_samples},after=20", "-sampleInterval=0.1") as (process, log):
    for moment, name, value in [(-1, "double", 7), (-1, "int64", 1), (2, "int64", 0), (2.2, "double", 9), (3, "int64", 1)]:
      _sleep_until(boundary + moment)
      ioc.put(name, value)
    assert process.wait(timeout=25) == 0, log.read_text()
  outputs = sorted(tmp_path.glob("log*"))
  assert len(outputs) == 2
  rows = _table(outputs[0], "Time") + _table(outputs[1], "Step", "Time", "V")
  length = before_samples + 21
  assert len(rows) == 2 * length, "Expected both captures in the file of the new day"
  for rows, start, value in ((rows[:length], -1, 7), (rows[length:], 3, 9)):
    assert [row[0] for row in rows] == list(range(-before_samples, 21))
    trigger_time = rows[before_samples][1] - boundary
    assert start - 0.2 < trigger_time < start + 0.6
    assert all(row[2] == value for row in rows[before_samples:])


def test_pvalogger_capture_ignores_skipped_steps(ioc, tmp_path):
  """The step at which the capture would be complete is skipped."""
  source, trigger = _pva_monitors(ioc, tmp_path / "source.sdds"), _trigger(ioc, tmp_path / "trigger.sdds")
  with _running(ioc, tmp_path, "sddspvalogger", source, tmp_path / "log", trigger, _gate(ioc, tmp_path / "gate.sdds"),
                "-time=6", "-circularBuffer=before=3,after=10", "-sampleInterval=0.1") as (process, log):
    time.sleep(1.5)
    ioc.put("int64", 1)
    time.sleep(0.5)
    ioc.put("integer", 0)
    time.sleep(1.5)
    ioc.put("integer", 2)
    assert process.wait(timeout=15) == 0, log.read_text()
  assert [row[0] for row in _table(tmp_path / "log", "Step")] == list(range(-3, 11))


def test_pvalogger_writes_a_started_capture_at_the_end(ioc, tmp_path):
  source, trigger = _pva_monitors(ioc, tmp_path / "source.sdds"), _trigger(ioc, tmp_path / "trigger.sdds")
  with _running(ioc, tmp_path, "sddspvalogger", source, tmp_path / "log", trigger, "-time=4",
                "-circularBuffer=before=3,after=1000", "-sampleInterval=0.1") as (process, log):
    time.sleep(1.5)
    ioc.put("int64", 1)
    assert process.wait(timeout=15) == 0, log.read_text()
  steps = [row[0] for row in _table(tmp_path / "log", "Step")]
  assert len(steps) > 10 and steps == list(range(-3, len(steps) - 3))
