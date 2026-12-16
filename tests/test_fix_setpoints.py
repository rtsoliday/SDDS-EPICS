"""Programs must only write the setpoints that they were asked for.

No value outside of the given limits, no NaN, and no change of a PV or of a waveform
element that the input does not mention.  The PV "move" is followed by the IOC, so that
a test sees every value that was written (see test_hardware_moves.py).
"""

from __future__ import annotations

import os
import re
import time

import pytest

from conftest import _executable, _invoke, _sdds_executable
from test_fix_unsafe_values import _sdds, _waveform
from test_hardware_moves import ioc, server
from test_rampload import _isolated_ca_environment
from test_release_workflows import _running, _wait_for

control_programs = pytest.mark.parametrize("program", ["sddscontrollaw", "sddspvacontrollaw"])
feedforward_programs = pytest.mark.parametrize("program", ["sddsfeedforward", "sdds2dfeedforward"])


def _range(ioc):
  """Lowest and highest value that move had since the last reset."""
  time.sleep(0.1)
  return ioc.value("lowest"), ioc.value("highest")


def _array(ioc, name):
  """The present elements of a waveform."""
  return [float(value) for value in ioc.get(name).split(",")[1:]]


# --- sddscontrollaw and sddspvacontrollaw -------------------------------------------------------

def _matrix(ioc, tmp_path, actuators):
  return _sdds(tmp_path / "matrix.sdds", [("CorrectorNames", "string"), (ioc.pv("double"), "double")],
               [((), [(name, 1.0) for name in actuators])])


def _filter(ioc, tmp_path, **coefficients):
  return _sdds(tmp_path / "filter.sdds", [("DeviceName", "string"), *((name, "double") for name in coefficients)],
               [((), [(ioc.pv("move"), *coefficients.values())])])


@control_programs
def test_filter_without_an_error_keeps_the_actuator(ioc, tmp_path, program):
  """The filter works on changes: its history must not start at the setpoint."""
  ioc.reset(50)
  ioc.put("double", 0)
  ioc.run(program, _matrix(ioc, tmp_path, [ioc.pv("move")]), tmp_path / "output.sdds", "-gain=1", "-steps=4", "-interval=0.1",
          f"-filterFile={_filter(ioc, tmp_path, a0=1.0, a1=-0.9, b0=0.1)}")
  assert _range(ioc) == (50, 50)


@control_programs
def test_filter_uses_every_b_coefficient(ioc, tmp_path, program):
  """With b1 alone, each correction is the error of the step before."""
  ioc.reset(50)
  ioc.put("double", 1)
  ioc.run(program, _matrix(ioc, tmp_path, [ioc.pv("move")]), tmp_path / "output.sdds", "-gain=1", "-steps=4", "-interval=0.1",
          f"-filterFile={_filter(ioc, tmp_path, a0=1.0, a1=0.0, b0=0.0, b1=1.0)}")
  assert ioc.value("move") == pytest.approx(47)
  assert ioc.value("highest") == 50


@control_programs
def test_control_law_waits_between_corrections(ioc, tmp_path, program):
  ioc.put("double", 1)
  start = time.monotonic()
  ioc.run(program, _matrix(ioc, tmp_path, [ioc.pv("move")]), tmp_path / "output.sdds", "-gain=0.1", "-steps=4", "-interval=1",
          timeout=20)
  assert time.monotonic() - start > 2.9


@control_programs
@pytest.mark.parametrize("names", [["WaveformPV"], ["ReadWaveformPV", "WriteWaveformPV"]], ids=["one PV", "two PVs"])
def test_actuator_waveform_keeps_other_elements(ioc, tmp_path, program, names):
  """Only d1, d2 and d4 are in the matrix, and the waveform has a fifth element that the file does not mention."""
  listed = [("d1", 0), ("d2", 1), ("d3", 2), ("d4", 3), ("d5", 4)]
  ioc.put("double", 1)
  ioc.run("sddswput", _waveform(tmp_path / "start.sdds", ioc.pv("waveDOUBLE"), "double", [11.0, 12.0, 13.0, 14.0, 15.0]))
  waveforms = _sdds(tmp_path / "actuators.sdds", [("DeviceName", "string"), ("Index", "long")],
                    [((ioc.pv("waveDOUBLE"),) * len(names), listed)], [(name, "string") for name in names])

  ioc.run(program, _matrix(ioc, tmp_path, ["d1", "d2", "d4"]), tmp_path / "output.sdds", "-gain=1", "-steps=2",
          "-interval=0.1", f"-waveforms={waveforms},actuator")

  assert _array(ioc, "waveDOUBLE") == pytest.approx([9, 10, 13, 12, 15])


@pytest.mark.parametrize("program,prefix", [("sddscontrollaw", ""), ("sddspvacontrollaw", ""), ("sddspvacontrollaw", "pva://")],
                         ids=["sddscontrollaw", "sddspvacontrollaw-ca", "sddspvacontrollaw-pva"])
@pytest.mark.parametrize("names", [["WaveformPV"], ["ReadWaveformPV", "WriteWaveformPV"]], ids=["one PV", "two PVs"])
@pytest.mark.parametrize("rows", [5, 4], ids=["all rows", "last row missing"])
def test_proportional_control_sends_no_old_changes(ioc, tmp_path, program, prefix, names, rows):
  """The waveform holds changes that the IOC adds to the setpoints at every write.

  d3 and d5 are not in the matrix. The last changes in these elements were sent again at every step.
  """
  listed = [("d1", 0), ("d2", 1), ("d3", 2), ("d4", 3), ("d5", 4)][:rows]
  ioc.put("double", 1)
  ioc.run("sddswput", _waveform(tmp_path / "start.sdds", ioc.pv("waveDOUBLE"), "double", [11.0, 12.0, 13.0, 14.0, 15.0]))
  waveforms = _sdds(tmp_path / "actuators.sdds", [("DeviceName", "string"), ("Index", "long")],
                    [((prefix + ioc.pv("waveDOUBLE"),) * len(names), listed)], [(name, "string") for name in names])

  ioc.run(program, _matrix(ioc, tmp_path, ["d1", "d2", "d4"]), tmp_path / "output.sdds", "-proportional", "-gain=1",
          "-steps=2", "-interval=0.1", f"-waveforms={waveforms},actuator")

  assert _array(ioc, "waveDOUBLE") == pytest.approx([-1, -1, 0, -1, 0])


@control_programs
@pytest.mark.parametrize("names", [["WaveformPV"], ["ReadWaveformPV", "WriteWaveformPV"]], ids=["one PV", "two PVs"])
def test_actuator_waveform_with_every_element_in_the_matrix(ioc, tmp_path, program, names):
  listed = [("d2", 1), ("d1", 0), ("d3", 2)]
  ioc.put("double", 1)
  ioc.run("sddswput", _waveform(tmp_path / "start.sdds", ioc.pv("waveDOUBLE"), "double", [11.0, 12.0, 13.0]))
  waveforms = _sdds(tmp_path / "actuators.sdds", [("DeviceName", "string"), ("Index", "long")],
                    [((ioc.pv("waveDOUBLE"),) * len(names), listed)], [(name, "string") for name in names])
  ioc.run(program, _matrix(ioc, tmp_path, ["d1", "d2", "d3"]), tmp_path / "output.sdds", "-gain=1", "-steps=2",
          "-interval=0.1", f"-waveforms={waveforms},actuator")
  assert _array(ioc, "waveDOUBLE") == pytest.approx([9, 10, 11])


@control_programs
@pytest.mark.parametrize("listed", [[("d1", 0), ("d2", 1), ("d4", 3)], [("d1", 0), ("d2", 1), ("d3", 2)]],
                         ids=["index missing", "end missing"])
def test_actuator_waveform_that_is_not_described_completely(ioc, tmp_path, program, listed):
  """d4 was written to the third element, and the waveform was cut to three elements."""
  ioc.put("double", 1)
  ioc.run("sddswput", _waveform(tmp_path / "start.sdds", ioc.pv("waveDOUBLE"), "double", [11.0, 12.0, 13.0, 14.0]))
  waveforms = _sdds(tmp_path / "actuators.sdds", [("DeviceName", "string"), ("Index", "long")],
                    [((ioc.pv("waveDOUBLE"),), listed)], [("WaveformPV", "string")])

  result = ioc.run(program, _matrix(ioc, tmp_path, [name for name, _ in listed]), tmp_path / "output.sdds", "-gain=1",
                   "-steps=1", "-interval=0.1", f"-waveforms={waveforms},actuator", check=False)

  values = _array(ioc, "waveDOUBLE")
  if result.returncode:
    assert values == [11, 12, 13, 14]
    assert ioc.pv("waveDOUBLE") in result.stdout + result.stderr
  else:
    assert listed[2] == ("d3", 2)
    assert values == pytest.approx([10, 11, 12, 14])


@control_programs
@pytest.mark.parametrize("provider", ["ca", "pva"])
@pytest.mark.parametrize("start,expected", [
  ([], [10, 11, 12]),
  ([1.0, 2.0], [10, 11, 12]),
  ([1.0, 2.0, 3.0, 4.0, 5.0], [10, 11, 12, 4, 5]),
  ([0.0] * 16, [10, 11, 12] + [0] * 13),
], ids=["empty", "shorter", "longer", "full of zeros"])
@pytest.mark.parametrize("matched", [3, 2], ids=["all in the matrix", "d3 not in the matrix"])
def test_written_waveform_with_another_length(ioc, tmp_path, program, provider, start, expected, matched):
  """The PV that is written is empty after the IOC starts, and may have more elements than the file has rows.

  sddspvacontrollaw stopped, although the new values do not depend on what the PV has.
  """
  ioc.stop()
  ioc.start()
  ioc.put("double", 1)
  ioc.run("sddswput", _waveform(tmp_path / "read.sdds", ioc.pv("waveDOUBLE"), "double", [11.0, 12.0, 13.0]))
  if start:
    ioc.run("sddswput", _waveform(tmp_path / "start.sdds", ioc.pv("waveFLOAT"), "float", start))
  prefix = "pva://" if provider == "pva" and program == "sddspvacontrollaw" else ""
  waveforms = _sdds(tmp_path / "actuators.sdds", [("DeviceName", "string"), ("Index", "long")],
                    [((prefix + ioc.pv("waveDOUBLE"), prefix + ioc.pv("waveFLOAT")), [("d1", 0), ("d2", 1), ("d3", 2)])],
                    [("ReadWaveformPV", "string"), ("WriteWaveformPV", "string")])
  names = ["d1", "d2", "d3"][:matched]
  ioc.run(program, _matrix(ioc, tmp_path, names), tmp_path / "output.sdds", "-gain=1", "-steps=2", "-interval=0.1",
          f"-waveforms={waveforms},actuator")
  if matched == 2:
    # d3 keeps its value. An element that the PV did not have is 0.
    expected = expected[:2] + [start[2] if len(start) > 2 else 0] + expected[3:]
  assert _array(ioc, "waveFLOAT") == pytest.approx(expected)


@pytest.mark.parametrize("program,prefix", [("sddscontrollaw", ""), ("sddspvacontrollaw", ""),
                                            ("sddspvacontrollaw", "pva://")])
@pytest.mark.parametrize("grow", [True, False], ids=["grow", "shrink"])
def test_write_waveform_changes_length_between_corrections(ioc, tmp_path, program, prefix, grow):
  ioc.put("double", 1)
  read, write = ioc.pv("waveDOUBLE"), ioc.pv("waveFLOAT")
  ioc.run("sddswput", _waveform(tmp_path / "read.sdds", read, "double", [11., 12., 13.]))
  tail = [44., 55.]
  initial = [1., 2., 3.] + ([] if grow else tail)
  ioc.run("sddswput", _waveform(tmp_path / "start.sdds", write, "float", initial))
  names = ["d1", "d2", "d3"]
  waves = _sdds(tmp_path / "waves.sdds", [("DeviceName", "string"), ("Index", "long")],
                [((prefix + read, prefix + write), list(zip(names, range(3))))],
                [("ReadWaveformPV", "string"), ("WriteWaveformPV", "string")])
  with _running(ioc, tmp_path, program, _matrix(ioc, tmp_path, names), tmp_path / "output.sdds",
                "-steps=2", "-interval=1.4", "-gain=1", f"-waveforms={waves},actuator") as (process, log):
    _wait_for(process, log, lambda: _array(ioc, "waveFLOAT") == [10., 11., 12.] + initial[3:])
    changed = [1., 2., 3.] + (tail if grow else [])
    ioc.run("sddswput", _waveform(tmp_path / "change.sdds", write, "float", changed))
    assert process.wait(timeout=10) == 0, log.read_text()
  assert _array(ioc, "waveFLOAT") == [10., 11., 12.] + changed[3:]


@control_programs
def test_longer_written_waveform_needs_the_index_of_each_element(ioc, tmp_path, program):
  """The third row is the fourth element, so the rows do not tell where the values go."""
  ioc.put("double", 1)
  ioc.run("sddswput", _waveform(tmp_path / "read.sdds", ioc.pv("waveDOUBLE"), "double", [11.0, 12.0, 13.0]))
  ioc.run("sddswput", _waveform(tmp_path / "start.sdds", ioc.pv("waveFLOAT"), "float", [1.0, 2.0, 3.0, 4.0]))
  waveforms = _sdds(tmp_path / "actuators.sdds", [("DeviceName", "string"), ("Index", "long")],
                    [((ioc.pv("waveDOUBLE"), ioc.pv("waveFLOAT")), [("d1", 0), ("d2", 1), ("d4", 3)])],
                    [("ReadWaveformPV", "string"), ("WriteWaveformPV", "string")])
  result = ioc.run(program, _matrix(ioc, tmp_path, ["d1", "d2", "d4"]), tmp_path / "output.sdds", "-gain=1", "-steps=1",
                   "-interval=0.1", f"-waveforms={waveforms},actuator", check=False)
  assert result.returncode != 0
  assert f"{ioc.pv('waveFLOAT')} has 4 elements" in result.stdout + result.stderr
  assert _array(ioc, "waveFLOAT") == [1, 2, 3, 4]


# --- sddsoptimize -------------------------------------------------------------------------------

METHODS = ["-simplex=restarts=1,cycles=1,evaluations=25", "-rcds=evaluations=25", "-rcds=evaluations=25,noise=0.01",
           "-1dscan=evaluations=25,cycles=1"]
# Without a noise level, -rcds takes a few small steps only and may stop far from the best value.
SHORT = "-rcds=evaluations=25"


def _optimize(ioc, tmp_path, method, measured, target, variables):
  """variables holds (PV, lower limit, upper limit, first step, start, Disable)."""
  columns = [("ControlName", "string"), ("LowerLimit", "double"), ("UpperLimit", "double"), ("InitialChange", "double"),
             ("InitialValue", "double"), ("Disable", "short")]
  variables = _sdds(tmp_path / "variables.sdds", columns, [((0.02,), [(ioc.pv(name), *rest) for name, *rest in variables])],
                    [("PauseAfterChange", "double")])
  measurements = _sdds(tmp_path / "measurements.sdds", [("ControlName", "string"), ("ReadbackName", "string"),
                                                        ("ReadbackUnits", "string"), ("DesiredValue", "double")],
                       [((1e-9, 1, 0.01), [(ioc.pv(measured), "signal", "", target)])],
                       [("Tolerance", "double"), ("NumberToAverage", "long"), ("PauseBetweenReadings", "double")])
  return ioc.run("sddsoptimize", f"-varFile={variables}", f"-measFile={measurements}", method, check=False, timeout=40)


@pytest.mark.parametrize("method", METHODS)
@pytest.mark.parametrize("start,target,best", [(0.0, -5.0, 0.0), (9.5, 20.0, 10.0), (5.0, 7.0, 7.0)],
                         ids=["best below", "best above", "best inside"])
def test_optimizer_stays_within_the_limits(ioc, tmp_path, method, start, target, best):
  ioc.reset(start)
  result = _optimize(ioc, tmp_path, method, "move", target, [("move", 0.0, 10.0, 0.4, start, 0)])
  assert result.returncode == 0, result.stderr
  lowest, highest = _range(ioc)
  assert lowest >= 0 and highest <= 10
  if method != SHORT:
    assert ioc.value("move") == pytest.approx(best, abs=0.5)


@pytest.mark.parametrize("method", METHODS)
@pytest.mark.parametrize("limits,disable", [((0.0, 10.0), 1), ((5.0, 5.0), 0)], ids=["Disable", "equal limits"])
def test_optimizer_does_not_move_fixed_variables(ioc, tmp_path, method, limits, disable):
  ioc.put("double", 5)
  # A disabled variable before the free one, as the scan looked up its first steps by the wrong index.
  result = _optimize(ioc, tmp_path, method, "double", 7.0, [("move", *limits, 0.4, 5.0, disable), ("double", 0.0, 10.0, 0.4, 5.0, 0)])
  assert result.returncode == 0, result.stderr
  assert _range(ioc) == (5, 5)
  assert float(ioc.get("double")) != 5
  if method != SHORT:
    assert float(ioc.get("double")) == pytest.approx(7, abs=0.5)


@pytest.mark.parametrize("method", METHODS)
@pytest.mark.parametrize("start", [12.0, float("nan")])
def test_optimizer_refuses_a_bad_start(ioc, tmp_path, method, start):
  result = _optimize(ioc, tmp_path, method, "move", 7.0, [("move", 0.0, 10.0, 0.4, start, 0)])
  assert result.returncode != 0
  assert _range(ioc) == (5, 5)


# --- sddsfeedforward and sdds2dfeedforward ------------------------------------------------------

def _feedforward(ioc, tmp_path, program, limit=None):
  """A table that gives 10 times the readback "double"."""
  readbacks = ["Readback"] if program == "sddsfeedforward" else ["Readback1", "Readback2"]
  parameters = [(f"{name}Name", "string") for name in readbacks] + [("ActuatorName", "string")]
  values = [ioc.pv(name) for name in ("double", "constant")[:len(readbacks)] + ("move",)]
  if limit is not None:
    parameters.append(("ActuatorChangeLimit", "double"))
    values.append(limit)
  rows = [(x, *rest, 10 * x) for x in (0.0, 90.0) for rest in ([()] if len(readbacks) == 1 else [(0.0,), (10.0,)])]
  return _sdds(tmp_path / "feedforward.sdds", [(f"{name}Value", "double") for name in readbacks] + [("ActuatorValue", "double")],
               [(values, rows)], parameters).as_posix()


@feedforward_programs
def test_feedforward_advance_uses_the_correction_interval(ioc, tmp_path, program):
  """The averaging takes 0.3 s of the interval of 0.5 s, which made the change per second 2.5 times too large."""
  ioc.put("double", 1)
  source = _feedforward(ioc, tmp_path, program)
  with _running(ioc, tmp_path, program, source, "-steps=8", "-interval=0.5", "-averageOf=4,interval=0.1", "-advance=0.25",
                "-verbose") as (process, log):
    value = 1
    while process.poll() is None:
      value += 1
      ioc.put("double", value)
  number = r"(-?[\d.]+|-?nan\S*|-?inf\S*)"
  pattern = (rf"is advanced from {number} to {number}\." if program == "sddsfeedforward" else
             rf"is advanced from \({number}, {number}\) to \({number}, {number}\)\.")
  steps = [(float(step[0]), float(step[len(step) // 2])) for step in re.findall(pattern, log.read_text())]
  assert len(steps) >= 5, log.read_text()
  for (before, _), (present, advanced) in zip(steps, steps[1:]):
    assert advanced - present == pytest.approx((present - before) / 0.5 * 0.25, abs=1e-5), steps
  assert steps[-1][0] > steps[1][0]


@feedforward_programs
def test_feedforward_advance_when_averaging_takes_the_whole_interval(ioc, tmp_path, program):
  """The change per second was 0/0, and NaN was written."""
  ioc.reset(50)
  ioc.put("double", 5)
  ioc.run(program, _feedforward(ioc, tmp_path, program), "-steps=3", "-interval=0.3", "-averageOf=2,interval=0.3", "-advance=0.5")
  assert _range(ioc) == (50, 50)
  assert ioc.value("move") == 50


@feedforward_programs
def test_feedforward_advance_needs_an_interval(ioc, tmp_path, program):
  ioc.reset(50)
  ioc.put("double", 5)
  result = ioc.run(program, _feedforward(ioc, tmp_path, program), "-steps=3", "-interval=0", "-advance=0.5", check=False)
  assert result.returncode == 1
  assert "-advance needs an -interval above 0" in result.stderr
  assert _range(ioc) == (50, 50)


@feedforward_programs
def test_feedforward_does_not_write_nan(ioc, tmp_path, program):
  ioc.reset(50)
  ioc.put("double", "nan")
  result = ioc.run(program, _feedforward(ioc, tmp_path, program), "-steps=3", "-interval=0.1", check=False)
  ioc.put("double", 5)
  assert "is not a number" in result.stdout + result.stderr
  assert _range(ioc) == (50, 50)
  assert ioc.value("move") == 50


@feedforward_programs
def test_feedforward_offset_only_needs_a_good_start(ioc, tmp_path, program):
  """Without an offset, the actuator would go to the value of the table when the readback is back."""
  ioc.reset(20)
  ioc.put("double", "nan")
  with _running(ioc, tmp_path, program, _feedforward(ioc, tmp_path, program), "-interval=0.3", "-offsetOnly", "-steps=8") as (process, log):
    time.sleep(1)
    ioc.put("double", 9)
    assert process.wait(timeout=20) == 1
  assert "Unable to compute the offset" in log.read_text()
  assert _range(ioc) == (20, 20)
  assert ioc.value("move") == 20


@feedforward_programs
@pytest.mark.parametrize("limit", [None, 5.0])
def test_feedforward_offset_only_waits_for_a_change(ioc, tmp_path, program, limit):
  """The table gives 90 for the readback, so the offset is far above the change limit."""
  ioc.reset(20)
  ioc.put("double", 9)
  options = [_feedforward(ioc, tmp_path, program, limit), "-interval=0.3", "-offsetOnly"]
  ioc.run(program, *options, "-steps=4")
  assert _range(ioc) == (20, 20)

  # A change of 0.4 in the readback is one of 4 in the actuator, which the limit allows.
  with _running(ioc, tmp_path, program, *options, "-steps=8") as (process, log):
    time.sleep(1)
    ioc.put("double", 9.4)
    assert process.wait(timeout=20) == 0, log.read_text()
  assert ioc.value("move") == pytest.approx(24)
  assert ioc.value("highest") == pytest.approx(24)


# --- sddsgencontrolbits -------------------------------------------------------------------------

@pytest.mark.parametrize("mode,planes", [("xy1", [0, 1, 0, 1]), ("xy2", [0, 0, 1, 1])])
def test_plane_switch_is_one_bit(tmp_path, mode, planes):
  """xy2 gave 0 to 3, which also set the accumulator bit of the RAM word, and switched every turn."""
  turn, output, ram = 324, tmp_path / "bits.sdds", tmp_path / "ram.sdds"
  result = _invoke([str(_executable("sddsgencontrolbits")), str(output), f"-planeMode={mode}", "-accumulatorMode=x",
                    "-commutationMode=a", "-sampleMode=continuous", "-samplesPerBunch=1", "-turnMarkerOffset=0",
                    "-transitionDeadTime=0", f"-RAMArrayLength={4 * turn}", f"-scopeArrayLength={4 * turn}",
                    f"-controlRAMFile={ram}"], _isolated_ca_environment(), timeout=20)
  assert result.returncode == 0, result.stderr

  def column(path, name):
    shown = _invoke([str(_sdds_executable("sdds2stream")), str(path), f"-columns={name}"], dict(os.environ))
    assert shown.returncode == 0, shown.stderr
    return list(map(int, shown.stdout.split()))

  expected = [plane for plane in planes for _ in range(turn)]
  # Bit 0 of a RAM word is the plane and bit 1 the accumulator, which is always 0 for x.
  for values in (column(output, "PlaneSwitch0"), [word & 3 for word in column(ram, "Waveform")]):
    # The pattern may be given several times.
    assert values and len(values) % len(expected) == 0
    assert values == expected * (len(values) // len(expected))


# --- cavput -------------------------------------------------------------------------------------

providers = pytest.mark.parametrize("provider", ["ca", "pva"])


@providers
@pytest.mark.parametrize("value", ["3000000000", "-3000000000", "1e300", "nan", "inf"])
def test_cavput_refuses_what_an_integer_cannot_hold(ioc, provider, value):
  """-2147483648 was written, with exit status 0."""
  ioc.put("integer", 7)
  result = ioc.run("cavput", f"-list={ioc.pv('move')}=6,{ioc.pv('integer')}={value}", f"-provider={provider}", "-pendIoTime=3", check=False)
  assert result.returncode != 0
  assert ioc.pv("integer") in result.stderr
  # No value of the list is written.
  assert (int(ioc.get("integer")), ioc.value("move")) == (7, 5)


@providers
@pytest.mark.parametrize("value", ["2147483647", "-2147483648", "12.7", "0"])
def test_cavput_writes_what_an_integer_can_hold(ioc, provider, value):
  ioc.put("integer", 7)
  ioc.put("integer", value, provider)
  assert int(ioc.get("integer")) == int(float(value))


@providers
@pytest.mark.parametrize("value", ["3", "-1", "nan", "1e300"])
def test_cavput_refuses_a_state_that_does_not_exist(ioc, provider, value):
  ioc.put("enum", "ON")
  result = ioc.run("cavput", "-numerical", f"-list={ioc.pv('enum')}={value}", f"-provider={provider}", "-pendIoTime=3", check=False)
  assert result.returncode != 0
  assert ioc.get("enum") == "ON"


@providers
def test_cavput_refuses_waveform_elements_out_of_range(ioc, provider):
  """The same check for each element."""
  def put(name, *values):
    return ioc.run("cavput", "-list=" + ioc.pv(name) + "=" + "\\,".join(map(str, values)), f"-provider={provider}", "-pendIoTime=3",
                   check=False)

  result = put("waveSHORT", 3, 4, 32767, -32768)
  assert result.returncode == 0, result.stderr
  assert _array(ioc, "waveSHORT") == [3, 4, 32767, -32768]
  result = put("waveSHORT", 5, 6, 40000, 7)
  assert result.returncode != 0
  assert "40000" in result.stderr and ioc.pv("waveSHORT") in result.stderr
  assert _array(ioc, "waveSHORT") == [3, 4, 32767, -32768]
  # Channel Access promotes an unsigned 16-bit waveform to a signed 32-bit one.
  assert put("waveUSHORT", 1, 65535).returncode == 0
  assert put("waveUSHORT", 2, 70000).returncode != 0
  assert put("waveUSHORT", 2, -1).returncode != 0
  assert _array(ioc, "waveUSHORT") == [1, 65535]
  assert put("waveFLOAT", 1, 2).returncode == 0
  assert put("waveFLOAT", 2**24 + 1, 7).returncode != 0
  assert _array(ioc, "waveFLOAT") == [1, 2]


def test_cavput_char_array_leaves_scalars_alone(ioc):
  """On Windows, -charArray set the scalar PVs of the list to 0."""
  ioc.put("integer", 7)
  ioc.run("cavput", "-charArray", f"-list={ioc.pv('move')}=6,{ioc.pv('waveCHAR')}=hello,{ioc.pv('integer')}=8", "-pendIoTime=3")
  assert (ioc.value("move"), int(ioc.get("integer"))) == (6, 8)
  assert "hello" in ioc.get("waveCHAR", "ca", "-charArray")
