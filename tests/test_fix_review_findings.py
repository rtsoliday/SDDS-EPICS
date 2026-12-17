"""Faults that the review of the changes of December 2026 found.

Covers values that could be saved or sent before the checks for exact integers and waveform
types, the exit status of a put or a restore that is not complete, sumSignalLifetime after a
beam loss, rows that loggers lost when run control ended them or when they continued a file,
SleepTime and -advance of the feedforward programs, and the end of sddsoptimize after a bad
measurement.
"""

from __future__ import annotations

import os
from pathlib import Path
import re
import sys
import time
from types import SimpleNamespace

import pytest

from conftest import _sdds_executable
from test_fix_final_values import RECORDS as FINAL_RECORDS
from test_fix_partial_restore import _restore_file
from test_fix_program_exit import SIMPLEX, _variables
from test_fix_setpoints import _feedforward, control_programs, feedforward_programs
from test_fix_snapshot_values import _read, _request, _saved, _snapshot, programs
from test_fix_unsafe_values import _eventually, _sdds, _table, _waveform, run_control
from test_hardware_moves import MoveIOC
from test_ioc_compatibility import ROOT, epics_bin
from test_release_workflows import _running

# big: fields with numbers that no 64-bit integer can hold.  sub: array arguments without a .FTVL field.
# wf and wi have no colon in their names, so that each can have a file of its own on Windows.
# current: a stored beam with a lifetime of 100 s.  b1SumM to b3SumM: its sum signals, with a little noise.
# beam: the part of the beam that is left.  pedestal: the signal without beam.
# tick rises by 1 every 0.1 s, and strobe every 0.3 s.  swing goes from no alarm to a minor one and back.
RECORDS = '''
record(ao,"$(P)big") { field(DRVH,"1e20") field(HOPR,"1e20") }
record(aSub,"$(P)sub") { field(FTA,"LONG") field(NOA,"4") field(FTB,"DOUBLE") field(NOB,"4") field(FTC,"USHORT") field(NOC,"4") }
record(waveform,"$(P)one") { field(FTVL,"FLOAT") field(NELM,"1") }
record(waveform,"wi") { field(FTVL,"INT64") field(NELM,"4") }
record(waveform,"wl") { field(FTVL,"LONG") field(NELM,"4") }
record(ao,"$(P)beam") { field(VAL,"1") field(PINI,"YES") field(PREC,"9") }
record(ao,"$(P)pedestal") { field(VAL,"0") field(PINI,"YES") field(PREC,"9") }
record(calc,"$(P)current") { field(SCAN,".1 second") field(INPA,"$(P)current") field(CALC,"A<=0?100:A*0.999") field(PREC,"9") field(FLNK,"$(P)b1SumM") }
''' + "".join(
  f'record(calc,"$(P)b{i}SumM") {{ field(INPA,"$(P)current") field(INPB,"$(P)beam") field(INPC,"$(P)pedestal") '
  f'field(CALC,"{scale}*(A*B+C)*(1+(RNDM-0.5)*2e-5)") field(PREC,"9") field(FLNK,"{link}") }}\n'
  for i, scale, link in ((1, 1, "$(P)b2SumM"), (2, 1.1, "$(P)b3SumM"), (3, 0.9, ""))) + '''
record(calc,"$(P)tick") { field(SCAN,".1 second") field(INPA,"$(P)tick") field(CALC,"A+1") }
record(calc,"$(P)swing") { field(SCAN,".2 second") field(INPA,"$(P)swing") field(CALC,"1-A") field(HIGH,"1") field(HSV,"MINOR") }
'''


class ReviewIOC(MoveIOC):

  def __init__(self, bin_dir, directory):
    super().__init__(bin_dir, directory)
    with self.db.open("a") as stream:
      stream.write(FINAL_RECORDS + RECORDS)


@pytest.fixture(scope="module")
def server(tmp_path_factory):
  bin_dir = epics_bin(Path(os.environ.get("EPICS_BASE", ROOT.parent / "epics-base")).resolve())
  if bin_dir is None:
    pytest.skip("these tests require a built softIocPVA; set EPICS_BASE (and EPICS_HOST_ARCH)")
  instance = ReviewIOC(bin_dir, tmp_path_factory.mktemp("review_ioc"))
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
  return server


def _text(result):
  return result.stdout + result.stderr


def _elements(ioc, pv):
  """The present elements of an array PV, which is given by its full name."""
  return [float(value) for value in ioc.run("cavget", f"-list={pv}", "-pendIoTime=3", "-floatFormat=%.17g").stdout.split(",")[1:]]


def _put_waveform(ioc, tmp_path, pv, kind, values, **options):
  return ioc.run("sddswput", _waveform(tmp_path / "put.sdds", pv, kind, values), "-pendIOtime=3", **options)


# --- Saving and restoring numbers ----------------------------------------------------------------

@programs
def test_save_keeps_a_large_number_of_a_field(ioc, tmp_path, program):
  """The name of the type field was made from the PV name with its field, and the value was lost."""
  ioc.put("big.DRVH", "1e20")
  output = tmp_path / "saved.sdds"
  ioc.run(program, _request(tmp_path / "request.sdds", ioc.pv("big.DRVH")), output, "-save", "-pendIOtime=3")
  value, error = _saved(output)[ioc.pv("big.DRVH")]
  assert error == "n" and float(value) == 1e20

  ioc.put("big.DRVH", 5)
  ioc.run(program, output, "-restore", "-pendIOtime=3")
  assert ioc.value("big.DRVH") == 1e20


def test_cavput_sets_a_large_number_in_a_field(ioc):
  """Nothing was written, also not the other PV of the list."""
  ioc.put("double", 0)
  ioc.run("cavput", f"-list={ioc.pv('double')}=5,{ioc.pv('big.HOPR')}=2e20", "-pendIoTime=3")
  assert (ioc.value("double"), ioc.value("big.HOPR")) == (5, 2e20)


@programs
@pytest.mark.parametrize("pv,kind,values", [("wi", "long64", [-1, 5000000000, 3, -(2**40)]), ("wl", "long", [1, -5, 3, 4])],
                         ids=["INT64", "LONG"])
def test_waveform_with_negative_elements_is_restored(ioc, tmp_path, program, pv, kind, values):
  """A text that was made from a number has a blank in the place of the sign."""
  output = tmp_path / "saved.sdds"
  option = f"-waveform=rootname={output}"
  _put_waveform(ioc, tmp_path, pv, kind, values)
  ioc.run(program, _request(tmp_path / "request.sdds", pv), output, "-save", option, "-pendIOtime=3")
  _put_waveform(ioc, tmp_path, pv, kind, [9] * 4)
  ioc.run(program, output, "-restore", option, "-pendIOtime=3")
  assert _elements(ioc, pv) == values


@programs
@pytest.mark.parametrize("field,kind,values", [("A", "long", [-1, 2, -3, 4]), ("B", "double", [-1.5, 5e9, 3, 4])],
                         ids=["LONG", "DOUBLE"])
def test_array_of_an_asub_record_is_restored(ioc, tmp_path, program, field, kind, values):
  """Its element type is in .FTA to .FTU, not in .FTVL."""
  pv, output = ioc.pv(f"sub.{field}"), tmp_path / "saved.sdds"
  _put_waveform(ioc, tmp_path, pv, kind, values)
  assert _elements(ioc, pv) == values
  ioc.run(program, _request(tmp_path / "request.sdds", pv), output, "-save", "-waveform=onefile", "-pendIOtime=3")
  _put_waveform(ioc, tmp_path, pv, kind, [9] * 4)
  ioc.run(program, output, "-restore", "-waveform=onefile", "-pendIOtime=3")
  assert _elements(ioc, pv) == values


@pytest.mark.parametrize("value", [-1, 70000])
def test_range_of_an_asub_argument_is_checked(ioc, tmp_path, value):
  """Channel Access shows an argument of the type USHORT as LONG."""
  pv = ioc.pv("sub.C")
  _put_waveform(ioc, tmp_path, pv, "long", [1, 65535, 3, 4])
  result = _put_waveform(ioc, tmp_path, pv, "long", [1, value, 3, 4], check=False)
  assert result.returncode == 1 and pv in result.stderr, _text(result)
  assert _elements(ioc, pv) == [1, 65535, 3, 4]


def test_native_float_is_restored(ioc, tmp_path):
  """It is saved with fewer digits than the integer that it holds has, and was then refused."""
  columns = [("ControlName", "string"), ("Provider", "string")]
  request = _sdds(tmp_path / "request.sdds", columns, [((), [(ioc.pv("one"), "pva")])])
  output = tmp_path / "saved.sdds"
  ioc.put("one", "352055008")
  ioc.run("sddspvasaverestore", request, output, "-save", "-pendIOTime=3")
  ioc.put("one", "5")
  ioc.run("sddspvasaverestore", output, "-restore", "-pendIOTime=3")
  assert ioc.value("one") == pytest.approx(352055008, rel=1e-6)


# --- cavput with PVs that cannot be set --------------------------------------------------------

@pytest.mark.parametrize("provider", ["ca", "pva"])
@pytest.mark.parametrize("names", [("absent", "double"), ("double", "absent"), ("absent",)], ids=["first", "last", "alone"])
def test_cavput_reports_a_pv_that_is_not_connected(ioc, provider, names):
  """The exit status was 0."""
  ioc.put("double", 1)
  for value, options, status in ((9, (), 1), (8, ("-blunderAhead",), 0)):
    result = ioc.run("cavput", "-list=" + ",".join(f"{ioc.pv(name)}={value}" for name in names), f"-provider={provider}",
                     "-pendIoTime=1", *options, check=False)
    assert result.returncode == status, _text(result)
    assert result.stderr.count("not connected") == 1 and ioc.pv("absent") in result.stderr, _text(result)
    assert ioc.value("double") == (value if "double" in names else 1)


@pytest.mark.parametrize("option", ["-ramp=steps=2,pause=0", "-deltaMode"])
def test_cavput_does_not_start_a_ramp_without_all_pvs(ioc, option):
  ioc.put("double", 1)
  values = f"-list={ioc.pv('double')}=4,{ioc.pv('absent')}=4"
  assert ioc.run("cavput", values, option, "-pendIoTime=1", check=False).returncode == 1
  assert ioc.value("double") == 1
  ioc.run("cavput", values, option, "-pendIoTime=1", "-blunderAhead=silently")
  assert ioc.value("double") == (5 if "delta" in option else 4)


def test_cavput_char_array_sets_the_connected_pvs(ioc):
  """On Windows nothing was set, also not with -blunderAhead. On other systems the exit status was 0."""
  for text, options, status in (("one", (), 1), ("two", ("-blunderAhead=silently",), 0)):
    ioc.put("double", 1)
    result = ioc.run("cavput", "-charArray", f"-list={ioc.pv('absent')}=1,{ioc.pv('waveCHAR')}={text},{ioc.pv('double')}=6",
                     "-pendIoTime=1", *options, check=False)
    assert result.returncode == status, _text(result)
    assert ("not connected" in result.stderr) == (status == 1), _text(result)
    assert _elements(ioc, ioc.pv("waveCHAR"))[:3] == [ord(letter) for letter in text]
    assert ioc.value("double") == 6


@pytest.mark.parametrize("option,expected", [((), 3), (("-deltaMode",), 1)], ids=["put", "delta"])
def test_cavput_reports_a_pv_that_cannot_be_read(ioc, option, expected):
  """The program reads each PV before the put. A PV without an answer was left out, with exit status 0."""
  ioc.put("double", 1)
  result = ioc.run("cavput", f"-list={ioc.pv('secret')}=3,{ioc.pv('double')}=3", "-pendIoTime=1", *option, check=False)
  assert result.returncode == 1 and ioc.pv("secret") in result.stderr, _text(result)
  assert ioc.value("double") == expected


# --- Restores that are not complete ---------------------------------------------------------------

@pytest.mark.parametrize("first", ["refused", "waveform"])
def test_casr_sets_the_pvs_after_a_refused_value(ioc, tmp_path, first):
  """The answer to the refused put ended the program while it read the type of the waveform."""
  ioc.put("double", 0)
  ioc.put("enum", "ON")
  _put_waveform(ioc, tmp_path, "wl", "long", [9] * 4)
  _waveform(tmp_path / "in.wl", "wl", "long", [1, -5, 3, 4])
  rows = [(ioc.pv("enum"), "NOSUCHSTATE"), ("wl", "WaveformPV", "wl", "n")]
  rows = (rows if first == "refused" else rows[::-1]) + [(ioc.pv("double"), "7")]
  result = ioc.run("sddscasr", _snapshot(tmp_path / "in.sdds", rows), "-restore", f"-waveform=rootname={tmp_path / 'in'}",
                   "-pendIOtime=3", check=False)
  assert result.returncode == 1, _text(result)
  assert ioc.value("double") == 7
  assert _elements(ioc, "wl") == [1, -5, 3, 4]


def test_casr_reports_a_pv_that_is_not_connected(ioc, tmp_path):
  ioc.put("double", 0)
  snapshot = _snapshot(tmp_path / "in.sdds", [(ioc.pv("absent"), "4"), (ioc.pv("double"), "8")])
  result = ioc.run("sddscasr", snapshot, "-restore", "-pendIOtime=1", check=False)
  assert result.returncode == 1 and ioc.pv("absent") in result.stderr, _text(result)
  assert ioc.value("double") == 8


@programs
def test_single_value_for_an_array_is_an_error(ioc, tmp_path, program):
  ioc.put("double", 0)
  _put_waveform(ioc, tmp_path, "wl", "long", [1, 2, 3, 4])
  rows = [("wl", "5"), (ioc.pv("double"), "8")]
  snapshot = (_snapshot(tmp_path / "in.sdds", rows) if program == "sddscasr" else
              _restore_file(tmp_path / "in.sdds", "ca", [("wl", "5", 1), (ioc.pv("double"), "8", 1)]))
  result = ioc.run(program, snapshot, "-restore", "-pendIOtime=3", check=False)
  assert result.returncode == 1 and "wl" in result.stderr, _text(result)
  assert _elements(ioc, "wl") == [1, 2, 3, 4]


def test_casr_add_still_leaves_text_and_waveforms_alone(ioc, tmp_path):
  """Nothing can be added to them. This is not a fault of the restore."""
  ioc.put("text", "word")
  ioc.put("integer", 4)
  _put_waveform(ioc, tmp_path, "wl", "long", [1, 2, 3, 4])
  _waveform(tmp_path / "in.wl", "wl", "long", [7, 8, 9, 10])
  snapshot = _snapshot(tmp_path / "in.sdds", [(ioc.pv("text"), "other"), ("wl", "WaveformPV", "wl", "n"), (ioc.pv("integer"), "3")])
  result = ioc.run("sddscasr", snapshot, "-restore", "-add", f"-waveform=rootname={tmp_path / 'in'}", "-pendIOtime=3")
  assert result.stderr.count("does not change") == 2, result.stderr
  assert ioc.get("text", "ca", "-noQuotes") == "word" and ioc.value("integer") == 7
  assert _elements(ioc, "wl") == [1, 2, 3, 4]


# --- sumSignalLifetime after a beam loss ----------------------------------------------------------

LIFETIME = 100


def _beam_lifetime(ioc, tmp_path, *options, extra=()):
  """Arguments for three sum signals of the beam. Each update uses 2 s or more."""
  ioc.put("beam", 1)
  ioc.put("pedestal", 0)
  ioc.put("period", 2)
  ioc.put("lifetime", 0)
  pvs = [ioc.pv(f"b{i}SumM") for i in (1, 2, 3)] + list(extra)
  source = _sdds(tmp_path / "input.sdds", [("ControlName", "string")], [((), [(pv,) for pv in pvs])])
  return [source, tmp_path / "lifetime.sdds", "-sumSuffix=SumM", "-minimumBPMs=2", "-minimumSamples=10",
          f'-triggerPV={ioc.pv("trigger")}', f'-periodPV={ioc.pv("period")}', f'-lifetimePV={ioc.pv("lifetime")}',
          "-sampleInterval=0.1", "-maximumFitInterval=60", "-holdoff=0.3", "-guard=0.1", "-units=s", "-verbose", *options]


def _updates(arguments):
  """Times and values of all the lifetimes that were logged."""
  return _table(arguments[1], "Time,Lifetime")


def _wait_for_lifetime(ioc, process, log):
  ioc.put("lifetime", 0)
  _eventually(lambda: ioc.value("lifetime") != 0 or process.poll() is not None, log)
  assert process.poll() is None, log.read_text()
  return ioc.value("lifetime")


@pytest.mark.parametrize("left,pedestal", [(0.5, 0), (0.9, 0), (0, 0), (0, 1)],
                         ids=["half", "tenth", "all", "all, with a pedestal"])
def test_beam_loss_does_not_change_the_lifetime(ioc, tmp_path, left, pedestal):
  """Fits across the loss gave a short lifetime, and fits of the signals without beam any number."""
  arguments = _beam_lifetime(ioc, tmp_path)
  with _running(ioc, tmp_path, "sumSignalLifetime", *arguments) as (process, log):
    assert _wait_for_lifetime(ioc, process, log) == pytest.approx(LIFETIME, rel=0.1), log.read_text()
    ioc.put("pedestal", pedestal)
    ioc.put("beam", left)
    lost = time.time()
    if left:
      for _ in range(3):
        assert _wait_for_lifetime(ioc, process, log) == pytest.approx(LIFETIME, rel=0.1), log.read_text()
    else:
      time.sleep(8)
      before = len(_updates(arguments))
      # the next injection brings the beam back
      ioc.put("beam", 1)
      ioc.put("trigger", ioc.value("trigger") + 1)
      assert _wait_for_lifetime(ioc, process, log) == pytest.approx(LIFETIME, rel=0.1), log.read_text()
      assert all(update < lost + 2 for update, _ in _updates(arguments)[:before]), "an update without beam"
    assert process.poll() is None, log.read_text()
  assert all(value == pytest.approx(LIFETIME, rel=0.1) for _, value in _updates(arguments)), log.read_text()
  assert ("the beam was lost" if not left else "the sum signals fell by") in log.read_text()


def test_one_bpm_is_not_a_beam_loss(ioc, tmp_path):
  """A signal that stops changing the others' picture must not stop the updates."""
  arguments = _beam_lifetime(ioc, tmp_path)
  with _running(ioc, tmp_path, "sumSignalLifetime", *arguments) as (process, log):
    _wait_for_lifetime(ioc, process, log)
    calculation = ioc.get("b3SumM.CALC", "ca", "-noQuotes")
    ioc.put("b3SumM.CALC", "0.2*A*B")
    try:
      for _ in range(2):
        assert _wait_for_lifetime(ioc, process, log) == pytest.approx(LIFETIME, rel=0.1), log.read_text()
    finally:
      ioc.put("b3SumM.CALC", calculation)
  assert "fell by" not in log.read_text() and "lost" not in log.read_text()


def _with_run_control(ioc, run_control):
  address = "EPICS_CA_ADDR_LIST"
  return SimpleNamespace(env=dict(ioc.env, **{address: f"{ioc.env[address]} {run_control.address}"}))


def _set_run_control(run_control, field, value):
  name = f"{run_control.name}.{field}" if field else run_control.name
  result = run_control._client("cavput", f"-list={name}={value}", "-pendIoTime=2")
  assert result.returncode == 0, _text(result)


def test_lifetime_pings_run_control_while_it_waits(ioc, run_control, tmp_path):
  """A sum signal that does not exist makes the program wait for all of -pendIOTime."""
  arguments = _beam_lifetime(ioc, tmp_path, f"-runControlPV=string={run_control.name},pingTimeout=20",
                             "-runControlDescription=string=lifetime", "-pendIOTime=12", extra=[ioc.pv("absentSumM")])
  with _running(_with_run_control(ioc, run_control), tmp_path, "sumSignalLifetime", *arguments) as (process, log):
    _eventually(lambda: run_control.get("DESC") == "lifetime", log)
    for _ in range(2):
      _set_run_control(run_control, "", 0) # a ping writes 1
      _eventually(lambda: float(run_control._client("cavget", f"-list={run_control.name}", "-pendIoTime=2").stdout) == 1, log, timeout=4)
      assert not arguments[1].exists(), "the program did not wait"
    _set_run_control(run_control, "ABRT", 1)
    assert process.wait(timeout=5) in (0, 1), log.read_text()
  assert "aborted" in log.read_text()


def test_lifetime_reports_a_run_control_timeout(ioc, run_control, tmp_path):
  arguments = _beam_lifetime(ioc, tmp_path, f"-runControlPV=string={run_control.name},pingTimeout=20",
                             "-runControlDescription=string=lifetime")
  with _running(_with_run_control(ioc, run_control), tmp_path, "sumSignalLifetime", *arguments) as (process, log):
    _wait_for_lifetime(ioc, process, log)
    _set_run_control(run_control, "HBTO", 1)
    assert process.wait(timeout=10) == 1, log.read_text()
  assert "timed out" in log.read_text()


# --- Loggers --------------------------------------------------------------------------------------

def _monitors(ioc, path, *names):
  return _sdds(path, [("ControlName", "string"), ("ReadbackName", "string")], [((), [(ioc.pv(name), name) for name in names])])


@pytest.mark.parametrize("flush", [1, 2, 4, 10])
@pytest.mark.parametrize("present", [1, 3])
def test_logger_appends_to_a_page_with_any_flush_interval(ioc, tmp_path, flush, present):
  """Memory for one row was asked for, whatever the flush interval was."""
  source, output = _monitors(ioc, tmp_path / "source.sdds", "tick"), tmp_path / "output.sdds"
  ioc.run("sddslogger", source, output, f"-steps={present}", "-sampleInterval=0.1")
  ioc.run("sddslogger", source, output, "-append=toPage", f"-flushInterval={flush}", "-steps=8", "-sampleInterval=0.1")
  values = [value for value, in _table(output, "tick")]
  assert len(values) == present + 8 and values == sorted(values)
  assert int(ioc.run(_sdds_executable("sdds2stream"), output, "-npages=bare").stdout) == 1


@pytest.mark.parametrize("append", ["-append", "-append=toPage"])
def test_logger_continues_a_file_with_strobe_columns(ioc, tmp_path, append):
  """The logger refused its own columns TimeWS and MissedStrobes at the row limit."""
  source = _monitors(ioc, tmp_path / "source.sdds", "tick")
  for _ in range(2):
    ioc.run("sddslogger", source, tmp_path / "log", append, "-dailyFiles=rowlimit=3", f"-dataStrobePV={ioc.pv('tick')}",
            "-steps=8", "-sampleInterval=0.1", timeout=30)
  outputs = list(tmp_path.glob("log*"))
  assert len(outputs) in (1, 2) # 2 only if the test runs at midnight
  rows = [row for path in sorted(outputs) for row in _table(path, "tick,TimeWS,MissedStrobes")]
  assert len(rows) == 16
  assert [row[0] for row in rows] == sorted(row[0] for row in rows)
  assert all(row[1] == pytest.approx(time.time(), abs=60) for row in rows)


@pytest.mark.parametrize("strobe_first", [True, False])
def test_logger_does_not_mix_files_with_and_without_strobe(ioc, tmp_path, strobe_first):
  source, output = _monitors(ioc, tmp_path / "source.sdds", "tick"), tmp_path / "output.sdds"
  strobe = [f"-dataStrobePV={ioc.pv('tick')}"]
  ioc.run("sddslogger", source, output, "-steps=2", "-sampleInterval=0.1", *(strobe if strobe_first else []))
  content = output.read_bytes()
  result = ioc.run("sddslogger", source, output, "-append", "-steps=2", "-sampleInterval=0.1",
                   *([] if strobe_first else strobe), check=False)
  assert result.returncode == 1 and "TimeWS" in result.stdout, _text(result)
  assert output.read_bytes() == content


@pytest.mark.parametrize("program", ["sddslogonchange", "sddsalarmlog"])
@pytest.mark.parametrize("field", ["ABRT", "HBTO"])
def test_event_logger_keeps_its_rows_if_run_control_ends_it(ioc, run_control, tmp_path, program, field):
  """The program ended in the middle of its wait, and lost the rows that came during the wait."""
  source, output = _monitors(ioc, tmp_path / "source.sdds", "swing"), tmp_path / "output.sdds"
  arguments = [source, output, "-pendEventTime=12", "-connectTimeout=5", "-timeDuration=60",
               f"-runControlPV=string={run_control.name},pingTimeout=20", "-runControlDescription=string=events"]
  with _running(_with_run_control(ioc, run_control), tmp_path, program, *arguments) as (process, log):
    _eventually(lambda: run_control.get("DESC") == "events" and output.exists(), log)
    time.sleep(5) # The program pings every 2 s, and writes its rows after each wait of 12 s.
    _set_run_control(run_control, field, 1)
    ended = time.time()
    assert process.wait(timeout=15) == 1, log.read_text()
  if program == "sddslogonchange":
    age = ended - _table(output, "Time")[-1][0]
  else: # it has the local time of day, in hours
    now = time.localtime(ended)
    age = (now.tm_hour * 3600 + now.tm_min * 60 + now.tm_sec - 3600 * _table(output, "TimeOfDayWS")[-1][0] + 43200) % 86400 - 43200
  assert age < 2, "the last rows are missing"
  assert ("aborted" if field == "ABRT" else "timed out") in log.read_text()


# --- sddsexperiment, sddscontrollaw and sddspvacontrollaw -----------------------------------------

@pytest.mark.parametrize("knob", [False, True], ids=["pv", "knob"])
def test_dry_run_does_not_wait_for_readbacks(ioc, tmp_path, knob):
  """The PV stays where it is, so it never gets to the setpoint."""
  ioc.reset(50)
  move = ioc.pv("move")
  if knob:
    path = _sdds(tmp_path / "knob.sdds", [("ControlName", "string"), ("Weight", "double"), ("ReadbackName", "string")],
                 [(("KNOB",), [(move, 1.0, move)])], [("ControlName", "string")])
    variable = f'control_name="KNOB", is_knob=1, knob_file_name="{path.as_posix()}"'
  else:
    variable = f'control_name="{move}", readback_name="{move}"'
  source = tmp_path / "run.exp"
  source.write_text(
    f'&measurement control_name="{ioc.pv("constant")}", column_name="observed", number_to_average=1 &end\n'
    f'&variable {variable}, column_name="setting", index_number=0, index_limit=3, initial_value=1, final_value=4,'
    ' readback_tolerance=0.001 &end\n'
    '&execute ramp_steps=1, ramp_pause=0.02, post_reading_pause=0.01 &end\n')
  output = tmp_path / "output.sdds"
  ioc.run("sddsexperiment", source, output, "-dryrun", "-pendIOTime=2", timeout=30)
  assert len(_table(output, "observed")) == 3
  assert (ioc.value("lowest"), ioc.value("highest")) == (50, 50)


@control_programs
def test_action_limit_is_found_in_the_search_path(ioc, tmp_path, program):
  """The file was found, and the program ended without a message."""
  folder = tmp_path / "settings"
  folder.mkdir()
  names = [("CorrectorNames", "string"), (ioc.pv("double"), "double")]
  _sdds(folder / "matrix.sdds", names, [((), [(ioc.pv("move"), 1.0)])])
  _sdds(folder / "limit.sdds", [("ControlName", "string"), ("ActionLimit", "double")], [((), [(ioc.pv("double"), 2.0)])])
  arguments = ["matrix.sdds", tmp_path / "output.sdds", f"-searchPath={folder.as_posix()}", "-actionLimit=file=limit.sdds",
               "-gain=1", "-steps=3", "-interval=0.1"]
  for readback, expected in ((1, 50), (3, 41)):
    ioc.reset(50)
    ioc.put("double", readback)
    ioc.run(program, *arguments)
    assert ioc.value("move") == expected


# --- sddsfeedforward and sdds2dfeedforward ---------------------------------------------------------

def _conditions(ioc, path, sleep, *more):
  """The PV integer must be between -1 and 1. more holds (PV, SleepTime) of tests that pass."""
  rows = [(ioc.pv("integer"), -1.0, 1.0, sleep), *((ioc.pv(name), -1e6, 1e6, other) for name, other in more)]
  _sdds(path, [("ControlName", "string"), ("MinimumValue", "double"), ("MaximumValue", "double"), ("SleepTime", "double")], [((), rows)])
  return f"-testValues={path.as_posix()}"


@feedforward_programs
def test_feedforward_sleeps_after_a_failed_test(ioc, tmp_path, program):
  """SleepTime was read and shown, but not used. The time of a test that passes does not count."""
  ioc.put("double", 1)
  ioc.put("integer", 5)
  option = _conditions(ioc, tmp_path / "tests.sdds", 2.0, ("constant", 30.0))
  start = time.monotonic()
  failed = ioc.run(program, _feedforward(ioc, tmp_path, program), "-steps=2", "-interval=0.1", "-verbose", option, timeout=40)
  assert 3.9 < time.monotonic() - start < 15
  assert failed.stdout.count("tests out of range") + failed.stderr.count("tests out of range") == 2, _text(failed)
  assert "Iterations restarted" not in _text(failed)

  ioc.put("integer", 0)
  start = time.monotonic()
  ioc.run(program, _feedforward(ioc, tmp_path, program), "-steps=3", "-interval=0.1", option, timeout=40)
  assert time.monotonic() - start < 4, "the program waited although the tests passed"


@feedforward_programs
def test_feedforward_advance_after_a_failed_test(ioc, tmp_path, program):
  """The readback changes by 1 during a pause of 3 s, not during the interval of 0.2 s."""
  ioc.reset(10)
  ioc.put("double", 1)
  ioc.put("integer", 0)
  option = _conditions(ioc, tmp_path / "tests.sdds", 3.0)
  with _running(ioc, tmp_path, program, _feedforward(ioc, tmp_path, program), "-steps=1000", "-interval=0.2", "-advance=0.3",
                "-verbose", option) as (process, log):
    _eventually(lambda: "advanced from" in log.read_text(), log)
    ioc.put("integer", 5)
    _eventually(lambda: "tests out of range" in log.read_text(), log)
    ioc.put("double", 2)
    ioc.put("integer", 0)
    _eventually(lambda: ioc.value("move") == 20 or process.poll() is not None, log)
    assert process.poll() is None, log.read_text()
  # The change per second times 0.3 s is 0.1, and the table gives 10 times the readback.
  assert ioc.value("highest") == pytest.approx(21, abs=0.2), log.read_text()
  assert log.read_text().count("Iterations restarted") == 1


# --- sddsoptimize ----------------------------------------------------------------------------------

@pytest.mark.parametrize("last,message", [
  ("print('ERROR: no beam', file=sys.stderr); print('details', file=sys.stderr)", "details"),
  ("print('no number', file=sys.stderr)", "no number"), ("pass", "empty output"),
  # 0 would be the best value so far.
  ("print(0, file=sys.stderr); sys.exit(2)", "measScript did not exit successfully")], ids=["error", "text", "nothing", "status"])
def test_optimizer_returns_to_the_best_values_if_the_measurement_fails(ioc, tmp_path, monkeypatch, last, message):
  """The program read from a file that was closed, and crashed with the last trial value on the PV."""
  ioc.reset(5)
  script, count = tmp_path / "measure.py", tmp_path / "count.txt"
  # On Windows, the program reads the standard error output.
  script.write_text(
    "import pathlib, sys\n"
    f"path = pathlib.Path({str(count)!r})\n"
    "number = int(path.read_text()) + 1 if path.exists() else 1\n"
    "path.write_text(str(number))\n"
    "if number < 4:\n"
    "  print([3, 1, 2][number - 1], file=sys.stderr)\n"
    "else:\n"
    f"  {last}\n")
  monkeypatch.chdir(tmp_path)
  with _running(ioc, tmp_path, "sddsoptimize", f"-varFile={_variables(tmp_path, ioc.pv('move'), 5.0, 2.0)}",
                f"-measScript={Path(sys.executable).as_posix()} {script.as_posix()}", SIMPLEX, "-tolerance=1e-6", "-verbose",
                "-pendIOtime=2") as (process, log):
    assert process.wait(timeout=40) == 1, log.read_text()
  text = log.read_text()
  assert count.read_text() == "4" and message in text, text
  trials = [float(value) for value in re.findall(r"the script value is (\S+) now", text)]
  assert trials == [3, 1, 2], text
  # The second trial was the best one. It is one step away from the start.
  assert ioc.value("move") == pytest.approx(7), text
  assert not list(tmp_path.glob("tmp*")), "a temporary file was left"
