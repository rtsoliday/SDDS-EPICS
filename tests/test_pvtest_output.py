"""The output PV of sddspvtest must not keep a pass when the test can no longer be done."""

from __future__ import annotations

import os
from pathlib import Path
import signal
import time

import pytest

from conftest import SoftIOC
from test_fix_unsafe_values import _eventually, _hung, _sdds, both, posix_only
from test_ioc_compatibility import ioc
from test_release_workflows import _running

PROGRAM = "sddspvtest"


def _limits(path, *pvs):
  return _sdds(path, [("ControlName", "string"), ("MinimumValue", "double"), ("MaximumValue", "double")],
               [((), [(pv, 0.0, 10.0) for pv in pvs])])


def _output(soft_ioc):
  return float(soft_ioc.run("cavget", f"-list={soft_ioc.pv('double')}", "-pendIoTime=3").stdout)


# Options, pass value and fail value.  Without values the fail value is the number of failed tests.
VALUES = pytest.mark.parametrize("values,passed,failed", [("", 0, 1), (",passValue=3,failValue=7", 3, 7)],
                                 ids=["default", "values"])


@posix_only
@VALUES
@pytest.mark.parametrize("monitor", [[], ["-monitor"]], ids=["poll", "monitor"])
def test_output_fails_if_a_tested_pv_disappears(soft_ioc: SoftIOC, ioc, both, tmp_path, values, passed, failed, monitor):
  """The output PV and the tested PV are in different IOCs."""
  ioc.put("double", 5)
  soft_ioc.put("double", "-1")
  source = _limits(tmp_path / "limits.sdds", ioc.pv("double"))
  with _running(both, tmp_path, PROGRAM, source, f"-pvOutput={soft_ioc.pv('double')}{values}", "-time=60,seconds",
                "-interval=0.3,seconds", "-pendIOtime=2", *monitor) as (process, log):
    _eventually(lambda: _output(soft_ioc) == passed, log)
    ioc.stop()
    assert process.wait(timeout=20) == 1, log.read_text()
  assert _output(soft_ioc) == failed, log.read_text()


@posix_only
def test_output_fails_if_a_tested_pv_does_not_reply(soft_ioc: SoftIOC, ioc, both, tmp_path):
  ioc.put("double", 5)
  soft_ioc.put("double", "-1")
  source = _limits(tmp_path / "limits.sdds", ioc.pv("double"))
  with _running(both, tmp_path, PROGRAM, source, f"-pvOutput={soft_ioc.pv('double')}", "-time=60,seconds",
                "-interval=0.3,seconds", "-pendIOtime=1") as (process, log):
    _eventually(lambda: _output(soft_ioc) == 0, log)
    with _hung(ioc):
      _eventually(lambda: _output(soft_ioc) == 1, log, timeout=10)
    assert process.wait(timeout=60) == 1, log.read_text()


@VALUES
def test_output_fails_if_a_tested_pv_is_missing_at_the_start(soft_ioc: SoftIOC, tmp_path, values, passed, failed):
  """An earlier run may have left a pass."""
  soft_ioc.put("double", str(passed))
  source = _limits(tmp_path / "limits.sdds", "no:such:pv")
  result = soft_ioc.invoke(PROGRAM, str(source), f"-pvOutput={soft_ioc.pv('double')}{values}", "-time=5,seconds",
                           "-pendIOtime=1")
  assert result.returncode == 1 and "fail value" in result.stderr, result.stderr
  assert _output(soft_ioc) == failed


@VALUES
@pytest.mark.parametrize("seconds", [0, 5])
def test_refused_write_of_the_result_is_reported(ioc, tmp_path, seconds, values, passed, failed):
  ioc.ensure_running()
  ioc.put("double", 50)
  ioc.put("integer", passed)
  ioc.put("integer.DISP", 1)
  source = _limits(tmp_path / "limits.sdds", ioc.pv("double"))
  try:
    result = ioc.run(PROGRAM, source, f"-pvOutput={ioc.pv('integer')}{values}", f"-time={seconds},seconds",
                     "-interval=0.2,seconds", "-pendIOtime=1", check=False)
  finally:
    ioc.put("integer.DISP", 0)
  assert result.returncode == 1 and "unable to set" in result.stderr, result.stderr
  assert int(ioc.get("integer")) == passed


def test_clipped_result_is_reported(ioc, tmp_path):
  ioc.ensure_running()
  ioc.put("double", 50)
  source = _limits(tmp_path / "limits.sdds", ioc.pv("double"))
  ioc.put("guarded.DRVH", 5)
  try:
    result = ioc.run(PROGRAM, source, f"-pvOutput={ioc.pv('guarded')},passValue=3,failValue=7",
                     "-time=0,seconds", "-pendIOtime=1", check=False)
    assert result.returncode == 1 and "unable to set" in result.stderr
    assert float(ioc.get("guarded")) == 5
  finally:
    ioc.put("guarded.DRVH", 0)


@VALUES
def test_output_follows_the_test(ioc, tmp_path, values, passed, failed):
  ioc.ensure_running()
  source = _limits(tmp_path / "limits.sdds", ioc.pv("double"))
  for value, expected in ((5, passed), (50, failed), (0, passed), ("nan", failed), (10, passed), ("inf", failed)):
    ioc.put("double", value)
    result = ioc.run(PROGRAM, source, f"-pvOutput={ioc.pv('integer')}{values}", "-time=0,seconds", "-pendIOtime=2")
    assert result.stderr == ""
    assert float(ioc.get("integer")) == expected
