"""Exercise daily rotation in the real logger against an isolated local IOC.

A process-local POSIX TZ offset puts midnight a few seconds ahead. Neither the
system clock nor library functions are replaced, and CA uses only the existing
loopback SoftIOC fixture.
"""

from __future__ import annotations

import math
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from conftest import SoftIOC, _command_arguments, _executable


pytestmark = pytest.mark.skipif(not hasattr(time, "tzset"), reason="POSIX TZ offsets are required")


def _offset(seconds: int) -> str:
  sign = "-" if seconds < 0 else ""
  hours, remainder = divmod(abs(seconds), 3600)
  minutes, seconds = divmod(remainder, 60)
  return f"{sign}{hours:02}:{minutes:02}:{seconds:02}"


def _midnight_timezone(delay: int = 4) -> tuple[str, float]:
  boundary = math.ceil(time.time()) + delay
  # POSIX offsets are subtracted from UTC to obtain local time.
  offset = int(boundary) % 86400
  if offset > 43200:
    offset -= 86400
  return f"TST{_offset(offset)}", boundary


def _wait_until(predicate, process: subprocess.Popen, stderr: Path, timeout: float = 8) -> None:
  deadline = time.monotonic() + timeout
  while not predicate():
    assert process.poll() is None, stderr.read_text()
    assert time.monotonic() < deadline, stderr.read_text()
    time.sleep(0.02)


def _stop(process: subprocess.Popen) -> None:
  if process.poll() is None:
    process.terminate()
    try:
      process.wait(timeout=5)
    except subprocess.TimeoutExpired:
      process.kill()
      process.wait(timeout=5)


@pytest.mark.parametrize("output_count,trigger_before_midnight,trigger_kind", [
  (1, False, "glitch"), (1, True, "glitch"), (1365, True, "glitch"),
  (1, True, "alarm"), (1365, True, "alarm"),
  (1, "straddling", "glitch"), (1, "straddling", "alarm"),
])
def test_glitchlogger_continues_across_midnight(
  soft_ioc: SoftIOC, tmp_path: Path, output_count: int, trigger_before_midnight: bool | str, trigger_kind: str,
) -> None:
  source = tmp_path / "glitches.sdds"
  pv = soft_ioc.pv("double")
  trigger_pv = soft_ioc.pv("enum") if trigger_kind == "alarm" else pv
  trigger_parameters = ('&parameter name=MajorAlarm, type=short, fixed_value=1 &end\n'
                        '&parameter name=MinorAlarm, type=short, fixed_value=1 &end\n'
                        '&parameter name=NoAlarm, type=short, fixed_value=0 &end\n'
                        if trigger_kind == "alarm" else
                        '&parameter name=GlitchThreshold, type=double, fixed_value=0.5 &end\n')
  source.write_text(
    'SDDS1\n'
    '&parameter name=OutputRootname, type=string &end\n'
    f'&parameter name=TriggerControlName, type=string, fixed_value="{trigger_pv}" &end\n'
    + trigger_parameters +
    '&column name=ControlName, type=string &end\n'
    '&column name=ReadbackName, type=string &end\n'
    '&column name=ReadbackUnits, type=string &end\n'
    '&data mode=ascii &end\n'
    + ''.join(f'glitch{i:04}\n1\n"{pv}" signal V\n' for i in range(output_count)), encoding="ascii",
  )
  soft_ioc.put("double", "0")
  if trigger_kind == "alarm":
    soft_ioc.put("enum", "0")
    soft_ioc.put("enum.ONSV", "MAJOR")
  environment = dict(soft_ioc.environment)
  # Give large NFS-backed cases enough time to create their initial layouts.
  delay = 20 if output_count > 1 else 4
  environment["TZ"], boundary = _midnight_timezone(delay)
  straddling = trigger_before_midnight == "straddling"
  after = 20 if straddling else 2
  duration = delay + 9 if output_count > 1 else 9
  command = [str(_executable("sddsglitchlogger")), str(source), ".", f"-time={duration}",
             "-sampleInterval=0.05", f"-circularBuffer=before=2,after={after}", "-pendIOtime=2", "-watchInput"]
  stderr = tmp_path / "logger.stderr"
  with (tmp_path / "logger.stdout").open("w") as output, stderr.open("w") as errors:
    process = subprocess.Popen(_command_arguments(command), env=environment, cwd=tmp_path,
                               stdout=output, stderr=errors, text=True)
    try:
      _wait_until(lambda: len(list(tmp_path.glob("glitch*-*"))) == output_count, process, stderr, timeout=delay - 1)
      assert time.time() < boundary - 1, "Logger startup missed the test midnight"
      if trigger_before_midnight:
        if straddling:
          _wait_until(lambda: time.time() >= boundary - 0.3, process, stderr)
        else:
          time.sleep(0.2)
        soft_ioc.put("double", "1")
        if trigger_kind == "alarm":
          soft_ioc.put("enum", "1")
        if not straddling:
          time.sleep(0.3)
      _wait_until(lambda: len(list(tmp_path.glob("glitch*-*"))) == 2 * output_count,
                  process, stderr, timeout=delay + 30)
      soft_ioc.put("double", "2")
      if trigger_kind == "alarm" and not straddling:
        soft_ioc.put("enum", "0")
        time.sleep(0.1)
        soft_ioc.put("enum", "1")
      time.sleep(0.3)
      # The same process must still be running after the first post-rotation event.
      assert process.poll() is None, stderr.read_text()
      if straddling:
        time.sleep(1.5)
        soft_ioc.put("double", "3")
        if trigger_kind == "alarm":
          soft_ioc.put("enum", "0")
          time.sleep(0.1)
          soft_ioc.put("enum", "1")
      assert process.wait(timeout=duration + 30) == 0, stderr.read_text()
    finally:
      _stop(process)
      if trigger_kind == "alarm":
        soft_ioc.put("enum", "0")
        soft_ioc.put("enum.ONSV", "NO_ALARM")

  files = sorted(tmp_path.glob("glitch*-*"))
  assert len(files) == 2 * output_count
  assert all(path.name.endswith(".0001") for path in files)
  assert files[0].read_bytes().split(b"&data", 1)[0] == files[1].read_bytes().split(b"&data", 1)[0]
  # Epoch timestamps remain real even though local daily filenames use test TZ.
  values = soft_ioc.run_sdds("sdds2stream", str(files[1]), "-columns=signal,Time").stdout
  rows = [tuple(map(float, line.split())) for line in values.splitlines() if line.strip()]
  assert rows
  assert any(value == 2 for value, _ in rows)
  if straddling:
    assert any(value == 3 for value, _ in rows), "The trigger was not rearmed after the midnight capture"
    times = soft_ioc.run_sdds("sdds2stream", str(files[1]), "-parameters=TriggerTime").stdout.split()
    assert float(times[0]) < boundary, "The capture triggered before midnight was lost"
  assert all(timestamp >= boundary - 1 for _, timestamp in rows)
  for path in files[:2]:
    names = soft_ioc.run_sdds("sddsquery", str(path), "-columnList").stdout.split()
    assert names == ["Step", "CAerrors", "Time", "TimeOfDay", "DayOfMonth", "signal", "PostTrigger"]


def test_glitchlogger_does_not_rotate_on_daylight_saving_fallback(soft_ioc: SoftIOC, tmp_path: Path) -> None:
  source = tmp_path / "glitches.sdds"
  pv = soft_ioc.pv("double")
  source.write_text(
    'SDDS1\n'
    '&parameter name=OutputRootname, type=string, fixed_value=glitch &end\n'
    f'&parameter name=TriggerControlName, type=string, fixed_value="{pv}" &end\n'
    '&parameter name=GlitchThreshold, type=double, fixed_value=0.5 &end\n'
    '&column name=ControlName, type=string &end\n'
    '&data mode=ascii &end\n'
    f'1\n"{pv}"\n', encoding="ascii",
  )
  soft_ioc.put("double", "0")
  boundary = math.ceil(time.time()) + 4
  # End test DST at local 03:00, returning to 02:00 on the same date.
  dst_offset = (int(boundary) % 86400) - 3 * 3600
  if dst_offset > 43200:
    dst_offset -= 86400
  local_date = datetime.fromtimestamp(boundary - dst_offset, timezone.utc)
  julian_day = local_date.timetuple().tm_yday
  environment = dict(soft_ioc.environment)
  environment["TZ"] = f"TST{_offset(dst_offset + 3600)}TDT{_offset(dst_offset)},0/0,{julian_day - 1}/3"
  command = [str(_executable("sddsglitchlogger")), str(source), ".", "-time=9",
             "-sampleInterval=0.05", "-circularBuffer=before=2,after=2", "-pendIOtime=2"]
  stderr = tmp_path / "logger.stderr"
  with (tmp_path / "logger.stdout").open("w") as output, stderr.open("w") as errors:
    process = subprocess.Popen(_command_arguments(command), env=environment, cwd=tmp_path,
                               stdout=output, stderr=errors, text=True)
    try:
      _wait_until(lambda: len(list(tmp_path.glob("glitch-*"))) == 1, process, stderr)
      _wait_until(lambda: time.time() >= boundary + 0.2, process, stderr)
      soft_ioc.put("double", "1")
      assert process.wait(timeout=8) == 0, stderr.read_text()
    finally:
      _stop(process)
  assert len(list(tmp_path.glob("glitch-*"))) == 1, "A backward hour change is not a new logging day"
