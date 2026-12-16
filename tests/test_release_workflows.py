"""Regression tests for experiments and data collection on a local EPICS IOC."""

from contextlib import contextmanager
import os
import signal
import subprocess
import time

import pytest

from conftest import _executable, _sdds_executable
from test_ioc_compatibility import ioc


@contextmanager
def _running(ioc, tmp_path, program, *args):
  """Keep output available for synchronization and clean up on assertion failures."""
  log = tmp_path / "client.log"
  with log.open("w") as stream:
    process = subprocess.Popen(
      [str(_executable(program)), *map(str, args)], env=ioc.env,
      stdout=stream, stderr=subprocess.STDOUT,
    )
    try:
      yield process, log
    finally:
      if process.poll() is None:
        process.kill()
        process.wait(timeout=5)


def _wait_for(process, log, condition):
  deadline = time.monotonic() + 8
  while time.monotonic() < deadline and process.poll() is None:
    if condition():
      return
    time.sleep(0.025)
  pytest.fail(f"client did not reach the expected state: {log.read_text()}")


def _experiment(ioc, tmp_path, variable, *, execute="", commands=""):
  source = tmp_path / "run.exp"
  source.write_text(
    f'&measurement control_name="{ioc.pv("double")}", column_name="observed", number_to_average=1 &end\n'
    f'&variable {variable}, index_number=0, index_limit=2, initial_value=1, final_value=4, reset_to_original=1 &end\n'
    f'{commands}&execute ramp_steps=2, ramp_pause=0.02, post_reading_pause=0.01{execute} &end\n'
  )
  return source, tmp_path / "run.sdds", "-verbose", "-pendIOTime=2"


@pytest.mark.skipif(os.name == "nt", reason="POSIX signal delivery")
@pytest.mark.parametrize("stop", [signal.SIGINT, signal.SIGTERM])
@pytest.mark.parametrize("dry_run", [True, False], ids=["dry", "restore"])
def test_experiment_interrupt(ioc, tmp_path, dry_run, stop):
  ioc.put("double", 5)
  args = _experiment(ioc, tmp_path, f'control_name="{ioc.pv("double")}", column_name="setting"',
                     execute=", post_change_pause=6")
  with _running(ioc, tmp_path, "sddsexperiment", *args, *(["-dryrun"] if dry_run else [])) as (p, log):
    _wait_for(p, log, lambda: "seconds after changing values" in log.read_text())
    assert float(ioc.get("double")) == (5 if dry_run else 1)
    ioc.put("double", 8)
    p.send_signal(stop)
    assert p.wait(timeout=10) == 1, log.read_text()
  assert float(ioc.get("double")) == (8 if dry_run else 5)


@pytest.mark.parametrize("dry_run", [True, False])
def test_scalar_experiment_commands(ioc, tmp_path, dry_run):
  ioc.put("double", 5)
  args = _experiment(
    ioc, tmp_path, f'control_name="{ioc.pv("double")}", column_name="setting"',
    commands=('&exec_command command="echo IMMEDIATE" &end\n'
              '&system_call command="echo MEASURING", index_limit=2, call_between_measuring=1 &end\n'),
    execute=', pre_experiment="echo BEFORE", post_experiment="echo AFTER"',
  )
  result = ioc.run("sddsexperiment", *args, *(["-dryrun"] if dry_run else []))
  markers = {"IMMEDIATE", "BEFORE", "MEASURING", "AFTER"}
  seen = markers.intersection(line.strip() for line in result.stdout.splitlines())
  assert seen == (set() if dry_run else markers), result.stdout


@pytest.mark.parametrize("column", ["knob", "setting"])
def test_knob_column_and_limits(ioc, tmp_path, column):
  ioc.put("double", 5)
  knob = tmp_path / "knob.sdds"
  knob.write_text(
    'SDDS1\n&parameter name=ControlName,type=string,fixed_value="knob" &end\n'
    '&column name=ControlName,type=string &end\n&column name=Weight,type=double &end\n'
    '&column name=ReadbackName,type=string &end\n&column name=LowerLimit,type=double &end\n'
    '&column name=UpperLimit,type=double &end\n&data mode=ascii &end\n1\n'
    f'{ioc.pv("double")} 2 {ioc.pv("double")} 2 10\n'
  )
  args = _experiment(ioc, tmp_path, f'control_name="knob", column_name="{column}", is_knob=1, '
                     f'knob_file_name="{knob.as_posix()}", readback_tolerance=0.0001')
  ioc.run("sddsexperiment", *args)
  result = ioc.run(_sdds_executable("sdds2stream"), args[1], f"-columns={column},observed")
  assert list(map(float, result.stdout.split())) == [1, 7, 4, 10]
  assert float(ioc.get("double")) == 5


@pytest.mark.parametrize("stop", ["inhibit", "interrupt"])
@pytest.mark.parametrize("after_flush", [False, True], ids=["initial", "after-flush"])
def test_logonchange_finishes_collected_rows(ioc, tmp_path, stop, after_flush):
  if os.name == "nt" and stop == "interrupt":
    pytest.skip("POSIX signal delivery")
  source, output = tmp_path / "controls.sdds", tmp_path / "events.sdds"
  source.write_text('SDDS1\n&column name=ControlName,type=string &end\n'
                    '&data mode=ascii &end\n1\n' + ioc.pv("double") + '\n')
  ioc.put("double", 10)
  ioc.put("integer", 0)
  args = [source, output, "-logInitialValues", "-connectTimeout=2", "-pendEventTime=1",
          f'-inhibitPV=name={ioc.pv("integer")},pendIOTime=1,waitTime=1']
  with _running(ioc, tmp_path, "sddslogonchange", *args) as (p, log):
    _wait_for(p, log, output.exists)
    time.sleep(0.25)
    ioc.put("double", 11)
    expected = [10, 11]
    if after_flush:
      def written():
        result = ioc.run(_sdds_executable("sdds2stream"), output, "-columns=Value", check=False)
        return result.returncode == 0 and list(map(float, result.stdout.split())) == expected
      _wait_for(p, log, written)
      ioc.put("double", 12)
      expected.append(12)
    time.sleep(0.15)
    if stop == "inhibit":
      ioc.put("integer", 1)
    else:
      p.send_signal(signal.SIGINT)
    assert p.wait(timeout=5) == (0 if stop == "inhibit" else 1), log.read_text()
  result = ioc.run(_sdds_executable("sdds2stream"), output, "-columns=Value")
  assert list(map(float, result.stdout.split())) == expected


@pytest.mark.skipif(os.name == "nt", reason="POSIX signal delivery")
@pytest.mark.parametrize("stale", ["frozen", "invalid", "infinite"])
def test_lifetime_waits_for_fresh_data_and_recovers(ioc, tmp_path, stale):
  """A periodic check must not present a repeated fit as a new measurement."""
  source, output, diag = (tmp_path / name for name in ("input.sdds", "out.sdds", "diag.sdds"))
  source.write_text('SDDS1\n&column name=ControlName,type=string &end\n'
                    '&data mode=ascii &end\n1\n' + ioc.pv("double") + '\n')
  ioc.put("integer", 0)
  ioc.put("preset", 30)
  ioc.put("guarded", 0)
  ioc.put("double.HHSV", "MAJOR" if stale == "infinite" else "INVALID")
  ioc.put("double", 80)
  args = [source, output, "-sumSuffix=double", "-minimumBPMs=1", "-minimumSamples=4",
          f'-triggerPV={ioc.pv("integer")}', f'-periodPV={ioc.pv("preset")}',
          f'-lifetimePV={ioc.pv("guarded")}', f"-diagnosticFile={diag}", "-sampleInterval=0.02",
          "-stepThreshold=0", "-units=s", "-lateFraction=0", "-verbose"]
  with _running(ioc, tmp_path, "sumSignalLifetime", *args) as (p, log):
    _wait_for(p, log, output.exists)
    for value in range(79, 70, -1):
      if stale == "infinite" and value == 78:
        ioc.put("double", "inf")
        time.sleep(0.08)
      ioc.put("double", value)
      time.sleep(0.06)
    ioc.put("preset", 1)
    _wait_for(p, log, lambda: float(ioc.get("guarded")) > 0)
    if stale == "invalid":
      ioc.put("double", 99)
    if stale == "infinite":
      ioc.put("double", "inf")
    ioc.put("guarded", -42)
    _wait_for(p, log, lambda: log.read_text().count("Periodic update:") >= 2)
    assert float(ioc.get("guarded")) == -42
    assert "insufficient fresh data" in log.read_text()
    ioc.put("double", 69)
    _wait_for(p, log, lambda: float(ioc.get("guarded")) > 0)
    p.send_signal(signal.SIGINT)
    assert p.wait(timeout=5) == 0, log.read_text()
  counts = ioc.run(_sdds_executable("sdds2stream"), output, "-columns=SamplesPerBPM")
  assert list(map(int, counts.stdout.split())) == [9, 10]
  times = ioc.run(_sdds_executable("sdds2stream"), diag, "-parameters=FitEndTime")
  first, second = map(float, times.stdout.split())
  assert second > first
