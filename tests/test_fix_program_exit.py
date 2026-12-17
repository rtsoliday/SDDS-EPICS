"""Programs must end once their work is done, and must not leave trial values on the PVs if they fail.

The first part reads and writes waveforms that are empty, which made Channel Access clients
hang at the end. The second part runs a command after each correction of a control law. The
third part ends sddsoptimize by errors. The PV "move" is followed by the IOC, so that a test
sees every value that was written (see test_hardware_moves.py).
"""

from __future__ import annotations

import os
from pathlib import Path
import shlex
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

from conftest import _command_arguments, _executable, _invoke
from test_fix_final_values import ioc, server
from test_fix_setpoints import _matrix, control_programs
from test_fix_unsafe_values import _eventually, _sdds, run_control
from test_rampload import _isolated_ca_environment
from test_release_workflows import _running

# Programs that hang are stopped after this time.
LIMIT = 20


# --- Empty waveforms ----------------------------------------------------------------------------

@pytest.mark.parametrize("native", ["CHAR", "SHORT", "LONG", "FLOAT", "DOUBLE", "STRING"])
@pytest.mark.parametrize("provider", ["ca", "pva"])
def test_program_ends_after_an_empty_waveform(ioc, native, provider):
  """The program read the NELM field and never let go of it, so it hung after its work was done."""
  if provider == "ca":
    # The waveform has no elements until something is written.
    ioc.stop()
    ioc.start()
  name = "wave" + native
  ioc.run("cavget", f"-list={ioc.pv(name)}", f"-provider={provider}", "-pendIoTime=3", timeout=LIMIT)
  ioc.run("cavput", f"-list={ioc.pv(name)}=7", f"-provider={provider}", "-pendIoTime=3", timeout=LIMIT)
  # The text of a STRING element is quoted.
  assert ioc.get(name, "ca").replace('"', "").split(",")[:2] == ["1", "7"]


def test_several_empty_waveforms_with_one_program(ioc):
  ioc.stop()
  ioc.start()
  names = [ioc.pv(name) for name in ("waveLONG", "waveFLOAT", "waveLONG", "double", "waveDOUBLE")]
  result = ioc.run("cavget", f"-list={','.join(names)}", "-pendIoTime=3", timeout=LIMIT)
  assert len(result.stdout.splitlines()) == len(names), result.stdout


SNAPSHOT = [("ControlName", "string"), ("IndirectName", "string"), ("ValueString", "string"), ("CAError", "character")]


def test_restore_of_a_scalar_to_an_empty_waveform_ends(ioc, tmp_path):
  """A single value is refused because the waveform has room for 16."""
  ioc.stop()
  ioc.start()
  snapshot = _sdds(tmp_path / "snapshot.sdds", SNAPSHOT, [(("Absolute",), [(ioc.pv("waveDOUBLE"), "-", "1.5", "n")])],
                   [("SnapType", "string")])
  result = ioc.run("sddspvasaverestore", snapshot, "-restore", "-pendIOTime=3", check=False, timeout=LIMIT)
  assert result.returncode == 1 and "not restored" in result.stderr


# --- Control laws with -postChangeExecution -----------------------------------------------------

def _corrections(ioc, tmp_path, monkeypatch, program, message):
  """Four corrections by -1. The command notes each run, and writes the message to its standard error output."""
  script, notes = tmp_path / "command.py", tmp_path / "notes.txt"
  script.write_text(f"import sys\nopen({str(notes)!r}, 'a').write('x')\nsys.stderr.write({message!r})\n")
  monkeypatch.chdir(tmp_path)
  ioc.reset(50)
  ioc.put("double", 1)
  result = ioc.run(program, _matrix(ioc, tmp_path, [ioc.pv("move")]), tmp_path / "output.sdds", "-gain=1", "-steps=4",
                   "-interval=0.1", f"-postChangeExecution={sys.executable} {script}", check=False, timeout=40)
  assert not list(tmp_path.glob("tmp*")), "a temporary file was left"
  return result, len(notes.read_text())


@control_programs
@pytest.mark.parametrize("message", ["", "a remark", "a remark\n" * 500], ids=["none", "short", "long"])
def test_control_law_goes_on_after_the_command(ioc, tmp_path, monkeypatch, program, message):
  """On Windows, the program crashed if the command had a message."""
  result, runs = _corrections(ioc, tmp_path, monkeypatch, program, message)
  assert result.returncode == 0, result.stdout + result.stderr
  assert runs == 4
  assert ioc.value("move") == pytest.approx(46)


@control_programs
def test_control_law_ends_after_an_error_of_the_command(ioc, tmp_path, monkeypatch, program):
  result, runs = _corrections(ioc, tmp_path, monkeypatch, program, "an error")
  assert result.returncode == 1 and "an error" in result.stderr, result.stdout + result.stderr
  assert runs == 1
  assert ioc.value("move") == pytest.approx(49)


# --- sddsoptimize -------------------------------------------------------------------------------

def _variables(tmp_path, name, start, change, limits=(-100.0, 100.0)):
  return _sdds(tmp_path / "variables.sdds", [("ControlName", "string"), ("LowerLimit", "double"), ("UpperLimit", "double"),
                                             ("InitialChange", "double"), ("InitialValue", "double")],
               [((0.02,), [(name, *limits, change, start)])], [("PauseAfterChange", "double")]).as_posix()


def _measurement(tmp_path, pv, target, averages=1, interval=0.01):
  return _sdds(tmp_path / "measurement.sdds", [("ControlName", "string"), ("ReadbackName", "string"),
                                               ("ReadbackUnits", "string"), ("DesiredValue", "double")],
               [((1e-9, averages, interval), [(pv, "signal", "", target)])],
               [("Tolerance", "double"), ("NumberToAverage", "long"), ("PauseBetweenReadings", "double")]).as_posix()


def _tests(tmp_path, pv, maximum, limit=1):
  """The run stops if the PV is above maximum."""
  path = _sdds(tmp_path / "tests.sdds", [("ControlName", "string"), ("MinimumValue", "double"), ("MaximumValue", "double")],
               [((), [(pv, -1000.0, maximum)])])
  return f"-testValues=file={path.as_posix()},limit={limit}"


SIMPLEX = "-simplex=restarts=1,cycles=1,evaluations=40"


def _optimizer_script(*args):
  helper = Path(__file__).with_name("optimizer_script.py")
  command = _command_arguments([sys.executable, str(helper), *args])
  return subprocess.list2cmdline(command) if os.name == "nt" else shlex.join(command)


@pytest.mark.parametrize("message,stream,status,diagnostic", [
  pytest.param("Error setting pv values\n", "stderr", 0, True, id="par-setter"),
  pytest.param("progress\n \tErRoR: failed\n", "stderr", 0, True, id="later-indented-line"),
  pytest.param("error (cavput): connection failed\n", "stderr", 0, True, id="lowercase"),
  pytest.param("ERROR", "stderr", 0, True, id="no-final-newline"),
  pytest.param("0 errors\nno error reported\n", "stderr", 0, False, id="summary"),
  pytest.param("ErrorCount = 0\nerror_code=0\nerror2\n", "stderr", 0, False, id="identifiers"),
  pytest.param("x" * 1023 + "error: mid-line\n", "stderr", 0, False, id="long-line"),
  pytest.param(" " * 1021 + "error: failed\n", "stderr", 0, True, id="split-word"),
  pytest.param("0 errors\n", "stderr", 2, False, id="failed-exit"),
  pytest.param("Error: on stdout\n", "stdout", 0, os.name != "nt", id="stdout"),
])
def test_optimizer_setter_diagnostics(tmp_path, message, stream, status, diagnostic):
  """A setter can fail by exit status or by starting a line with the word error."""
  report = tmp_path / "message.txt"
  report.write_text(message)
  setter = _optimizer_script("report", str(report), stream, str(status))
  result = _invoke([str(_executable("sddsoptimize")), f"-varFile={_variables(tmp_path, 'KNOB', 5, 1)}",
                    f"-varScript={setter}", f"-measScript={_optimizer_script()}",
                    "-1dscan=evaluations=15,cycles=1,divisions=2", "-target=1", "-tolerance=1e-6"],
                   _isolated_ca_environment(), timeout=LIMIT)
  assert result.returncode == int(diagnostic or status != 0), result.stdout + result.stderr
  assert ("error message from varScript" in result.stderr) == diagnostic, result.stderr
  assert ("varScript did not exit successfully" in result.stderr) == (status != 0), result.stderr


def test_optimizer_returns_to_the_best_values_if_tests_fail(ioc, tmp_path):
  """The best value is 20, but above 12 the tests fail."""
  ioc.reset(5)
  result = ioc.run("sddsoptimize", f"-varFile={_variables(tmp_path, ioc.pv('move'), 5.0, 2.0)}",
                   f"-measFile={_measurement(tmp_path, ioc.pv('move'), 20.0)}", _tests(tmp_path, ioc.pv("highest"), 12.0),
                   SIMPLEX, check=False, timeout=90)
  time.sleep(0.1)
  assert result.returncode == 1 and "Tests failed" in result.stderr, result.stdout + result.stderr
  assert ioc.value("highest") > 12
  assert 5 < ioc.value("move") <= 12, "not the best of the values that passed the tests"


def test_optimizer_returns_to_the_original_values_if_nothing_was_measured(ioc, tmp_path):
  """The first value of the file, 10, fails the tests."""
  ioc.reset(5)
  result = ioc.run("sddsoptimize", f"-varFile={_variables(tmp_path, ioc.pv('move'), 10.0, 2.0)}",
                   f"-measFile={_measurement(tmp_path, ioc.pv('move'), 20.0)}", _tests(tmp_path, ioc.pv("highest"), 8.0),
                   SIMPLEX, check=False, timeout=60)
  time.sleep(0.1)
  assert result.returncode == 1, result.stdout + result.stderr
  assert ioc.value("highest") == 10
  assert ioc.value("move") == 5


@pytest.mark.parametrize("step", [None, 2.0])
def test_optimizer_returns_knobs_in_steps(ioc, tmp_path, step):
  ioc.reset(1)
  parameters, values = [("ControlName", "string"), ("Gain", "double")], ("KNOB", 0.5)
  if step:
    parameters += [("StepSize", "double"), ("WaitTime", "double")]
    values += (step, 0.05)
  knob = _sdds(tmp_path / "knob.sdds", [("ControlName", "string"), ("Weight", "double")],
               [(values, [(ioc.pv("move"), 1.0), (ioc.pv("other"), -2.0)])], parameters)
  result = ioc.run("sddsoptimize", f"-varFile={_variables(tmp_path, 'KNOB', 16.0, 2.0)}", f"-knobFiles={knob}",
                   f"-measFile={_measurement(tmp_path, ioc.pv('move'), 20.0)}", _tests(tmp_path, ioc.pv("highest"), 8.0),
                   SIMPLEX, check=False, timeout=60)
  time.sleep(0.1)
  assert result.returncode == 1, result.stdout + result.stderr
  assert ioc.value("highest") == pytest.approx(9)
  assert ioc.value("move") == pytest.approx(1, abs=1e-9)
  assert ioc.value("other") == pytest.approx(1, abs=1e-9)
  if step:
    assert ioc.value("largest") <= 0.5 * step + 1e-6, "a step was larger than StepSize"


def test_optimizer_returns_to_the_best_values_if_a_reading_fails(ioc, soft_ioc, tmp_path):
  """The server of the measurement stops. The signal is constant, so the first value, 5, is the best."""
  address = "EPICS_CA_ADDR_LIST"
  both = SimpleNamespace(env=dict(ioc.env, **{address: f"{soft_ioc.environment[address]} {ioc.env[address]}"}))
  soft_ioc.put("double", "5")
  arguments = [f"-varFile={_variables(tmp_path, soft_ioc.pv('double'), 5.0, 2.0)}", SIMPLEX, "-pendIOtime=2",
               f"-measFile={_measurement(tmp_path, ioc.pv('constant'), 0.0, 5, 0.1)}"]
  try:
    with _running(both, tmp_path, "sddsoptimize", *arguments) as (process, log):
      _eventually(lambda: float(soft_ioc.get("double")) != 5 or process.poll() is not None, log)
      assert process.poll() is None, log.read_text()
      ioc.stop()
      assert process.wait(timeout=LIMIT) == 1, log.read_text()
  finally:
    ioc.ensure_running()
  assert float(soft_ioc.get("double")) == 5, log.read_text()


def test_optimizer_returns_to_the_best_values_if_run_control_aborts(ioc, run_control, tmp_path):
  address = "EPICS_CA_ADDR_LIST"
  both = SimpleNamespace(env=dict(ioc.env, **{address: f"{ioc.env[address]} {run_control.address}"}))
  ioc.reset(5)
  arguments = [f"-varFile={_variables(tmp_path, ioc.pv('move'), 5.0, 2.0)}", "-simplex=restarts=1,cycles=1,evaluations=500",
               f"-measFile={_measurement(tmp_path, ioc.pv('constant'), 0.0)}", _tests(tmp_path, ioc.pv("constant"), 100.0),
               f"-runControlPV=string={run_control.name},pingTimeout=20,pingInterval=0.2",
               "-runControlDescription=string=optimize"]
  with _running(both, tmp_path, "sddsoptimize", *arguments) as (process, log):
    _eventually(lambda: ioc.value("move") != 5 or process.poll() is not None, log)
    run_control._client("cavput", f"-list={run_control.name}.ABRT=1", "-pendIoTime=2")
    assert process.wait(timeout=LIMIT) == 1, log.read_text()
  assert "aborted" in log.read_text()
  assert ioc.value("move") == 5, log.read_text()
  assert float(run_control.get("SEM")) == 1, "the run control record was not released"


def _script(ioc, tmp_path):
  """A varScript for the PV move. It notes each value in a file."""
  notes = tmp_path / "set.txt"
  setter = _optimizer_script("move", str(notes), str(_executable("cavput")), ioc.pv("move"))
  return f"-varScript={setter}", notes


def test_optimizer_returns_values_with_the_script(ioc, tmp_path):
  ioc.reset(5)
  option, notes = _script(ioc, tmp_path)
  result = ioc.run("sddsoptimize", f"-varFile={_variables(tmp_path, 'KNOB', 5.0, 2.0)}", option,
                   f"-measFile={_measurement(tmp_path, ioc.pv('move'), 20.0)}", _tests(tmp_path, ioc.pv("highest"), 10.0),
                   SIMPLEX, check=False, timeout=90)
  assert result.returncode == 1 and "Tests failed" in result.stderr, result.stdout + result.stderr
  values = [float(line) for line in notes.read_text().split()]
  assert max(values) > 10
  assert 5 < values[-1] <= 10
  assert ioc.value("move") == pytest.approx(values[-1])


@pytest.mark.skipif(not Path("/usr/bin/false").is_file(), reason="requires the system false command")
def test_scan_rejects_silent_setter_failure(ioc, tmp_path):
  ioc.reset(5)
  result = ioc.run("sddsoptimize", f"-varFile={_variables(tmp_path, 'KNOB', 5.0, 1.5)}", "-varScript=/usr/bin/false",
                   f"-measFile={_measurement(tmp_path, ioc.pv('move'), 7.2)}", "-1dscan=evaluations=15,cycles=1,divisions=2",
                   check=False)
  assert result.returncode == 1 and "varScript" in result.stderr
  assert ioc.value("move") == 5


def test_scan_with_a_script_ends_at_the_best_value(ioc, tmp_path):
  """The last value of the scan was left."""
  ioc.reset(5)
  option, notes = _script(ioc, tmp_path)
  result = ioc.run("sddsoptimize", f"-varFile={_variables(tmp_path, 'KNOB', 5.0, 1.5)}", option,
                   f"-measFile={_measurement(tmp_path, ioc.pv('move'), 7.2)}", "-1dscan=evaluations=15,cycles=1,divisions=2",
                   check=False, timeout=90)
  assert result.returncode == 0, result.stdout + result.stderr
  values = [float(line) for line in notes.read_text().split()]
  assert abs(values[-1] - 7.2) == pytest.approx(min(abs(value - 7.2) for value in values)), values


def test_optimizer_that_ends_well_stays_at_the_best_value(ioc, tmp_path):
  ioc.reset(5)
  result = ioc.run("sddsoptimize", f"-varFile={_variables(tmp_path, ioc.pv('move'), 5.0, 2.0)}",
                   f"-measFile={_measurement(tmp_path, ioc.pv('move'), 20.0)}", SIMPLEX, check=False, timeout=60)
  assert result.returncode == 0, result.stdout + result.stderr
  assert ioc.value("move") == pytest.approx(20, abs=1.5)
  assert "original" not in result.stderr and "best" not in result.stderr


@pytest.mark.skipif(os.name == "nt", reason="POSIX signal delivery")
def test_second_signal_returns_to_the_best_values(ioc, tmp_path):
  """The first signal lets the optimizer end by itself, the second one ends it at once."""
  import signal
  ioc.reset(5)
  arguments = [f"-varFile={_variables(tmp_path, ioc.pv('move'), 5.0, 2.0)}", SIMPLEX,
               f"-measFile={_measurement(tmp_path, ioc.pv('constant'), 0.0)}",
               _tests(tmp_path, ioc.pv("highest"), 5.5, limit=1000)]
  with _running(ioc, tmp_path, "sddsoptimize", *arguments) as (process, log):
    _eventually(lambda: ioc.value("highest") > 5.5, log)
    time.sleep(1.5)
    process.send_signal(signal.SIGINT)
    time.sleep(1)
    process.send_signal(signal.SIGINT)
    assert process.wait(timeout=LIMIT) == 1, log.read_text()
  assert ioc.value("move") == 5, log.read_text()
