"""Programs that move PVs must reach the right value, and put it back when they stop early.

The IOC follows the PV that a program moves, so a test sees the extreme values and the
largest step even if they last for a moment only.
"""

from __future__ import annotations

import os
from pathlib import Path
import signal
import time

import pytest

from test_fix_unsafe_values import _eventually, _sdds, posix_only
from test_ioc_compatibility import IOC, ROOT, epics_bin
from test_release_workflows import _running

SIGNALS = [pytest.param(signal.SIGINT, id="SIGINT"), pytest.param(signal.SIGTERM, id="SIGTERM")]
# move: the PV that is moved.  highest, lowest, largest: what it did since the last reset.
# error: how far move is from 0.5, for squishPVs.
RECORDS = '''
record(ao,"$(P)move") { field(PREC,"9") }
record(ao,"$(P)other") { field(PREC,"9") }
record(calc,"$(P)highest") { field(INPA,"$(P)move CP") field(INPB,"$(P)highest") field(CALC,"MAX(A,B)") field(PREC,"9") }
record(calc,"$(P)lowest") { field(INPA,"$(P)move CP") field(INPB,"$(P)lowest") field(CALC,"MIN(A,B)") field(PREC,"9") }
record(ao,"$(P)before") { field(PREC,"9") }
record(calcout,"$(P)largest") {
  field(INPA,"$(P)move CP") field(INPB,"$(P)largest") field(INPC,"$(P)before")
  field(CALC,"MAX(B,ABS(A-C))") field(OCAL,"A") field(DOPT,"Use OCAL") field(OUT,"$(P)before PP") field(PREC,"9")
}
record(calc,"$(P)error") { field(INPA,"$(P)move CP") field(CALC,"A-0.5") field(PREC,"9") }
record(ao,"$(P)constant") { field(VAL,"5") field(PINI,"YES") }
'''


class MoveIOC(IOC):

  def __init__(self, bin_dir, directory):
    super().__init__(bin_dir, directory)
    self.env.update(LOG_HOST="127.0.0.1", LOG_PORT="59999")
    with self.db.open("a") as stream:
      stream.write(RECORDS)

  def reset(self, value):
    for name in ("move", "other", "before", "highest", "lowest"):
      self.put(name, value)
    time.sleep(0.1)
    self.put("largest", 0)
    assert (self.value("highest"), self.value("lowest"), self.value("largest")) == (value, value, 0)

  def value(self, name):
    return float(self.get(name, "ca", "-floatFormat=%.12g"))


@pytest.fixture(scope="module")
def server(tmp_path_factory):
  bin_dir = epics_bin(Path(os.environ.get("EPICS_BASE", ROOT.parent / "epics-base")).resolve())
  if bin_dir is None:
    pytest.skip("these tests require a built softIocPVA; set EPICS_BASE (and EPICS_HOST_ARCH)")
  instance = MoveIOC(bin_dir, tmp_path_factory.mktemp("move_ioc"))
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
  server.reset(5)
  return server


# --- sddsexperiment and sddsvexperiment ---------------------------------------------------------

def _experiment(program, ioc, tmp_path, variable, execute="", measurements=1):
  """Input that moves the PV in steps. variable and execute hold more namelist fields."""
  source, output = tmp_path / "run.exp", tmp_path / "output.sdds"
  execute = f"&execute {execute} &end\n"
  if program == "sddsexperiment":
    text = "".join(f'&measurement control_name="{ioc.pv("constant")}", column_name="M{i}", number_to_average=1 &end\n'
                   for i in range(measurements))
    text += f'&variable control_name="{ioc.pv("move")}", column_name="V", index_number=0, {variable} &end\n'
  else:
    # The PV name is <rootname><suffix>.
    roots = _sdds(tmp_path / "roots.sdds", [("Rootname", "string")], [((), [(ioc.prefix,)] * measurements)])
    suffixes = _sdds(tmp_path / "suffixes.sdds", [("Suffix", "string"), ("NumberToAverage", "long")],
                     [((), [("constant", 1)])])
    text = f'&rootname_list filename="{roots}" &end\n&suffix_list filename="{suffixes}" &end\n'
    text += f'&variable PV_name="{ioc.pv("move")}", parameter_name="V", index_number=0, {variable} &end\n'
  source.write_text(text + execute)
  return source, output


BOTH = pytest.mark.parametrize("program", ["sddsexperiment", "sddsvexperiment"])


@posix_only
@pytest.mark.parametrize("number", SIGNALS)
def test_interrupted_ramp_stops_and_returns(ioc, tmp_path, number):
  """delta_limit keeps each step at 2 or less, also after the signal."""
  variable = "index_limit=2, initial_value=5, final_value=105, delta_limit=2, delta_pause=0.5"
  files = _experiment("sddsexperiment", ioc, tmp_path, variable)
  with _running(ioc, tmp_path, "sddsexperiment", *files, "-pendIOtime=3") as (process, log):
    _eventually(lambda: ioc.value("move") > 6, log)
    process.send_signal(number)
    assert process.wait(timeout=20) == 1
  assert ioc.value("move") == 5, log.read_text()
  assert ioc.value("highest") < 15, log.read_text()


@pytest.mark.parametrize("variable,first,last", [
  ("initial_value=40, final_value=48", 40, 48),
  ("initial_value=-4, final_value=4, relative_to_original=1", 46, 54),
  ('initial_value=-4, final_value=4, function="+"', 46, 54),
], ids=["absolute", "relative", "function"])
def test_delta_limit_starts_at_the_present_value(ioc, tmp_path, variable, first, last):
  ioc.reset(50)
  files = _experiment("sddsexperiment", ioc, tmp_path,
                      f"index_limit=3, {variable}, delta_limit=1, delta_pause=0.02", "ramp_steps=21, ramp_pause=0.02, cycles=2")
  ioc.run("sddsexperiment", *files, "-pendIOtime=3")
  assert ioc.value("move") == 50
  assert ioc.value("lowest") == pytest.approx(min(first, last, 50))
  assert ioc.value("highest") == pytest.approx(max(first, last, 50))
  assert ioc.value("largest") <= 1.001


@posix_only
@BOTH
@pytest.mark.parametrize("number", SIGNALS)
def test_interrupted_substeps_stop_and_return(ioc, tmp_path, program, number):
  variable = "index_limit=2, initial_value=5, final_value=105, substeps=50, substep_pause=0.5"
  files = _experiment(program, ioc, tmp_path, variable)
  with _running(ioc, tmp_path, program, *files, "-pendIOtime=3") as (process, log):
    _eventually(lambda: 6 < ioc.value("move") < 50, log)
    process.send_signal(number)
    assert process.wait(timeout=20) == 1
  assert ioc.value("move") == 5, log.read_text()
  if program == "sddsexperiment":
    assert ioc.value("highest") < 15, log.read_text()


@posix_only
@BOTH
@pytest.mark.parametrize("number", SIGNALS)
def test_interrupted_initial_ramp_returns(ioc, tmp_path, program, number):
  files = _experiment(program, ioc, tmp_path, "index_limit=2, initial_value=45, final_value=50",
                      "ramp_steps=21, ramp_pause=0.1")
  with _running(ioc, tmp_path, program, *files, "-pendIOtime=3") as (process, log):
    _eventually(lambda: ioc.value("move") > 6, log)
    process.send_signal(number)
    assert process.wait(timeout=30) == 1
  assert ioc.value("move") == 5, log.read_text()


@posix_only
@BOTH
def test_failed_write_of_the_output_file_returns_the_pv(ioc, tmp_path, program):
  """A limit on the file size stands in for a full disk."""
  import resource
  import subprocess
  from test_ioc_compatibility import CLIENT

  def limit():
    signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
    resource.setrlimit(resource.RLIMIT_FSIZE, (16384, 16384))

  files = _experiment(program, ioc, tmp_path, "index_limit=200, initial_value=100, final_value=300", measurements=40)
  result = subprocess.run([str(CLIENT / program), *map(str, files), "-pendIOtime=3"], env=ioc.env, text=True,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, preexec_fn=limit, timeout=60)
  assert result.returncode == 1, result.stdout
  assert 100 <= ioc.value("highest") < 300, "The file limit was not reached during the experiment"
  assert ioc.value("move") == 5, result.stdout


@BOTH
def test_finished_experiment_returns_the_pv_and_keeps_its_data(ioc, tmp_path, program):
  files = _experiment(program, ioc, tmp_path, "index_limit=3, initial_value=10, final_value=30")
  ioc.run(program, *files, "-pendIOtime=3")
  assert ioc.value("highest") == 30
  assert ioc.value("move") == 5
  assert files[1].stat().st_size > 0


# --- sddsoptimize -------------------------------------------------------------------------------

def _optimize(ioc, tmp_path, step, change=1e-7, evaluations=1, gain=1.0, check=True, wait=0.03, first_files=(), weight=-0.5):
  """Set the knob to 10, then try other values. change is the first change of the knob."""
  variables = _sdds(tmp_path / "variables.sdds", [("ControlName", "string"), ("LowerLimit", "double"),
                                                  ("UpperLimit", "double"), ("InitialChange", "double"),
                                                  ("InitialValue", "double")],
                    [((0.0,), [("KNOB", -100.0, 100.0, change, 10.0)])], [("PauseAfterChange", "double")])
  measurement = _sdds(tmp_path / "measurement.sdds", [("ControlName", "string"), ("ReadbackName", "string"),
                                                      ("ReadbackUnits", "string")],
                      [((1e-9, 1, 0.01), [(ioc.pv("constant"), "constant", "")])],
                      [("Tolerance", "double"), ("NumberToAverage", "long"), ("PauseBetweenReadings", "double")])
  parameters = [("ControlName", "string"), ("Gain", "double")]
  values = ("KNOB", gain)
  if step is not None:
    parameters += [("StepSize", "double"), ("WaitTime", "double")]
    values += (step, wait)
  knob = _sdds(tmp_path / "knob.sdds", [("ControlName", "string"), ("Weight", "double")],
               [(values, [(ioc.pv("move"), 1.0), (ioc.pv("other"), weight)])], parameters)
  return ioc.run("sddsoptimize", f"-varFile={variables}", f"-measFile={measurement}", f"-knobFiles={','.join(map(str, [*first_files, knob]))}",
                 f"-simplex=restarts=1,cycles=1,evaluations={evaluations},no1dscans", check=check, timeout=60)


@pytest.mark.parametrize("step", [None, 20.0, 10.0, 2.5, 2.0, 0.9, 4.0])
def test_knob_with_step_size_reaches_the_value(ioc, tmp_path, step):
  """The knob moves from 0 to 10, so its PVs change by 10 and -5."""
  ioc.reset(0)
  _optimize(ioc, tmp_path, step)
  assert ioc.value("move") == pytest.approx(10, abs=1e-6)
  assert ioc.value("other") == pytest.approx(-5, abs=1e-6)
  assert ioc.value("highest") == pytest.approx(10, abs=1e-6)
  if step:
    assert ioc.value("largest") <= step + 1e-6


def test_several_knob_moves_with_step_size_agree_with_direct_moves(ioc, tmp_path):
  result = []
  for step in (None, 1.5):
    ioc.reset(0)
    _optimize(ioc, tmp_path, step, change=4.0, evaluations=4, gain=0.5)
    result.append([ioc.value(name) for name in ("move", "other", "highest", "lowest")])
  assert result[0][2] > 5, "The knob did not move beyond its initial value"
  assert result[1] == pytest.approx(result[0], abs=1e-6)


def test_wait_time_of_zero_does_not_stop_the_ramp(ioc, tmp_path):
  ioc.reset(0)
  _optimize(ioc, tmp_path, 2.5, wait=0.0)
  assert ioc.value("move") == pytest.approx(10, abs=1e-6)


def test_step_size_of_another_knob_file_is_not_used(ioc, tmp_path):
  ioc.reset(0)
  other = _sdds(tmp_path / "other.sdds", [("ControlName", "string"), ("Weight", "double")],
                [(("KNOB", 0.0, 1.0, 0.03), [(ioc.pv("other"), 0.0)])],
                [("ControlName", "string"), ("Gain", "double"), ("StepSize", "double"), ("WaitTime", "double")])
  _optimize(ioc, tmp_path, None, first_files=[other])
  assert ioc.value("move") == pytest.approx(10, abs=1e-6)
  assert ioc.value("largest") == pytest.approx(10, abs=1e-6), "The knob was moved in steps"


@pytest.mark.parametrize("step", [None, 1.0])
@pytest.mark.parametrize("invalid", [{"weight": float("nan")}, {"gain": float("inf")}, {"weight": 1e308}, {}],
                         ids=["weight", "gain", "overflow", "reading"])
def test_invalid_knob_prevents_any_move(ioc, tmp_path, step, invalid):
  ioc.reset(0)
  if not invalid:
    ioc.put("other", "nan")
  result = _optimize(ioc, tmp_path, step, check=False, **invalid)
  assert result.returncode == 1, result.stderr
  assert ioc.value("largest") == 0
  assert ioc.value("move") == 0


def test_negative_step_size_is_refused(ioc, tmp_path):
  ioc.reset(0)
  result = _optimize(ioc, tmp_path, -1.0, check=False)
  assert result.returncode == 1 and "StepSize" in result.stderr, result.stderr
  assert ioc.value("largest") == 0


# --- squishPVs ----------------------------------------------------------------------------------

def _squish(ioc, tmp_path, bpm, limits=None, gain=-1.0):
  parameters, values = [("CorrectorPV", "string"), ("Gain", "double")], (ioc.pv("move"), gain)
  if limits:
    parameters += [("LowerLimit", "double"), ("UpperLimit", "double")]
    values += limits
  return _sdds(tmp_path / "groups.sdds", [("BpmPV", "string")], [(values, [(ioc.pv(bpm),)])], parameters)


@pytest.mark.parametrize("start", [0.9, 0.1, 0.0, 1.0])
@pytest.mark.parametrize("gain", [-1.0, 1.0])
def test_corrector_returns_after_a_step_cut_short_by_a_limit(ioc, tmp_path, start, gain):
  """Nothing improves the constant, so the corrector must end where it started."""
  ioc.reset(start)
  source = _squish(ioc, tmp_path, "constant", (0.0, 1.0), gain)
  ioc.run("squishPVs", source, "-stepSize=5", "-averages=1,0.02", "-criterion=mav", "-subdivisions=2,3")
  assert ioc.value("move") == pytest.approx(start, abs=1e-9)
  assert 0 <= ioc.value("lowest") and ioc.value("highest") <= 1


def test_corrector_with_limits_finds_the_minimum(ioc, tmp_path):
  ioc.reset(0.9)
  source = _squish(ioc, tmp_path, "error", (0.0, 1.0))
  ioc.run("squishPVs", source, "-stepSize=5", "-averages=1,0.05", "-settlingTime=0.05", "-criterion=mav",
          "-subdivisions=5,3")
  assert ioc.value("move") == pytest.approx(0.5, abs=0.05)
  assert 0 <= ioc.value("lowest") and ioc.value("highest") <= 1


@posix_only
@pytest.mark.parametrize("number", SIGNALS)
def test_interrupted_trial_step_is_undone(ioc, tmp_path, number):
  ioc.reset(0.9)
  source = _squish(ioc, tmp_path, "constant")
  with _running(ioc, tmp_path, "squishPVs", source, "-stepSize=5", "-averages=1,0.1",
                "-settlingTime=5") as (process, log):
    _eventually(lambda: ioc.value("move") != 0.9, log)
    process.send_signal(number)
    assert process.wait(timeout=10) == 1
  assert ioc.value("move") == pytest.approx(0.9, abs=1e-9), log.read_text()
