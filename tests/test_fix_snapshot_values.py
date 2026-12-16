"""Saving and restoring snapshots must not put a wrong value into a file or a PV.

Covers duplicate rows, numbers with exponents, increments without a current value, IOCs
that hang or restart during a daemon's life, snapshots that change under a restore daemon,
waveforms of different types in one file, enum state numbers and rows that were not saved.
"""

from __future__ import annotations

from contextlib import contextmanager
import os
import signal

import pytest

from conftest import _executable, _invoke, _sdds_executable
from test_fix_unsafe_values import _eventually, _hung, _sdds, both, posix_only
from test_ioc_compatibility import ioc
from test_release_workflows import _running

programs = pytest.mark.parametrize("program", ["sddscasr", "sddspvasaverestore"])
layouts = pytest.mark.parametrize("onefile", [False, True], ids=["per-pv", "one-file"])
SNAPSHOT = [("ControlName", "string"), ("ValueString", "string"), ("IndirectName", "string"), ("CAError", "character")]


@pytest.fixture(autouse=True)
def running(ioc):
  ioc.ensure_running()


def _request(path, *pvs):
  return _sdds(path, [("ControlName", "string")], [((), [(pv,) for pv in pvs])])


def _snapshot(path, rows, marker=None):
  """Write rows of (PV, value) or (PV, value, waveform name, CAError)."""
  rows = [(*row, *("-", "n")[len(row) - 2:]) for row in rows]
  return _sdds(path, SNAPSHOT, [(() if marker is None else (marker,), rows)],
               [] if marker is None else [("NumericalEnums", "short")])


def _read(path, what):
  """Return the columns or parameters of a file as rows of text."""
  result = _invoke([str(_sdds_executable("sdds2stream")), str(path), f"-{what}", "-delimiter=|"], dict(os.environ))
  assert result.returncode == 0, result.stderr
  return [tuple(field.strip() for field in line.rstrip("|").split("|")) for line in result.stdout.splitlines() if line.strip()]


def _saved(path):
  """Return {PV: (ValueString, CAError)}."""
  rows = _read(path, "columns=ControlName,ValueString,CAError")
  assert len({row[0] for row in rows}) == len(rows), rows
  return {row[0]: row[1:] for row in rows}


def _set_waveform(ioc, tmp_path, name, kind, values):
  path = _waveform(tmp_path / "set.sdds", ioc.pv(name), kind, values)
  ioc.run("sddswput", path, "-pendIOtime=3")


def _waveform(path, pv, kind, values):
  return _sdds(path, [("Waveform", kind)], [((pv,), [(value,) for value in values])], [("WaveformPV", "string")])


def _get_waveform(ioc, tmp_path, name):
  output = tmp_path / "readback.sdds"
  ioc.run("sddswget", f"-PVnames={ioc.pv(name)}", output, "-provider=pva")
  return [row[0] for row in _read(output, "columns=Waveform")]


def _number(ioc, name):
  return float(ioc.get(name, "ca", "-floatFormat=%.17g"))


@contextmanager
def _daemon(server, tmp_path, program, *arguments):
  """Run a daemon.  The yielded function starts a cycle and waits for its semaphore file."""
  done = tmp_path / "done"
  with _running(server, tmp_path, program, *arguments, "-daemon", "-interval=0.1", f"-semaphore={done}") as (process, log):
    def cycle(finishes=True):
      _eventually(lambda: done.exists() or process.poll() is not None, log)
      assert process.poll() is None, log.read_text()
      done.unlink()
      process.send_signal(signal.SIGUSR1)
      if finishes:
        _eventually(lambda: done.exists() or process.poll() is not None, log)
        assert process.poll() is None, log.read_text()
    _eventually(lambda: done.exists() or process.poll() is not None, log)
    assert process.poll() is None, log.read_text()
    yield process, log, cycle


# --- Duplicate rows ------------------------------------------------------------------------------

@programs
def test_unique_save_has_one_row_for_each_pv(ioc, tmp_path, program):
  output = tmp_path / "saved.sdds"
  ioc.put("double", 2)
  ioc.put("integer", 3)
  ioc.put("text", "keep")
  request = _request(tmp_path / "request.sdds", ioc.pv("double"), ioc.pv("double"), ioc.pv("integer"),
                     ioc.pv("double"), ioc.pv("text"))

  ioc.run(program, request, output, "-save", "-unique", "-pendIOtime=3")

  saved = _saved(output)
  assert list(saved) == [ioc.pv("double"), ioc.pv("integer"), ioc.pv("text")]
  assert float(saved[ioc.pv("double")][0]) == 2 and saved[ioc.pv("text")] == ("keep", "n")
  ioc.run(program, output, "-restore", "-pendIOtime=3")
  assert ioc.get("text") == "keep"


@posix_only
@programs
def test_unique_save_daemon_keeps_values_with_their_pvs(ioc, tmp_path, program):
  output = tmp_path / "saved.sdds"
  request = _request(tmp_path / "request.sdds", ioc.pv("double"), ioc.pv("double"), ioc.pv("integer"))
  with _daemon(ioc, tmp_path, program, request, output, "-save", "-unique", "-pendIOtime=3") as (_, _, cycle):
    ioc.put("double", 12)
    ioc.put("integer", 13)
    cycle()
    assert {pv: float(value) for pv, (value, _) in _saved(output).items()} == {ioc.pv("double"): 12, ioc.pv("integer"): 13}


# --- Numbers as text -----------------------------------------------------------------------------

@programs
@pytest.mark.parametrize("name,text,value", [
  ("int64", "1.234567000000000e+06", 1234567), ("int64", "-4.5e+03", -4500), ("int64", "1.2345e+03", 1234),
  ("int64", "1234567890123", 1234567890123), ("integer", "1.2e+06", 1200000), ("integer", "7.0", 7),
  ("double", "2.5e-03", 0.0025), ("double", "1.5e+300", 1.5e300),
  ("double", "1e19", 1e19), ("double", "1.2345678901234567e+30", 1.2345678901234567e30), ("double", "-12", -12),
])
def test_restore_uses_the_whole_number(ioc, tmp_path, program, name, text, value):
  ioc.put(name, 99)

  ioc.run(program, _snapshot(tmp_path / "in.sdds", [(ioc.pv(name), text)]), "-restore", "-pendIOtime=3")

  assert _number(ioc, name) == value


@pytest.mark.parametrize("name,text", [("integer", "1e19"), ("integer", "3.5e9"), ("integer", "5000000000"),
                                       ("integer", "1e999"), ("int64", "1e19")])
def test_restore_refuses_numbers_the_pv_cannot_hold(ioc, tmp_path, name, text):
  ioc.put(name, 99)
  snapshot = _snapshot(tmp_path / "in.sdds", [(ioc.pv(name), text)])
  result = ioc.run("sddscasr", snapshot, "-restore", "-pendIOtime=3", check=False)
  assert result.returncode == 1, result.stderr
  assert _number(ioc, name) == 99


@programs
def test_restore_returns_a_saved_wide_integer(ioc, tmp_path, program):
  output = tmp_path / "saved.sdds"
  ioc.put("int64", 1234567)
  ioc.run(program, _request(tmp_path / "request.sdds", ioc.pv("int64")), output, "-save", "-pendIOtime=3")
  ioc.put("int64", 0)
  ioc.run(program, output, "-restore", "-pendIOtime=3")
  assert _number(ioc, "int64") == 1234567


def _exact_integer(ioc):
  """A double readback would mask a one-unit difference above 2**53."""
  program = ioc.bin_dir / ("pvget.exe" if os.name == "nt" else "pvget")
  lines = ioc.run(program, "-M", "raw", ioc.pv("int64")).stdout.splitlines()
  return int(next(line.split()[2] for line in lines if line.strip().startswith("long value ")))


@pytest.mark.parametrize("provider", ["ca", "pva"])
@pytest.mark.parametrize("value", [2**53 + 1, 2**63 - 1, -(2**63)])
def test_cavput_preserves_exact_integer(ioc, provider, value):
  ioc.put("int64", 0)
  ioc.put("int64", value, provider)
  assert _exact_integer(ioc) == value
  result = ioc.run("cavput", f"-list={ioc.pv('int64')}={2**63}", f"-provider={provider}", check=False)
  assert result.returncode == 1 and _exact_integer(ioc) == value


@pytest.mark.parametrize("provider", ["ca", "pva"])
def test_cavput_integer_delta_precision(ioc, provider):
  def delta():
    return ioc.run("cavput", f"-list={ioc.pv('int64')}=1.5", f"-provider={provider}",
                   "-deltaMode=factor=2", check=False)

  ioc.put("int64", 4)
  assert delta().returncode == 0 and _exact_integer(ioc) == 7
  for initial in (2**53 - 2, 2**53 + 1):
    ioc.put("int64", initial)
    assert delta().returncode == 1 and _exact_integer(ioc) == initial


@pytest.mark.parametrize(("program", "native"), [("sddscasr", False), ("sddspvasaverestore", False),
                                                  ("sddspvasaverestore", True)])
def test_wide_exponent_and_round_trip_precision(ioc, tmp_path, program, native):
  wide, real = ioc.pv("int64"), ioc.pv("double")
  rows = [(wide, "9.007199254740993e15"), (real, "1.2345678901234567")]
  if native:
    columns = SNAPSHOT + [("Provider", "string"), ("ExpectNumeric", "character"),
                          ("ExpectFieldType", "string"), ("ExpectElements", "long")]
    snapshot = _sdds(tmp_path / "input.sdds", columns,
                     [((), [(pv, value, "-", "n", "pva", "y", "scalar", 1) for pv, value in rows])])
  else:
    snapshot = _snapshot(tmp_path / "input.sdds", rows)
  ioc.run(program, snapshot, "-restore", "-pendIOtime=3")
  assert _exact_integer(ioc) == 2**53 + 1
  output = tmp_path / "save.sdds"
  request = snapshot if native else _request(tmp_path / "req.sdds", wide, real)
  ioc.run(program, request, output, "-save", "-pendIOtime=3")
  saved = _saved(output)
  assert saved[wide] == (str(2**53 + 1), "n")
  assert float(saved[real][0]) == 1.2345678901234567
  ioc.put("int64", 0)
  ioc.put("double", 0)
  ioc.run(program, output, "-restore", "-pendIOtime=3")
  assert _exact_integer(ioc) == 2**53 + 1 and _number(ioc, "double") == 1.2345678901234567


def test_restore_leaves_text_that_looks_like_a_number(ioc, tmp_path):
  ioc.run("sddscasr", _snapshot(tmp_path / "in.sdds", [(ioc.pv("text"), "1.50e+06")]), "-restore", "-pendIOtime=3")
  assert ioc.get("text") == "1.50e+06"


def test_verify_accepts_numbers_with_exponents(ioc, tmp_path):
  snapshot = _snapshot(tmp_path / "in.sdds", [(ioc.pv("integer"), "1.2e+04"), (ioc.pv("double"), "2.5e+01"),
                                              (ioc.pv("text"), "word")])
  result = ioc.run("sddscasr", snapshot, "-restore=verify", "-pendIOtime=3")
  assert "did not accept" not in result.stderr, result.stderr


# --- Increments ----------------------------------------------------------------------------------

def test_add_writes_nothing_without_all_current_values(ioc, tmp_path):
  ioc.put("double", 10)
  # This PV connects, but its value cannot be read.
  snapshot = _snapshot(tmp_path / "in.sdds", [(ioc.pv("double"), "0.5"), (ioc.pv("secret"), "0.5")])

  result = ioc.run("sddscasr", snapshot, "-restore", "-add", "-pendIOtime=3", check=False)

  assert result.returncode == 1
  assert "nothing was restored" in result.stderr and ioc.pv("secret") in result.stderr, result.stderr
  assert float(ioc.get("double")) == 10


@posix_only
@pytest.mark.parametrize("program,mode,message", [
  ("sddscasr", "-restore=verify", "Can not read value of"),
  ("sddspvasaverestore", "-restore", "no answer from"),
])
def test_restore_daemon_reuses_channels_after_timeouts(soft_ioc, ioc, both, tmp_path, program, mode, message):
  """Late string and numeric replies must not reach the next cycle's buffers."""
  live = soft_ioc.pv("double")
  slow = [ioc.pv("double"), ioc.pv("text")]
  snapshot = _snapshot(tmp_path / "in.sdds", [(live, "5"), (slow[0], "7"), (slow[1], "ready")])
  with _daemon(both, tmp_path, program, snapshot, mode, "-pendIOtime=0.5") as (process, log, cycle):
    for attempt in range(1, 4):
      soft_ioc.put("double", "0")
      with _hung(ioc):
        cycle()
        assert float(soft_ioc.get("double")) == 5
        for pv in slow:
          assert log.read_text().count(f"{message} {pv}") == attempt, log.read_text()
        assert f"{message} {live}" not in log.read_text()
      ioc.put("double", 0)
      ioc.put("text", "waiting")
      cycle()
      assert _number(ioc, "double") == 7 and ioc.get("text") == "ready"
      assert log.read_text().count(message) == attempt * len(slow), log.read_text()
    assert process.poll() is None


@posix_only
def test_add_daemon_goes_on_after_a_missing_value(soft_ioc, ioc, both, tmp_path):
  snapshot = _snapshot(tmp_path / "in.sdds", [(soft_ioc.pv("double"), "0.5"), (ioc.pv("double"), "0.5")])
  soft_ioc.put("double", "100")
  ioc.put("double", 10)
  with _daemon(both, tmp_path, "sddscasr", snapshot, "-restore", "-add", "-pendIOtime=1") as (process, log, cycle):
    assert float(soft_ioc.get("double")) == 100.5
    soft_ioc.put("double", "200")
    with _hung(ioc):
      cycle(finishes=False)
      _eventually(lambda: "nothing was restored" in log.read_text(), log)
      assert float(soft_ioc.get("double")) == 200
    assert not (tmp_path / "done").exists()
    process.send_signal(signal.SIGUSR1)
    _eventually((tmp_path / "done").exists, log)
    assert float(soft_ioc.get("double")) == 200.5
    assert float(ioc.get("double")) == 11


def test_add_reports_a_pv_that_is_not_connected(ioc, tmp_path):
  ioc.put("double", 10)
  snapshot = _snapshot(tmp_path / "in.sdds", [(ioc.pv("absent"), "0.5"), (ioc.pv("double"), "0.5")])
  result = ioc.run("sddscasr", snapshot, "-restore", "-add", "-pendIOtime=1", check=False)
  assert result.returncode == 1 and result.stderr.count(f"no connection for {ioc.pv('absent')}") == 1, result.stderr
  assert float(ioc.get("double")) == 10.5


def test_add_leaves_text_and_waveforms_alone(ioc, tmp_path):
  if os.name == "nt":
    pytest.skip("per-PV snapshot filenames contain colons from the test IOC PV names")
  wave = ioc.pv("waveLONG")
  _waveform(tmp_path / f"wave.{wave}", wave, "long", [7, 8])
  _set_waveform(ioc, tmp_path, "waveLONG", "long", [1, 2])
  ioc.put("text", "two words")
  ioc.put("integer", 4)
  snapshot = _snapshot(tmp_path / "in.sdds", [(ioc.pv("text"), "other"), (wave, "WaveformPV", wave, "n"),
                                              (ioc.pv("integer"), "3"), (ioc.pv("double"), "word")])
  ioc.put("double", 6)

  result = ioc.run("sddscasr", snapshot, "-restore", "-add", f"-waveform=rootname={tmp_path / 'wave'}", "-pendIOtime=3")

  assert result.stderr.count("does not change") == 3, result.stderr
  assert ioc.get("text").strip('"') == "two words"
  assert _get_waveform(ioc, tmp_path, "waveLONG") == ["1", "2"]
  assert float(ioc.get("integer")) == 7 and float(ioc.get("double")) == 6


# --- Save daemon and IOCs that are lost ----------------------------------------------------------

@posix_only
@layouts
def test_save_daemon_saves_live_pvs_while_an_ioc_hangs(soft_ioc, ioc, both, tmp_path, onefile):
  output, wave = tmp_path / "saved.sdds", ioc.pv("waveLONG")
  waves = tmp_path / ("saved.sdds.waveform" if onefile else f"saved.sdds.{wave}")
  request = _request(tmp_path / "request.sdds", soft_ioc.pv("double"), ioc.pv("double"), ioc.pv("text"), wave,
                     soft_ioc.pv("text"))
  soft_ioc.put("double", "1")
  soft_ioc.put("text", "first")
  ioc.put("double", 10)
  ioc.put("text", "old")
  _set_waveform(ioc, tmp_path, "waveLONG", "long", [1, 2])
  options = ["-save", "-pendIOtime=1", *(["-waveform=onefile"] if onefile else [])]
  with _daemon(both, tmp_path, "sddscasr", request, output, *options) as (_, _, cycle):
    assert _saved(output)[ioc.pv("double")] == ("1.000000000000000e+01", "n")
    before = waves.read_bytes()
    soft_ioc.put("double", "2")
    soft_ioc.put("text", "second")
    with _hung(ioc):
      cycle()
      saved = _saved(output)
      assert float(saved[soft_ioc.pv("double")][0]) == 2 and saved[soft_ioc.pv("double")][1] == "n"
      assert saved[soft_ioc.pv("text")] == ("second", "n")
      for pv in (ioc.pv("double"), ioc.pv("text"), wave):
        assert saved[pv] == ("_NoValueAvailable_", "y")
      assert waves.read_bytes() == before
    ioc.put("double", 20)
    _set_waveform(ioc, tmp_path, "waveLONG", "long", [3, 4])
    cycle()
    saved = _saved(output)
    assert float(saved[ioc.pv("double")][0]) == 20 and saved[ioc.pv("text")] == ("old", "n") and saved[wave][1] == "n"
    assert [row[0] for row in _read(waves, "columns=Waveform")][:2] == ["3", "4"]


@posix_only
def test_save_daemon_outlives_an_unresponsive_ioc(soft_ioc, ioc, both, tmp_path):
  """Channel Access reports this as an exception, which used to end the program."""
  output = tmp_path / "saved.sdds"
  request = _request(tmp_path / "request.sdds", soft_ioc.pv("double"), ioc.pv("double"))
  both.env["EPICS_CA_CONN_TMO"] = "1"
  with _daemon(both, tmp_path, "sddscasr", request, output, "-save", "-pendIOtime=9") as (_, log, cycle):
    with _hung(ioc):
      soft_ioc.put("double", "7")
      cycle()
      assert "continuing" in log.read_text()
      saved = _saved(output)
      assert float(saved[soft_ioc.pv("double")][0]) == 7
      assert saved[ioc.pv("double")][1] == "y"


@posix_only
@programs
def test_save_daemon_reads_pvs_again_after_an_ioc_restart(soft_ioc, ioc, both, tmp_path, program):
  output, wave = tmp_path / "saved.sdds", ioc.pv("waveLONG")
  request = _request(tmp_path / "request.sdds", soft_ioc.pv("double"), ioc.pv("preset"), wave)
  _set_waveform(ioc, tmp_path, "waveLONG", "long", [1, 2])
  ioc.put("preset", 5)
  with _daemon(both, tmp_path, program, request, output, "-save", "-pendIOtime=2", "-verbose") as (_, log, cycle):
    before = (tmp_path / f"saved.sdds.{wave}").read_bytes()
    try:
      ioc.stop()
      _eventually(lambda: cycle() or _saved(output)[ioc.pv("preset")] == ("_NoConnection_", "y"), log)
      saved = _saved(output)
      assert saved[soft_ioc.pv("double")][1] == "n" and saved[wave] == ("_NoConnection_", "y")
      # The buffer of the last reading must not be written as if it were new.
      assert (tmp_path / f"saved.sdds.{wave}").read_bytes() == before
    finally:
      ioc.ensure_running()
    _set_waveform(ioc, tmp_path, "waveLONG", "long", [1, 2])
    _eventually(lambda: cycle() or _saved(output)[ioc.pv("preset")][1] == "n", log)
    assert float(_saved(output)[ioc.pv("preset")][0]) == 123


@posix_only
def test_save_daemon_finds_pvs_that_connect_late(soft_ioc, ioc, both, tmp_path):
  output, wave = tmp_path / "saved.sdds", ioc.pv("waveLONG")
  request = _request(tmp_path / "request.sdds", soft_ioc.pv("double"), ioc.pv("preset"), wave)
  try:
    ioc.stop()
    with _daemon(both, tmp_path, "sddscasr", request, output, "-save", "-pendIOtime=1") as (_, log, cycle):
      assert _saved(output)[ioc.pv("preset")] == ("_NoConnection_", "y")
      ioc.ensure_running()
      _set_waveform(ioc, tmp_path, "waveLONG", "long", [5, 6])
      _eventually(lambda: cycle() or _saved(output)[wave][1] == "n", log)
      assert float(_saved(output)[ioc.pv("preset")][0]) == 123
      assert [row[0] for row in _read(tmp_path / f"saved.sdds.{wave}", "columns=Waveform")][:2] == ["5", "6"]
  finally:
    ioc.ensure_running()


# --- Restore daemon and snapshots that change ----------------------------------------------------

@posix_only
@programs
@layouts
def test_restore_daemon_uses_the_new_waveform(ioc, tmp_path, program, onefile):
  snapshot, wave = tmp_path / "in.sdds", ioc.pv("waveLONG")
  source = tmp_path / ("wave.waveform" if onefile else f"wave.{wave}")
  option = f"-waveform=rootname={tmp_path / 'wave'}" + (",onefile" if onefile else "")
  # sddspvasaverestore restores no more elements than the PV holds.
  _set_waveform(ioc, tmp_path, "waveLONG", "long", [8, 8, 8])
  _waveform(source, wave, "long", [1, 1, 1])
  _snapshot(snapshot, [(ioc.pv("double"), "1"), (wave, "WaveformPV", wave, "n")])
  with _daemon(ioc, tmp_path, program, snapshot, "-restore", option, "-pendIOtime=3") as (_, _, cycle):
    assert _get_waveform(ioc, tmp_path, "waveLONG") == ["1", "1", "1"]
    _waveform(source, wave, "double", [2, 3])
    _snapshot(snapshot, [(ioc.pv("double"), "2"), (wave, "WaveformPV", wave, "n")])
    cycle()
    assert float(ioc.get("double")) == 2
    assert _get_waveform(ioc, tmp_path, "waveLONG") == ["2", "3"]
    # A snapshot without the waveform must not need or restore its file.
    source.unlink()
    _set_waveform(ioc, tmp_path, "waveLONG", "long", [9])
    _snapshot(snapshot, [(ioc.pv("double"), "3")])
    cycle()
    assert float(ioc.get("double")) == 3
    assert _get_waveform(ioc, tmp_path, "waveLONG") == ["9"]


@posix_only
@programs
def test_restore_daemon_does_not_repeat_an_earlier_snapshot(ioc, tmp_path, program):
  snapshot = _snapshot(tmp_path / "in.sdds", [(ioc.pv("double"), "1")])
  with _daemon(ioc, tmp_path, program, snapshot, "-restore", "-pendIOtime=3") as (_, _, cycle):
    ioc.put("double", 50)
    _snapshot(snapshot, [(ioc.pv("double"), "_NoConnection_", "-", "y")])
    cycle()
    assert float(ioc.get("double")) == 50


# --- Waveforms of different types in one file ----------------------------------------------------

WAVES = {"waveLONG": ("long", [2147483647, -5, 3]), "waveFLOAT": ("float", [1.5, -2.75, 0.1]),
         "waveSHORT": ("short", [-32768, 7, 32767]), "waveCHAR": ("short", [0, 65, 127]),
         "waveDOUBLE": ("double", [0.1, 1e-300, 12345678.9]), "waveSTRING": ("string", ["a", "b c", "1.5"])}


@pytest.mark.parametrize("names,kind", [
  (["waveLONG"], "long"), (["waveFLOAT"], "float"), (["waveFLOAT", "waveLONG"], "double"),
  (["waveLONG", "waveFLOAT"], "double"), (["waveFLOAT", "waveSHORT"], "float"), (["waveCHAR", "waveSHORT"], "short"),
  (["waveSHORT", "waveLONG"], "long"), (["waveLONG", "waveDOUBLE", "waveCHAR"], "double"),
  (["waveSTRING", "waveLONG", "waveDOUBLE", "waveFLOAT", "waveCHAR"], "string"),
], ids=lambda value: "-".join(value) if isinstance(value, list) else value)
def test_one_file_keeps_waveforms_of_different_types(ioc, tmp_path, names, kind):
  output = tmp_path / "saved.sdds"
  for name in names:
    _set_waveform(ioc, tmp_path, name, *WAVES[name])
  expected = {name: _get_waveform(ioc, tmp_path, name) for name in names}

  ioc.run("sddscasr", _request(tmp_path / "request.sdds", *map(ioc.pv, names)), output, "-save",
          "-waveform=onefile", "-pendIOtime=3")

  text = _invoke([str(_sdds_executable("sddsquery")), f"{output}.waveform"], dict(os.environ)).stdout
  assert next(line for line in text.splitlines() if line.startswith("Waveform ")).split()[4] == kind, text
  for name in names:
    _set_waveform(ioc, tmp_path, name, WAVES[name][0], ["x"] if name == "waveSTRING" else [1])
  ioc.run("sddscasr", output, "-restore", "-waveform=onefile", "-pendIOtime=3")
  for name in names:
    restored = _get_waveform(ioc, tmp_path, name)
    assert restored[:3] == expected[name][:3], name
    assert all(value.strip('"') in ("", "0") or float(value) == 0 for value in restored[3:]), name


@pytest.mark.parametrize("name,text,values", [
  ("waveLONG", ["1.2e+06", "-3", "7.0"], ["1200000", "-3", "7"]), ("waveCHAR", ["200", "65"], ["-56", "65"]),
  ("waveDOUBLE", ["1.5e-3", "2"], ["0.0015", "2"]), ("waveSHORT", ["40000", "1.5e1"], ["9", "9"]),
  ("waveLONG", ["1e10", "2"], ["9", "9"]), ("waveCHAR", ["3e2", "2"], ["9", "9"]),
  ("waveINT64", ["1.5e+10", "2"], ["15000000000", "2"]), ("waveINT64", ["1e19", "2"], ["9", "9"]),
  ("waveFLOAT", ["1.5e3", "-2"], ["1500", "-2"]),
])
def test_restore_reads_numbers_in_a_text_waveform(ioc, tmp_path, name, text, values):
  pv = ioc.pv(name)
  _set_waveform(ioc, tmp_path, name, "long", [9, 9])
  _waveform(tmp_path / "wave.waveform", pv, "string", text)
  ioc.run("sddscasr", _snapshot(tmp_path / "in.sdds", [(pv, "WaveformPV", pv, "n")]), "-restore",
          f"-waveform=rootname={tmp_path / 'wave'},onefile", "-pendIOtime=3", check=False)
  # cavget prints the number of elements and then the values, also for characters.
  found = ioc.get(name, "ca", "-floatFormat=%.17g").split(",")
  assert list(map(float, found))[1:] == list(map(float, values))


# --- Enum state numbers --------------------------------------------------------------------------

def _state(ioc):
  return int(float(ioc.get("gain", "ca", "-numerical")))


@programs
def test_numerical_save_restores_the_same_state(ioc, tmp_path, program):
  request, output, again = (tmp_path / name for name in ("request.sdds", "saved.sdds", "again.sdds"))
  _request(request, ioc.pv("gain"))
  ioc.put("gain", "2") # the label of state 1

  ioc.run(program, request, output, "-save", "-numerical", "-pendIOtime=3")

  assert _saved(output)[ioc.pv("gain")] == ("1", "n")
  assert _read(output, "parameters=NumericalEnums") == [("1",)]
  ioc.put("gain", "5")
  ioc.run(program, output, "-restore", "-pendIOtime=3")
  assert _state(ioc) == 1
  # Labels in a snapshot made from that file are labels again.
  ioc.run(program, output, again, "-save", "-pendIOtime=3")
  assert _saved(again)[ioc.pv("gain")] == ("2", "n")
  assert _read(again, "parameters=NumericalEnums") == [("0",)]
  ioc.put("gain", "5")
  ioc.run(program, again, "-restore", "-pendIOtime=3")
  assert _state(ioc) == 1


@programs
@pytest.mark.parametrize("option,state", [([], 0), (["-numerical"], 1)], ids=["label", "state"])
def test_unmarked_snapshot_holds_labels_unless_numerical(ioc, tmp_path, program, option, state):
  snapshot = _snapshot(tmp_path / "in.sdds", [(ioc.pv("gain"), "1"), (ioc.pv("enum"), "AUTO")])
  ioc.put("gain", "5")
  ioc.put("enum", "OFF")

  ioc.run(program, snapshot, "-restore", *option, "-pendIOtime=3")

  assert _state(ioc) == state
  assert ioc.get("enum") == "AUTO"


@programs
def test_marker_can_be_set_by_hand(ioc, tmp_path, program):
  ioc.put("gain", "5")
  ioc.run(program, _snapshot(tmp_path / "in.sdds", [(ioc.pv("gain"), "1")], marker=1), "-restore", "-pendIOtime=3")
  assert _state(ioc) == 1


@pytest.mark.parametrize("provider", ["ca", "pva"])
def test_cavput_numerical_sets_a_state(ioc, provider):
  ioc.put("gain", "5")
  ioc.run("cavput", f"-list={ioc.pv('gain')}=1", "-numerical", f"-provider={provider}", "-pendIoTime=3")
  assert _state(ioc) == 1
  ioc.run("cavput", f"-list={ioc.pv('gain')}=1", f"-provider={provider}", "-pendIoTime=3")
  assert _state(ioc) == 0


# --- Rows without a value ------------------------------------------------------------------------

@programs
@pytest.mark.parametrize("value,error", [("_NoConnection_", "y"), ("_NoValueAvailable_", "y"), ("_NoConnection_", "n"),
                                         ("stale", "y")])
def test_restore_skips_rows_that_were_not_saved(ioc, tmp_path, program, value, error):
  wave = ioc.pv("waveLONG")
  ioc.put("text", "keep")
  ioc.put("double", 1)
  # The waveform has no file, because it was not saved.
  snapshot = _snapshot(tmp_path / "in.sdds", [(ioc.pv("text"), value, "-", error), (ioc.pv("double"), "2"),
                                              (wave, value, wave, error)])

  result = ioc.run(program, snapshot, "-restore", "-pendIOtime=3")

  assert ioc.get("text") == "keep"
  assert float(ioc.get("double")) == 2
  assert result.stderr.count("has no value for") == 2, result.stderr


@programs
@pytest.mark.parametrize("mode", ["-save", "-restore"])
def test_file_without_a_page_is_an_error(ioc, tmp_path, program, mode):
  source = tmp_path / "in.sdds"
  source.write_text(_snapshot(source, []).read_text().rsplit("0\n", 1)[0])
  output = [tmp_path / "saved.sdds"] if mode == "-save" else []
  result = ioc.run(program, source, *output, mode, "-pendIOtime=1", check=False)
  assert result.returncode == 1 and "Error in reading input file" in result.stderr, result.stderr
