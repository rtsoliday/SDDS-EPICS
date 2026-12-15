"""Loggers must not record missing samples as data, and must not miss triggers.

Outages are real: the IOC of the logged PVs is stopped and started again, or it
hangs, while a second local server keeps running.
"""

from __future__ import annotations

from contextlib import contextmanager
import math
import os
import time

import pytest

from conftest import _invoke, _sdds_executable
from test_fix_unsafe_values import _eventually, _hung, _sdds, _waveform, both, posix_only
from test_ioc_compatibility import ioc
from test_logger_files import _pages, _table
from test_release_workflows import _running

glitch_loggers = pytest.mark.parametrize("program", ["sddsglitchlogger", "sddspvaglitchlogger"])
# The IOC sets the PV "preset" to this value at every start.
PRESET = 123
# Channel Access may take 10 s to look for a lost IOC again.
RECONNECT = 12


@pytest.fixture(autouse=True)
def _values(ioc):
  ioc.ensure_running()
  ioc.env.update(LOG_HOST="127.0.0.1", LOG_PORT="59999")
  ioc.put("preset", PRESET)
  ioc.put("double", 1)
  ioc.put("integer", 0)


@contextmanager
def _stopped(ioc):
  ioc.stop()
  try:
    yield
  finally:
    ioc.start()


def _outage(kind, ioc):
  if kind == "hung" and os.name == "nt":
    pytest.skip("POSIX signal delivery")
  return {"hung": _hung, "stopped": _stopped}[kind](ioc)


def _monitors(path, columns=(), **names):
  """names maps ReadbackName to the PV, or to a tuple of the PV and the values for columns."""
  rows = [(value[0], name, *value[1:]) if isinstance(value, tuple) else (value, name) for name, value in names.items()]
  return _sdds(path, [("ControlName", "string"), ("ReadbackName", "string"), *columns], [((), rows)])


# --- Averages -----------------------------------------------------------------------------------

@pytest.mark.parametrize("kind", ["hung", "stopped"])
def test_logger_averages_only_samples_that_were_read(soft_ioc, ioc, both, tmp_path, kind):
  soft_ioc.put("double", "7")
  source = _monitors(tmp_path / "source.sdds", lost=ioc.pv("preset"), kept=soft_ioc.pv("double"))
  output = tmp_path / "log.sdds"
  samples = 10
  duration = 7 + (RECONNECT if kind == "stopped" else 0)
  with _running(both, tmp_path, "sddslogger", source, output, f"-time={duration}", "-sampleInterval=0.1",
                f"-logInterval={samples}", "-pendIOtime=0.2", "-precision=double") as (process, log):
    _eventually(output.exists, log)
    time.sleep(1.55)
    with _outage(kind, ioc):
      time.sleep(2.5)
    assert process.wait(timeout=30) == 0, log.read_text()

  rows = _table(output, "lost", "kept", "CAerrors")
  for lost, kept, errors in rows:
    assert kept == pytest.approx(7), rows
    assert lost == (pytest.approx(PRESET) if errors < samples else 0), rows
  assert any(0 < errors < samples for _, _, errors in rows), rows
  assert rows[0][2] == rows[-1][2] == 0


def test_logger_averages_selected_variables(soft_ioc, tmp_path):
  """Variables with 0 in the Average column keep the latest sample."""
  pv = soft_ioc.pv("double")
  source = _monitors(tmp_path / "source.sdds", [("ScaleFactor", "double"), ("Average", "long")],
                     mean=(pv, 2.0, 1), last=(pv, 2.0, 0))
  output = tmp_path / "log.sdds"
  soft_ioc.put("double", "1")
  with _running(type("Client", (), {"env": soft_ioc.environment}), tmp_path, "sddslogger", source, output, "-time=4",
                "-sampleInterval=0.05", "-logInterval=20", "-precision=double") as (process, log):
    _eventually(output.exists, log)
    time.sleep(1.45)
    soft_ioc.put("double", "2")
    assert process.wait(timeout=30) == 0, log.read_text()

  rows = _table(output, "mean", "last")
  assert rows[0] == pytest.approx((2, 2)) and rows[-1] == pytest.approx((4, 4)), rows
  assert [last for mean, last in rows if 2.01 < mean < 3.99] == [4], rows


def _pva_monitors(path, names, provider, average):
  columns = [("ControlName", "string"), ("ReadbackName", "string"), ("Provider", "string"),
             ("ExpectNumeric", "character"), ("ExpectFieldType", "string"), ("ExpectElements", "long"),
             ("Average", "character"), ("ScaleFactor", "double")]
  path.write_text("SDDS1\n" + "".join(f"&column name={name}, type={kind} &end\n" for name, kind in columns)
                  + "&data mode=ascii, no_row_counts=1 &end\n"
                  + "".join(f"{pv} {name} {provider} y scalar 1 {average} 2\n" for name, pv in names.items()))
  return path


@pytest.mark.parametrize("provider,option,mode", [
  ("ca", "usezero", []), ("pva", "usezero", ["-monitor"]), ("ca", "skip", ["-monitor"]), ("pva", "skip", []),
])
def test_pvalogger_averages_only_samples_that_were_read(ioc, tmp_path, provider, option, mode):
  source = _pva_monitors(tmp_path / "source.sdds", {"lost": ioc.pv("preset")}, provider, "y")
  output = tmp_path / "log.sdds"
  samples = 10
  with _running(ioc, tmp_path, "sddspvalogger", source, output, f"-time={5 + RECONNECT}", "-sampleInterval=0.1",
                f"-logInterval={samples}", "-flushInterval=1", "-pendIOtime=0.5", f"-onerror={option}",
                *mode) as (process, log):
    _eventually(output.exists, log)
    time.sleep(1.55)
    with _stopped(ioc):
      time.sleep(2.5)
    assert process.wait(timeout=30) == 0, log.read_text()

  rows = _table(output, "lost", "CAerrors")
  for lost, errors in rows:
    assert lost == (pytest.approx(2 * PRESET) if errors < samples or option == "skip" else 0), rows
  assert any(errors for _, errors in rows), rows
  assert rows[-1][1] == 0
  if option == "usezero":
    assert any(0 < errors < samples for _, errors in rows), rows


def test_pvalogger_without_averages_logs_the_latest_sample(ioc, tmp_path):
  source = _pva_monitors(tmp_path / "source.sdds", {"V": ioc.pv("preset")}, "ca", "n")
  output = tmp_path / "log.sdds"
  ioc.run("sddspvalogger", source, output, "-steps=9", "-sampleInterval=0.05", "-logInterval=3")
  assert _table(output, "V", "CAerrors") == [(2 * PRESET, 0)] * 3


# --- Statistics ---------------------------------------------------------------------------------

def test_statistics_start_again_after_skipped_samples(ioc, tmp_path):
  ioc.put("preset", 23) # it will be 123 after the outage
  source, output = _monitors(tmp_path / "source.sdds", v=ioc.pv("preset")), tmp_path / "log.sdds"
  samples = 10
  with _running(ioc, tmp_path, "sddsstatmon", source, output, f"-time={5 + RECONNECT}", "-interval=0.1", "-enforceTimeLimit",
                f"-samplesPerStatistic={samples}", "-oncaerror=skip", "-includeStatistics=all", "-precision=double",
                "-pendIOtime=0.2") as (process, log):
    _eventually(output.exists, log)
    time.sleep(1.55)
    with _stopped(ioc):
      time.sleep(2.5) # longer than a row, so no row has samples from both sides
    assert process.wait(timeout=30) == 0, log.read_text()

  rows = _table(output, "Time", "vMean", "vMin", "vMax", "vFirst", "vStDev", "vSum", "CAerrors")
  for moment, mean, *others, deviation, total, errors in rows:
    assert moment > 0 and mean in (23, PRESET), rows
    assert others == [mean] * 3 and deviation == pytest.approx(0, abs=1e-5), rows
    assert total == pytest.approx(mean * (samples - errors)) and samples - errors >= 2, rows
  assert {row[1] for row in rows} == {23, PRESET}
  assert any(row[-1] for row in rows), rows


def test_statistics_row_is_dropped_if_nothing_was_read(soft_ioc, tmp_path):
  source, output = _monitors(tmp_path / "source.sdds", v=soft_ioc.pv("absent")), tmp_path / "log.sdds"
  soft_ioc.run("sddsstatmon", str(source), str(output), "-steps=3", "-interval=0.05", "-samplesPerStatistic=3",
               "-oncaerror=skip", "-pendIOtime=0.2", timeout=30)
  assert _table(output, "vMean") == []


# --- Skipped rows -------------------------------------------------------------------------------

@pytest.mark.parametrize("kind,update,option", [
  ("hung", 1, []), ("hung", 7, []), ("hung", 1000, []), ("hung", 1, ["-append=toPage"]), ("hung", 1000, ["-append=toPage"]),
  ("stopped", 7, []),
])
def test_monitor_leaves_no_gap_for_skipped_rows(ioc, tmp_path, kind, update, option):
  source, output = _monitors(tmp_path / "source.sdds", v=ioc.pv("preset")), tmp_path / "log.sdds"
  if option:
    ioc.run("sddsmonitor", source, output, "-steps=3", "-interval=0.05")
  steps = 30 if kind == "hung" else (4 + RECONNECT) * 5
  with _running(ioc, tmp_path, "sddsmonitor", source, output, f"-steps={steps}", "-interval=0.2",
                f"-updateInterval={update}", "-oncaerror=skiprow", "-pendIOtime=0.2", *option) as (process, log):
    _eventually(output.exists, log)
    time.sleep(1.5)
    with _outage(kind, ioc):
      time.sleep(1.5)
      before = len(_table(output, "v"))
    assert process.wait(timeout=30) == 0, log.read_text()

  rows = _table(output, "Step", "v", "CAerrors", "Time")
  if option:
    assert [row[0] for row in rows[:3]] == [0, 1, 2]
    rows, before = rows[3:], before - 3
  assert all(row[1:3] == (PRESET, 0) and row[3] > 1e9 for row in rows), rows
  numbers = [row[0] for row in rows]
  assert numbers == sorted(set(numbers)) and numbers[-1] == steps - 1
  assert 0 < before < len(rows) < steps # the rows before the outage were written at its start


# --- Waveforms ----------------------------------------------------------------------------------

@pytest.mark.parametrize("kind,values", [("short", [3, -4, 5]), ("long", [3, -4, 5]), ("long", [100000, -2000000000]),
                                         ("float", [3.5, -4, 5]), ("double", [3.5, -4, 5])])
@pytest.mark.parametrize("option", [[], ["-accumulate=average,number=2,noquery"]], ids=["single", "average"])
def test_waveform_rms_matches_the_data(ioc, tmp_path, kind, values, option):
  if option and max(map(abs, values)) > 1e9:
    pytest.skip("sums of waveforms are kept in the type of the data")
  pv = ioc.pv("waveDOUBLE")
  ioc.run("sddswput", _waveform(tmp_path / "wave.sdds", pv, "double", [*map(float, values)] + [0.0] * (16 - len(values))))
  source = _sdds(tmp_path / "source.sdds", [("WaveformPV", "string"), ("WaveformName", "string")],
                 [((16,), [(pv, "W")])], [("WaveformLength", "long")])
  outputs = {}
  for name, data_type in (("output", kind), ("reference", "double")):
    outputs[name] = tmp_path / f"{name}.sdds"
    ioc.run("sddswmonitor", source, outputs[name], f"-dataType={data_type}", "-steps=2", "-interval=0.1", "-rms",
            "-bandwidthLimitedRMS=1,1000", *option)

  def parameters(path):
    query = _invoke([str(_sdds_executable("sddsquery")), str(path), "-parameterlist"], dict(os.environ))
    names = [name for name in query.stdout.split() if "RMS" in name]
    assert len(names) == 2, query.stdout
    return [[float(value) for value in ioc.run(_sdds_executable("sdds2stream"), path, f"-parameters={name}").stdout.split()]
            for name in names]

  expected = math.sqrt(sum(value**2 for value in values) / 16)
  found, reference = parameters(outputs["output"]), parameters(outputs["reference"])
  assert any(group[0] == pytest.approx(expected, rel=1e-6) for group in found), found
  for group, values_as_double in zip(found, reference):
    assert group == pytest.approx(values_as_double, rel=1e-5)


# --- Triggers -----------------------------------------------------------------------------------

def _glitch_source(path, triggers, names):
  """One output file. triggers holds (PV, parameter values) pairs, names maps ReadbackName to the PV."""
  parameters = {"OutputRootname": "string", "TriggerControlName": "string", "TransitionThreshold": "double",
                "TransitionDirection": "short", "GlitchThreshold": "double", "GlitchBaselineAutoReset": "short"}
  used = ["OutputRootname", "TriggerControlName", *triggers[0][1]]
  rows = [(pv, name) for name, pv in names.items()]
  return _sdds(path, [("ControlName", "string"), ("ReadbackName", "string")],
               [(("g", pv, *values.values()), rows) for pv, values in triggers],
               [(name, parameters[name]) for name in used])


def _captures(directory):
  files = list(directory.glob("g[-_.]*")) + list(directory.glob("g"))
  return files[0] if files else None


@glitch_loggers
@pytest.mark.parametrize("values,states,expected", [
  ({"TransitionThreshold": 0.5, "TransitionDirection": 1}, [(1, 1), (0, 0), (1, 0), (0, 0), (0, 1), (0, 0), (1, 0)], 4),
  ({"GlitchThreshold": 0.5, "GlitchBaselineAutoReset": 1}, [(1, 1), (0, 1), (0, 0), (1, 0)], 4),
], ids=["transition", "glitch"])
def test_every_trigger_is_armed_again(soft_ioc, tmp_path, program, values, states, expected):
  """Both triggers of the file fire in the same sample first, then one at a time."""
  triggers = [soft_ioc.pv("range1"), soft_ioc.pv("range2")]

  def put(state):
    text = ",".join(f"{pv}={value}" for pv, value in zip(triggers, state))
    result = soft_ioc.invoke("cavput", f"-list={text}", "-pendIoTime=2")
    assert result.returncode == 0, result.stderr

  put((0, 0))
  source = _glitch_source(tmp_path / "source.sdds", [(pv, values) for pv in triggers], {"v": soft_ioc.pv("double")})
  interval = 0.1
  client = type("Client", (), {"env": soft_ioc.environment})
  with _running(client, tmp_path, program, source, tmp_path, f"-time={3 + len(states)}", f"-sampleInterval={interval}",
                "-circularBuffer=before=2,after=3", "-pendIOtime=1") as (process, log):
    _eventually(lambda: _captures(tmp_path), log)
    time.sleep(1)
    for state in states:
      put(state)
      time.sleep(0.9)
    assert process.wait(timeout=30) == 0, log.read_text()

  assert _pages(_captures(tmp_path)) == expected


def _waits_for_reply(program, kind):
  """pvaClient waits longer for a reply than these outages last, so it skips steps instead of values."""
  return program == "sddspvaglitchlogger" and kind == "hung"


@glitch_loggers
@pytest.mark.parametrize("kind", ["hung", "stopped"])
def test_glitch_logger_marks_missing_values(soft_ioc, ioc, both, tmp_path, program, kind):
  trigger = soft_ioc.pv("range1")
  soft_ioc.put("range1", "0")
  soft_ioc.put("double", "7")
  source = _glitch_source(tmp_path / "source.sdds", [(trigger, {"TransitionThreshold": 0.5, "TransitionDirection": 1})],
                          {"lost": ioc.pv("preset"), "kept": soft_ioc.pv("double")})
  with _running(both, tmp_path, program, source, tmp_path, "-time=6", "-sampleInterval=0.2",
                "-circularBuffer=before=12,after=2", "-pendIOtime=0.3") as (process, log):
    _eventually(lambda: _captures(tmp_path), log)
    time.sleep(1.5)
    with _outage(kind, ioc):
      time.sleep(1.5)
      soft_ioc.put("range1", "1")
      time.sleep(1.5)
    assert process.wait(timeout=30) == 0, log.read_text()

  rows = _table(_captures(tmp_path), "lost", "kept", "CAerrors")
  assert set(rows) <= {(PRESET, 7, 0), (0, 7, 1)}, rows
  if not _waits_for_reply(program, kind):
    assert len(set(rows)) == 2, rows


@pytest.mark.parametrize("kind", ["hung", "stopped"])
def test_monitor_marks_missing_values_in_triggered_data(soft_ioc, ioc, both, tmp_path, kind):
  soft_ioc.put("range1", "0")
  soft_ioc.put("double", "7")
  source = _monitors(tmp_path / "source.sdds", lost=ioc.pv("preset"), kept=soft_ioc.pv("double"))
  output = tmp_path / "log.sdds"
  with _running(both, tmp_path, "sddsmonitor", source, output, "-time=7", "-interval=0.2", "-pendIOtime=0.3",
                f"-trigger={soft_ioc.pv('range1')},level=0.5,slope=+,before=12,after=3") as (process, log):
    _eventually(output.exists, log)
    time.sleep(1.5)
    with _outage(kind, ioc):
      time.sleep(1.5)
      soft_ioc.put("range1", "1")
      time.sleep(2)
    assert process.wait(timeout=30) == 0, log.read_text()

  rows = _table(output, "lost", "kept", "CAerrors", "PostTrigger")
  assert {row[:3] for row in rows} == {(PRESET, 7, 0), (0, 7, 1)}, rows
  assert {row[:3] for row in rows if row[3]} == {(0, 7, 1)}, rows


@glitch_loggers
@pytest.mark.parametrize("kind", ["hung", "stopped"])
def test_glitch_logger_marks_missing_waveforms(soft_ioc, ioc, both, tmp_path, program, kind):
  """No element may keep the value of an earlier sample."""
  pv = ioc.pv("waveDOUBLE")
  values = [float(i + 1) for i in range(16)]
  ioc.run("sddswput", _waveform(tmp_path / "wave.sdds", pv, "double", values))
  soft_ioc.put("range1", "0")
  source = _glitch_source(tmp_path / "source.sdds",
                          [(soft_ioc.pv("range1"), {"TransitionThreshold": 0.5, "TransitionDirection": 1})], {"W": pv})
  if program == "sddspvaglitchlogger":
    parameters = [("OutputRootname", "string"), ("TriggerControlName", "string"), ("TransitionThreshold", "double"),
                  ("TransitionDirection", "short")]
    columns = [("ControlName", "string"), ("ReadbackName", "string"), ("Provider", "string"),
               ("ExpectNumeric", "character"), ("ExpectFieldType", "string"), ("ExpectElements", "long")]
    text = _sdds(source, columns, [(("g", soft_ioc.pv("range1"), 0.5, 1), [(pv, "W", "ca", "y", "scalarArray", 16)])],
                 parameters).read_text()
    source.write_text(text.replace('"y"', "y"))
  with _running(both, tmp_path, program, source, tmp_path, "-time=6", "-sampleInterval=0.2",
                "-circularBuffer=before=12,after=2", "-pendIOtime=0.3") as (process, log):
    _eventually(lambda: _captures(tmp_path), log)
    time.sleep(1.5)
    with _outage(kind, ioc):
      time.sleep(1.5)
      soft_ioc.put("range1", "1")
      time.sleep(1.5)
    assert process.wait(timeout=30) == 0, log.read_text()

  def array(name):
    result = ioc.run(_sdds_executable("sdds2stream"), _captures(tmp_path), f"-arrays={name}")
    return [float(value) for value in result.stdout.split()]

  errors, elements = array("CAerrors"), array("W")
  assert set(errors) <= {0, 1} and len(elements) == 16 * len(errors) > 0, (errors, elements)
  if not _waits_for_reply(program, kind):
    assert len(set(errors)) == 2, (errors, elements)
  for i, error in enumerate(errors):
    assert elements[16 * i:16 * (i + 1)] == ([0] * 16 if error else values), (errors, elements)
