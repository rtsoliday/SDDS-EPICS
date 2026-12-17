"""A run must leave the PVs at the values that were asked for, and report it when it can't.

Covers the last value of ramps, substeps, knobs after a restart, the final set of toggle,
refused Channel Access puts, and values that are computed from too few or misdated samples,
too late or not at all.
The PV "move" is followed by the IOC, so that a test sees every value that was written
(see test_hardware_moves.py).
"""

from __future__ import annotations

import math
import os
from pathlib import Path
import re
import signal
import statistics
import subprocess
import time
from types import SimpleNamespace

import pytest

from conftest import _command_arguments, _executable
from test_cli_option_inventory import REPOSITORY_ROOT, _makefile_products, _source_for
from test_fix_unsafe_values import _eventually, _hung, _sdds, _table, posix_only, run_control
from test_hardware_moves import MoveIOC, _experiment
from test_ioc_compatibility import ROOT, epics_bin
from test_rampload import _isolated_ca_environment
from test_release_workflows import _running

control_programs = pytest.mark.parametrize("program", ["sddscontrollaw", "sddspvacontrollaw"])
# locked: refuses every put.  slow: takes the value at once, but its processing ends 4 s later.
# busy: each put to busy.A keeps the record itself busy for 4 s.
# sum: a stored beam that loses 5 units per second.  old: processed once, when the IOC starts.
RECORDS = '''
record(ao,"$(P)locked") { field(DISP,"1") field(VAL,"1") field(PINI,"YES") field(PREC,"9") }
record(ao,"$(P)slow") { field(PREC,"9") field(FLNK,"$(P)slowDelay") }
record(seq,"$(P)slowDelay") { field(DLY1,"4") field(DOL1,"1") field(LNK1,"$(P)slowDone PP") }
record(ao,"$(P)slowDone") {}
record(calcout,"$(P)busy") { field(CALC,"A") field(ODLY,"4") field(PREC,"9") }
record(calc,"$(P)sum") { field(SCAN,".1 second") field(INPA,"$(P)sum") field(CALC,"A-0.5") field(PREC,"9") }
record(ao,"$(P)old") { field(PINI,"YES") }
record(longout,"$(P)trigger") {}
record(ao,"$(P)period") { field(VAL,"1000") field(PINI,"YES") }
record(ao,"$(P)lifetime") { field(PREC,"9") }
'''


class FinalIOC(MoveIOC):

  def __init__(self, bin_dir, directory):
    super().__init__(bin_dir, directory)
    with self.db.open("a") as stream:
      stream.write(RECORDS)

  def start(self):
    super().start()
    self.started = time.monotonic()


@pytest.fixture(scope="module")
def server(tmp_path_factory):
  bin_dir = epics_bin(Path(os.environ.get("EPICS_BASE", ROOT.parent / "epics-base")).resolve())
  if bin_dir is None:
    pytest.skip("these tests require a built softIocPVA; set EPICS_BASE (and EPICS_HOST_ARCH)")
  instance = FinalIOC(bin_dir, tmp_path_factory.mktemp("final_ioc"))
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


def _range(ioc):
  """Lowest and highest value that move had since the last reset."""
  time.sleep(0.1)
  return ioc.value("lowest"), ioc.value("highest")


def _text(result):
  return result.stdout + result.stderr


# --- sumSignalLifetime --------------------------------------------------------------------------

def _lifetime(ioc, tmp_path, *options):
  """Arguments for a beam that loses 5 units per second: its lifetime is a fifth of the sum."""
  source = _sdds(tmp_path / "input.sdds", [("ControlName", "string")], [((), [(ioc.pv("sum"),)])])
  ioc.put("lifetime", 0)
  ioc.put("sum", 1000)
  ioc.put("period", 1000) # only injections give updates; an earlier test may have left a short period
  return [source, tmp_path / "lifetime.sdds", "-sumSuffix=sum", "-minimumBPMs=1", "-minimumSamples=10",
          f'-triggerPV={ioc.pv("trigger")}', f'-periodPV={ioc.pv("period")}', f'-lifetimePV={ioc.pv("lifetime")}',
          "-sampleInterval=0.05", "-stepThreshold=0", "-holdoff=0.3", "-guard=0.1", "-units=s",
          "-maximumFitInterval=60", "-pendIOTime=1", "-verbose", *options]


@posix_only
def test_lifetime_common_mode_requires_distinct_bpms(ioc, tmp_path):
  """One fast channel cannot fill bins when two of the three BPMs go quiet."""
  names = [ioc.pv(name) for name in ("double", "move", "before")]
  source = _sdds(tmp_path / "sums.sdds", [("ControlName", "string")], [((), [(name,) for name in names])])
  output, diag = tmp_path / "out.sdds", tmp_path / "diag.sdds"
  ioc.put("period", 30)
  ioc.put("lifetime", 0)
  args = [source, output, "-sumSuffix=e", "-minimumBPMs=3", "-minimumSamples=4",
          f"-triggerPV={ioc.pv('trigger')}", f"-periodPV={ioc.pv('period')}", f"-lifetimePV={ioc.pv('lifetime')}",
          f"-diagnosticFile={diag}", "-sampleInterval=0.02", "-stepBinWidth=0.4", "-stepThreshold=0",
          "-lateFraction=0", "-units=s", "-verbose"]
  with _running(ioc, tmp_path, "sumSignalLifetime", *args) as (process, log):
    _eventually(output.exists, log)
    for step in range(24):
      channels = names[:1] if 6 <= step < 18 else names
      ioc.run("cavput", "-list=" + ",".join(f"{name}={80 - step}" for name in channels))
      time.sleep(0.1)
    ioc.put("period", 1)
    _eventually(lambda: ioc.value("lifetime") > 0, log)
    process.send_signal(signal.SIGINT)
    assert process.wait(timeout=5) == 0, log.read_text()
  times = [t for t, in _table(diag, "TimeOffset")]
  assert len(times) >= 2 and max(b - a for a, b in zip(times, times[1:])) >= 1.0, times


def _inject(ioc):
  ioc.put("trigger", ioc.value("trigger") + 1)


@pytest.mark.parametrize("case", ["sum signal", "trigger"])
def test_lifetime_ignores_old_time_stamps(ioc, tmp_path, case):
  """For a moment, the IOC dates one PV back to the start of the IOC."""
  # The old time must be clearly before the start of the program, and more than 10 s + pendIOTime ago.
  time.sleep(max(0, ioc.started + 13 - time.monotonic()))
  arguments = _lifetime(ioc, tmp_path)

  with _running(ioc, tmp_path, "sumSignalLifetime", *arguments) as (process, log):
    _eventually(arguments[1].exists, log)
    time.sleep(2.5)
    if case == "trigger":
      # an injection with a wrong date, in which the beam doubles
      ioc.put("trigger.TSEL", ioc.pv("old.TIME"))
      ioc.put("sum", 2000)
      _inject(ioc)
      ioc.put("trigger.TSEL", "")
      _eventually(lambda: "Injection update" in log.read_text() or "insufficient fresh data" in log.read_text(), log)
    else:
      ioc.put("sum.TSEL", ioc.pv("old.TIME"))
      time.sleep(0.3)
      ioc.put("sum.TSEL", "")
    ioc.put("lifetime", 0)
    time.sleep(2.5)
    _inject(ioc)
    _eventually(lambda: ioc.value("lifetime") != 0 or process.poll() is not None, log)
    assert process.poll() is None, f"stopped with status {process.returncode:#x}: {log.read_text()}"
    beam = ioc.value("sum")
    process.send_signal(signal.SIGTERM if os.name == "nt" else signal.SIGINT)
    process.wait(timeout=10)
  assert ioc.value("lifetime") == pytest.approx(beam / 5, rel=0.1), log.read_text()
  assert ioc.pv("sum" if case == "sum signal" else "trigger") in log.read_text()


def test_lifetime_with_run_control(ioc, run_control, tmp_path):
  """The first ping took the Channel Access context away, so no lifetime was ever calculated."""
  client = SimpleNamespace(env=dict(ioc.env, EPICS_CA_ADDR_LIST=f"{ioc.env['EPICS_CA_ADDR_LIST']} {run_control.address}"))
  arguments = _lifetime(ioc, tmp_path, f"-runControlPV=string={run_control.name},pingTimeout=20",
                        "-runControlDescription=string=lifetime")
  with _running(client, tmp_path, "sumSignalLifetime", *arguments) as (process, log):
    _eventually(arguments[1].exists, log)
    for _ in range(3):
      ioc.put("lifetime", 0)
      time.sleep(2.5) # longer than the time between pings
      _inject(ioc)
      _eventually(lambda: ioc.value("lifetime") != 0 or process.poll() is not None, log, timeout=10)
      assert process.poll() is None, log.read_text()
      assert ioc.value("lifetime") == pytest.approx(ioc.value("sum") / 5, rel=0.1), log.read_text()
    assert run_control.get("DESC") == "lifetime"
    assert float(run_control.get("SEM")) == 0
    run_control._client("cavput", f"-list={run_control.name}.ABRT=1", "-pendIoTime=2")
    assert process.wait(timeout=10) == 0, log.read_text()
  assert float(run_control.get("SEM")) == 1, "the run control record was not released"
  assert len(_table(arguments[1], "Lifetime")) == 3
  assert "context" not in log.read_text()


def test_run_control_programs_use_preemptive_callbacks():
  """Run control uses pvAccess, which cannot give back a context without preemptive callbacks."""
  checked = []
  for program in sorted(_makefile_products(REPOSITORY_ROOT / "SDDSepics" / "Makefile")):
    source = _source_for(program).read_text(encoding="utf-8", errors="replace")
    if "runControlInit" not in source or not re.search(r"\bca_(context_create|task_initialize)\b", source):
      continue
    checked.append(program)
    assert set(re.findall(r"\bca_context_create\s*\(\s*(\w+)", source)) == {"ca_enable_preemptive_callback"}, program
  assert "sumSignalLifetime" in checked and len(checked) > 10


# --- sddscontrollaw and sddspvacontrollaw -------------------------------------------------------

def _matrix(ioc, tmp_path, actuator="move"):
  return _sdds(tmp_path / "matrix.sdds", [("CorrectorNames", "string"), (ioc.pv("double"), "double")],
               [((), [(ioc.pv(actuator), 1.0)])])


@control_programs
@pytest.mark.parametrize("number", ["0", "-3"])
def test_control_law_keeps_the_number_of_readings(ioc, tmp_path, program, number):
  """With no reading, a readback of 0 was used: the actuator left the right value, -3."""
  ioc.reset(-3)
  ioc.put("double", 3)
  ioc.put("integer", 2)
  arguments = [_matrix(ioc, tmp_path), tmp_path / "output.sdds", "-proportional", "-gain=1", "-steps=14", "-interval=0.5",
               f'-average=PVname={ioc.pv("integer")},interval=0.02']
  with _running(ioc, tmp_path, program, *arguments) as (process, log):
    time.sleep(2)
    ioc.put("integer", number)
    time.sleep(1.5)
    during = _range(ioc)
    running = process.poll() is None
    ioc.put("integer", 1)
    assert process.wait(timeout=30) == 0, log.read_text()
  assert running, "the program ended before the number changed"
  assert during == (-3, -3)
  assert _range(ioc) == (-3, -3)
  assert ioc.pv("integer") in log.read_text()


@control_programs
def test_averaging_does_not_lengthen_the_interval(ioc, tmp_path, program):
  """Every step made the next one longer by the time for averaging."""
  ioc.put("integer", 6)
  ioc.put("double", 0)
  output = tmp_path / "output.sdds"
  result = ioc.run(program, _matrix(ioc, tmp_path), output, "-gain=1", "-steps=9", "-interval=0.6",
                   f'-average=PVname={ioc.pv("integer")},interval=0.05', check=False, timeout=60)
  assert result.returncode == 0, _text(result)
  times = [row[0] for row in _table(output, "ElapsedTime")]
  assert len(times) == 9
  assert statistics.median(b - a for a, b in zip(times, times[1:])) == pytest.approx(0.6, abs=0.15), times


@control_programs
def test_control_law_stops_if_the_averaging_takes_too_long(ioc, tmp_path, program):
  ioc.put("integer", 3)
  ioc.put("double", 0)
  with _running(ioc, tmp_path, program, _matrix(ioc, tmp_path), tmp_path / "output.sdds", "-gain=1", "-steps=1000",
                "-interval=0.5", f'-average=PVname={ioc.pv("integer")},interval=0.1') as (process, log):
    time.sleep(4)
    assert process.poll() is None, log.read_text()
    ioc.put("integer", 12) # needs 1.1 s
    assert process.wait(timeout=10) == 1, log.read_text()
  assert "too short for the averaging requested" in log.read_text()


@control_programs
def test_control_law_waits_longer_than_five_seconds(ioc, tmp_path, program):
  """The run control record was pinged during the wait, although none was given."""
  ioc.reset(10)
  ioc.put("double", 1)
  start = time.monotonic()
  result = ioc.run(program, _matrix(ioc, tmp_path), tmp_path / "output.sdds", "-gain=1", "-steps=2", "-interval=7",
                   check=False, timeout=40)
  assert result.returncode == 0, _text(result)
  assert time.monotonic() - start > 6.9
  assert ioc.value("move") == 8
  assert "runcontrol" not in _text(result)


# --- sddsoptimize: knobs in the restart file ----------------------------------------------------

def _optimize(ioc, tmp_path, variables, restart, *options):
  """Look for the value 3 of move, with a knob that moves it."""
  measurement = _sdds(tmp_path / "measurement.sdds", [("ControlName", "string"), ("ReadbackName", "string"),
                                                      ("ReadbackUnits", "string"), ("DesiredValue", "double")],
                      [((1e-9, 1, 0.01), [(ioc.pv("move"), "move", "", 3.0)])],
                      [("Tolerance", "double"), ("NumberToAverage", "long"), ("PauseBetweenReadings", "double")])
  knob = _sdds(tmp_path / "knob.sdds", [("ControlName", "string"), ("Weight", "double")],
               [(("KNOB", 0.5), [(ioc.pv("move"), 1.0)])], [("ControlName", "string"), ("Gain", "double")])
  ioc.run("sddsoptimize", f"-varFile={variables}", f"-measFile={measurement}", f"-knobFiles={knob}",
          f"-restartFile={restart}", "-simplex=restarts=2,cycles=2,evaluations=60", *options, timeout=60)


def _variables(ioc, tmp_path, knob_value=0.0, limit_type="double"):
  """A knob and a PV that has no effect."""
  columns = [("ControlName", "string"), ("LowerLimit", limit_type), ("UpperLimit", limit_type), ("InitialChange", "double"),
             ("InitialValue", "double")]
  number = int if limit_type == "long" else float
  return _sdds(tmp_path / "variables.sdds", columns,
               [((0.02,), [("KNOB", number(-4), number(20), 1.0, knob_value), (ioc.pv("other"), number(-1), number(9), 0.5, 1.0)])],
               [("PauseAfterChange", "double")])


@pytest.mark.parametrize("limit_type", ["double", "long"])
def test_restarted_knob_starts_at_the_present_values(ioc, tmp_path, limit_type):
  """The best knob value was applied a second time, on top of the PVs that already had it."""
  first, second = tmp_path / "first.sdds", tmp_path / "second.sdds"
  ioc.reset(0)
  _optimize(ioc, tmp_path, _variables(ioc, tmp_path, limit_type=limit_type), first)
  best = ioc.value("move")
  assert best == pytest.approx(3, abs=0.6)
  knob, other = _table(first, "InitialValue,LowerLimit,UpperLimit")
  assert knob[0] == pytest.approx(0, abs=1e-9)
  # At 6, a knob with limits of -4 and 20 may still move by -10 to 14.
  lower, upper = -4 - 2 * best, 20 - 2 * best
  if limit_type == "long":
    # rounded towards the present value
    lower, upper = math.ceil(lower - 1e-6), math.floor(upper + 1e-6)
  assert knob[1:] == pytest.approx((lower, upper), abs=1e-6)
  assert other[0] == pytest.approx(ioc.value("other"), abs=1e-9)
  assert other[1:] == (-1, 9)

  ioc.reset(best)
  ioc.put("other", other[0])
  _optimize(ioc, tmp_path, first, second)
  lowest, highest = _range(ioc)
  # The first step of the knob changes the PV by 0.5.
  assert best - 1.1 < lowest and highest < best + 1.1, "the knob did not start at the present value"
  assert ioc.value("move") == pytest.approx(3, abs=0.6)


def test_restart_file_of_a_dry_run_keeps_the_knob_value(ioc, tmp_path):
  """Nothing was moved, so the value is still relative to the present values."""
  ioc.reset(0)
  restart = tmp_path / "restart.sdds"
  _optimize(ioc, tmp_path, _variables(ioc, tmp_path, knob_value=2.0), restart, "-dryRun")
  assert _range(ioc) == (0, 0)
  knob, _ = _table(restart, "InitialValue,LowerLimit,UpperLimit")
  assert knob[0] != 0
  assert knob[1:] == (-4, 20)


# --- toggle -------------------------------------------------------------------------------------

@pytest.mark.parametrize("final,expected", [("original", 5), ("first", 1), ("second", 2)])
def test_toggle_ends_with_the_final_set(ioc, final, expected):
  """The original values were always put back on exit."""
  ioc.run("toggle", f'-controlName={ioc.pv("move")},1,2', "-interval=0.3", f"-finalSet={final}")
  time.sleep(0.1)
  assert ioc.value("move") == expected


@pytest.mark.parametrize("final", ["original", "second"])
def test_toggle_that_is_stopped_puts_the_values_back(ioc, tmp_path, final):
  log = tmp_path / "toggle.log"
  command = _command_arguments([str(_executable("toggle")), f'-controlName={ioc.pv("move")},1,2', "-prompt", f"-finalSet={final}"])
  with log.open("w") as stream:
    with subprocess.Popen(command, env=ioc.env, stdin=subprocess.PIPE, stdout=stream, stderr=subprocess.STDOUT, text=True) as process:
      try:
        for value in (1, 2):
          process.stdin.write("\n")
          process.stdin.flush()
          _eventually(lambda: ioc.value("move") == value or process.poll() is not None, log)
          if value == 1:
            process.stdin.write("q\n")
            process.stdin.flush()
            break
        assert process.wait(timeout=10) == 1, log.read_text()
      finally:
        if process.poll() is None:
          process.kill()
  time.sleep(0.1)
  assert ioc.value("lowest") == 1, "the first set was not sent"
  assert ioc.value("highest") == 5
  assert ioc.value("move") == 5


@posix_only
@pytest.mark.parametrize("final", ["first", "second"])
@pytest.mark.parametrize("intervals,interrupted", [("5", 1), ("0.2,5", 2)], ids=["first interval", "last interval"])
def test_toggle_that_is_interrupted_puts_the_values_back(ioc, tmp_path, intervals, interrupted, final):
  """In the last interval, the final set was sent instead."""
  with _running(ioc, tmp_path, "toggle", f'-controlName={ioc.pv("move")},1,2', f"-interval={intervals}", f"-finalSet={final}") as (process, log):
    _eventually(lambda: ioc.value("move") == interrupted, log)
    process.send_signal(signal.SIGINT)
    assert process.wait(timeout=10) == 1, log.read_text()
  assert ioc.value("move") == 5


@pytest.mark.parametrize("name,first,second", [
  ("text", "On", "Off"), ("text", "Mode 2", "Mode 3"), ("text", "007", "1e3"), ("text", "x" * 39, "2"), ("enum", "ON", "AUTO"),
], ids=["words", "with a number", "digits", "longest", "state labels"])
def test_toggle_sends_text(ioc, tmp_path, name, first, second):
  original = "start" if name == "text" else "OFF"
  ioc.put(name, original)
  seen = []
  with _running(ioc, tmp_path, "toggle", f"-controlName={ioc.pv(name)},{first},{second}", "-interval=3", "-finalSet=original") as (process, log):
    while process.poll() is None:
      value = ioc.get(name, "ca", "-noQuotes")
      if not seen or seen[-1] != value:
        seen.append(value)
    assert process.returncode == 0, log.read_text()
  if seen[0] == original:
    seen.pop(0)
  assert seen[:2] == [first, second]
  assert ioc.get(name, "ca", "-noQuotes") == original


def test_toggle_still_sends_state_numbers(ioc):
  ioc.put("enum", "OFF")
  ioc.run("toggle", f'-controlName={ioc.pv("enum")},1,2', "-interval=0.3", "-finalSet=second")
  assert ioc.get("enum") == "AUTO"


@pytest.mark.parametrize("name,value", [("move", "5 mm"), ("move", "fast"), ("move", "nan"), ("text", "y" * 40)],
                         ids=["unit", "word", "not a number", "too long"])
def test_toggle_refuses_values_that_it_cannot_send(ioc, name, value):
  ioc.put("text", "start")
  result = ioc.run("toggle", f"-controlName={ioc.pv(name)},{value},2", "-interval=0.3", check=False)
  assert result.returncode == 1, _text(result)
  assert ioc.pv(name) in _text(result)
  assert _range(ioc) == (5, 5)
  assert ioc.get("text") == "start"


def _snapshot(path, rows):
  return _sdds(path, [("ControlName", "string"), ("ValueString", "string")], [((), rows)])


def test_toggle_with_snapshots_of_text(ioc, tmp_path):
  """With one snapshot, the second set holds the original values."""
  ioc.put("text", "start")
  snapshot = _snapshot(tmp_path / "one.snp", [(ioc.pv("text"), "Mode 2"), (ioc.pv("move"), " 1.5e0 ")])
  ioc.run("toggle", snapshot, "-interval=0.3", "-finalSet=first")
  assert ioc.get("text", "ca", "-noQuotes") == "Mode 2"
  assert ioc.value("move") == 1.5
  ioc.put("text", "start")
  ioc.reset(5)
  ioc.run("toggle", snapshot, "-interval=0.3", "-finalSet=second")
  assert ioc.get("text", "ca", "-noQuotes") == "start"
  assert ioc.value("move") == 5


def test_toggle_takes_the_original_value_of_the_right_pv(ioc, tmp_path):
  """The snapshots have different lengths, and -controlName gives no second value."""
  ioc.put("double", 33)
  ioc.put("integer", 77)
  first = _snapshot(tmp_path / "one.snp", [(ioc.pv("double"), "1"), (ioc.pv("integer"), "2")])
  second = _snapshot(tmp_path / "two.snp", [(ioc.pv("double"), "3")])
  ioc.run("toggle", first, second, f'-controlName={ioc.pv("move")},1', "-interval=0.3")
  assert _range(ioc) == (1, 5)


# --- sddsexperiment and sddsvexperiment ---------------------------------------------------------

def test_substeps_stay_in_the_scanned_range(ioc, tmp_path):
  """The scan from 0 to 10 started at -4."""
  ioc.reset(0)
  files = _experiment("sddsvexperiment", ioc, tmp_path, "index_limit=3, initial_value=0, final_value=10, substeps=5, substep_pause=0.1",
                      "ramp_steps=21, ramp_pause=0.02")
  ioc.run("sddsvexperiment", *files, "-pendIOtime=3")
  assert _range(ioc) == (0, 10)
  assert ioc.value("largest") == pytest.approx(1), "the substeps were not used"
  assert ioc.value("move") == 0


@pytest.mark.parametrize("program", ["sddsexperiment", "sddsvexperiment"])
def test_substeps_of_a_repeated_scan(ioc, tmp_path, program):
  """A second variable repeats the scan. Each time, the first value is reached in one step."""
  ioc.reset(20)
  name, label = ("control_name", "column_name") if program == "sddsexperiment" else ("PV_name", "parameter_name")
  files = _experiment(program, ioc, tmp_path, "index_limit=2, initial_value=20, final_value=30, substeps=4, substep_pause=0.1 &end\n"
                      f'&variable {name}="{ioc.pv("double")}", {label}="W", index_number=1, index_limit=2, initial_value=1, final_value=2')
  ioc.run(program, *files, "-pendIOtime=3")
  assert _range(ioc) == (20, 30)


@pytest.mark.parametrize("program", ["sddsexperiment", "sddsvexperiment"])
@pytest.mark.parametrize("steps", [0, 1, 2, 7, 11, 23])
def test_ramp_ends_at_the_target(ioc, tmp_path, program, steps):
  """The last step was a sum of rounded steps: 5.2999999999999945 instead of 5.3."""
  ioc.reset(5.3)
  files = _experiment(program, ioc, tmp_path, "index_limit=2, initial_value=0.1, final_value=12.7", f"ramp_steps={steps}, ramp_pause=0.02")
  ioc.run(program, *files, "-pendIOtime=3")
  assert float(ioc.get("move", "ca", "-floatFormat=%.17g")) == 5.3
  assert ioc.value("highest") == 12.7


@pytest.mark.parametrize("steps", [10, 11])
def test_ramp_of_an_integer_ends_at_the_target(ioc, tmp_path, steps):
  """0.9999999999999999 became 0."""
  source, output = tmp_path / "run.exp", tmp_path / "output.sdds"
  source.write_text(
    f'&measurement control_name="{ioc.pv("constant")}", column_name="M", number_to_average=1 &end\n'
    f'&variable control_name="{ioc.pv("integer")}", column_name="V", index_number=0, index_limit=2, initial_value=1, final_value=0 &end\n'
    f"&execute ramp_steps={steps}, ramp_pause=0.02 &end\n")
  ioc.put("integer", 1)
  ioc.run("sddsexperiment", source, output, "-pendIOtime=3")
  assert int(ioc.get("integer")) == 1


# --- Channel Access puts of the programs that use pvaSDDS.cc ------------------------------------

@pytest.mark.parametrize("provider", ["ca", "pva"])
def test_refused_put_is_reported(ioc, provider):
  result = ioc.run("cavput", f'-list={ioc.pv("locked")}=5,{ioc.pv("other")}=6', f"-provider={provider}", "-pendIoTime=3", check=False)
  assert result.returncode == 1, _text(result)
  assert ioc.pv("locked") in _text(result)
  assert ioc.pv("other") not in _text(result)
  assert ioc.value("locked") == 1
  assert ioc.value("other") == 6, "the other PV was not set"


def test_put_to_a_slow_record_still_succeeds(ioc):
  """The value arrives at once. The program must not wait until the record is done."""
  for value in (7.25, 8.5):
    start = time.monotonic()
    result = ioc.run("cavput", f'-list={ioc.pv("slow")}={value}', "-pendIoTime=1")
    assert time.monotonic() - start < 3, _text(result)
    assert ioc.value("slow") == value


@pytest.mark.parametrize("value", ["2", "3"])
def test_put_to_a_busy_record_is_not_lost(ioc, value):
  """The IOC holds back puts with completion until the record is done with the one before."""
  ioc.run("cavput", f'-list={ioc.pv("busy.A")}=1', "-pendIoTime=1")
  ioc.run("cavput", f'-list={ioc.pv("busy.A")}={value}', "-pendIoTime=1")
  assert ioc.value("busy.A") == float(value)
  time.sleep(9)
  assert ioc.value("busy.A") == float(value)
  assert ioc.value("busy") == float(value)


def test_ramp_of_a_slow_record(ioc):
  ioc.put("slow", 0)
  start = time.monotonic()
  ioc.run("cavput", f'-list={ioc.pv("slow")}=10', "-ramp=steps=10,pause=0.1", "-pendIoTime=1", timeout=30)
  assert time.monotonic() - start < 6
  assert ioc.value("slow") == 10


@posix_only
def test_put_without_an_answer_is_reported(ioc, tmp_path):
  """The IOC stops answering in the middle of a ramp."""
  with _running(ioc, tmp_path, "cavput", f'-list={ioc.pv("move")}=10', "-ramp=steps=50,pause=0.1", "-pendIoTime=2") as (process, log):
    time.sleep(1.5)
    with _hung(ioc):
      _eventually(lambda: "no answer" in log.read_text(), log, timeout=10)
    # The end of the program waits for the CA library, which gives up after 30 s.
    assert process.wait(timeout=60) == 1


def test_control_law_stops_when_the_actuator_refuses(ioc, tmp_path):
  """As sddscontrollaw does. It kept running, with corrections that never arrived."""
  ioc.put("double", 1)
  for program in ("sddscontrollaw", "sddspvacontrollaw"):
    result = ioc.run(program, _matrix(ioc, tmp_path, "locked"), tmp_path / f"{program}.sdds", "-gain=1", "-steps=4",
                     "-interval=0.5", check=False, timeout=30)
    assert result.returncode == 1, f"{program}: {_text(result)}"
    assert ioc.pv("locked") in _text(result)


def _restore_file(ioc, tmp_path):
  return _sdds(tmp_path / "restore.snp", [("ControlName", "string"), ("IndirectName", "string"), ("ValueString", "string"),
                                          ("CAError", "character")],
               [(("Absolute",), [(ioc.pv("locked"), "-", "5", "n"), (ioc.pv("other"), "-", "6", "n")])],
               [("SnapType", "string")])


def test_restore_reports_the_refused_pv(ioc, tmp_path):
  log = tmp_path / "restore.log"
  ioc.put("other", 0)
  result = ioc.run("sddspvasaverestore", _restore_file(ioc, tmp_path), "-restore", f"-logFile={log}", "-pendIOTime=3", check=False)
  assert result.returncode == 1, _text(result)
  assert ioc.pv("locked") in _text(result)
  assert ioc.pv("locked") in log.read_text()
  assert ioc.value("other") == 6, "the other PV was not restored"


@posix_only
def test_restore_daemon_survives_a_refused_pv(ioc, tmp_path):
  arguments = [_restore_file(ioc, tmp_path), "-restore", "-daemon", f'-triggerPV={ioc.pv("integer")},ca', "-interval=0.1", "-pendIOTime=3"]
  ioc.put("integer", 0)
  with _running(ioc, tmp_path, "sddspvasaverestore", *arguments) as (process, log):
    for _ in range(2):
      ioc.put("other", 0)
      ioc.put("integer", 1)
      _eventually(lambda: ioc.value("other") == 6, log)
      _eventually(lambda: ioc.value("integer") == 0, log)
    assert process.poll() is None, log.read_text()
