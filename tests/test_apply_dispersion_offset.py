"""sddsApplyDispersionOffset against a local IOC.

The program builds the names of the energy PVs from sector numbers.  The tests use
sectors from 91 on, which do not exist, and servers that listen on loopback only.
"""

from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
import signal
import time
from types import SimpleNamespace

import pytest

from test_fix_unsafe_values import _eventually, _hung, _sdds, posix_only, run_control
from test_ioc_compatibility import IOC, ROOT, epics_bin
from test_release_workflows import _running

PROGRAM = "sddsApplyDispersionOffset"
# EnergyM of each insertion device in keV.  The second one is not listed in the sector file.
ENERGY = {"S91ID:USID": 6, "S91ID:DSID": 1000, "S92ID:USID": 24, "S92ID:DSID": 3}
USED = ("S91ID:USID", "S92ID:USID", "S92ID:DSID")
SECTORS = [(91, 1, 0), (92, 1, 1), (93, 0, 0)]
# Response of each BPM to each insertion device in m per relative energy.
RESPONSE = {"S91A:P1": (0.5, 10, -0.25, 2), "S91A:P2": (-1.5, 10, 0.125, 0.0625)}
UNTOUCHED = -99


class DispersionIOC(IOC):

  def __init__(self, bin_dir, directory):
    super().__init__(bin_dir, directory)
    self.env.update(LOG_HOST="127.0.0.1", LOG_PORT="59999")
    names = [f"{device}:EnergyM" for device in ENERGY] + [self.offset(bpm) for bpm in RESPONSE]
    with self.db.open("a") as stream:
      stream.writelines(f'record(ao,"{name}") {{ field(PREC,"9") }}\n' for name in names)

  def offset(self, bpm):
    return f"{self.prefix}{bpm}:x:Offset4C"

  def set(self, name, value):
    self.run("cavput", f"-list={name}={value}", "-pendIoTime=3")

  def offsets(self):
    result = self.run("cavget", f"-list={','.join(map(self.offset, RESPONSE))}", "-floatFormat=%.12g", "-pendIoTime=3")
    return list(map(float, result.stdout.split()))


@pytest.fixture(scope="module")
def server(tmp_path_factory):
  bin_dir = epics_bin(Path(os.environ.get("EPICS_BASE", ROOT.parent / "epics-base")).resolve())
  if bin_dir is None:
    pytest.skip("these tests require a built softIocPVA; set EPICS_BASE (and EPICS_HOST_ARCH)")
  instance = DispersionIOC(bin_dir, tmp_path_factory.mktemp("dispersion_ioc"))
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
  for device, energy in ENERGY.items():
    server.set(f"{device}:EnergyM", energy)
  for bpm in RESPONSE:
    server.set(server.offset(bpm), UNTOUCHED)
  return server


def _response(path, ioc, rows=None, devices=tuple(ENERGY), more_pages=()):
  rows = [(ioc.prefix + bpm, *map(float, values)) for bpm, values in (rows or RESPONSE).items()]
  return _sdds(path, [("ElementName", "string"), *((device, "double") for device in devices)],
               [((), rows), *more_pages])


def _arguments(tmp_path, ioc, sectors=SECTORS, **response):
  source = _response(tmp_path / "response.sdds", ioc, **response)
  listing = _sdds(tmp_path / "sectors.sdds", [(name, "long") for name in ("Sector", "Upstream", "Downstream")],
                  [((), sectors)])
  return source, f"-IDsectorFile={listing}", "-pendIOtime=2"


def _expected(energy=ENERGY, beam_energy=6):
  """Offset in um: response in m, EnergyM in keV, beam energy in GeV."""
  return [pytest.approx(sum(value * energy[device] for device, value in zip(ENERGY, values) if device in USED) / beam_energy)
          for values in RESPONSE.values()]


@pytest.mark.parametrize("options,beam_energy", [([], 6), (["-beamEnergy=3"], 3), (["-beamEnergy=7.5"], 7.5)],
                         ids=["default", "3 GeV", "7.5 GeV"])
def test_offsets_follow_from_energy_loss(ioc, tmp_path, options, beam_energy):
  result = ioc.run(PROGRAM, *_arguments(tmp_path, ioc), *options)

  assert ioc.offsets() == _expected(beam_energy=beam_energy)
  assert (result.stdout, result.stderr) == ("", "")


def test_known_result(ioc, tmp_path):
  """1 m per relative energy and 6 keV at 6 GeV: a relative loss of 1e-6, so 1 um."""
  ioc.run(PROGRAM, *_arguments(tmp_path, ioc, [(91, 1, 0)], rows={"S91A:P1": (1,)}, devices=("S91ID:USID",)))
  assert ioc.offsets() == [1, UNTOUCHED]


def test_only_the_first_page_is_used(ioc, tmp_path):
  second = ((), [(ioc.prefix + "S91A:P1", 7.0, 7.0, 7.0, 7.0)])
  ioc.run(PROGRAM, *_arguments(tmp_path, ioc, more_pages=[second]))
  assert ioc.offsets() == _expected()


def test_offsets_are_zero_without_insertion_devices(ioc, tmp_path):
  ioc.run(PROGRAM, *_arguments(tmp_path, ioc, [(91, 0, 0)]))
  assert ioc.offsets() == [0, 0]


@pytest.mark.parametrize("options,steps", [([], 1), (["-steps=3", "-interval=0.1"], 3)], ids=["alone", "-steps=3"])
def test_dry_run_prints_the_offsets_at_each_step(ioc, tmp_path, options, steps):
  result = ioc.run(PROGRAM, *_arguments(tmp_path, ioc), "-dryRun", *options)

  lines = [line.split(" = ") for line in result.stdout.splitlines()]
  assert [name for name, _ in lines] == [ioc.offset(bpm) for bpm in RESPONSE] * steps
  assert [float(value) for _, value in lines] == _expected() * steps
  assert ioc.offsets() == [UNTOUCHED] * 2


def _last_printed(log):
  """Offsets of the last complete step printed by -dryRun."""
  text = log.read_text()
  values = [line.split(" = ")[1] for line in text[:text.rfind("\n") + 1].splitlines() if " = " in line]
  return [float(value) for value in values[-len(RESPONSE):]]


@posix_only
def test_dry_run_loop_follows_the_energy_until_it_is_stopped(ioc, tmp_path):
  with _running(ioc, tmp_path, PROGRAM, *_arguments(tmp_path, ioc), "-dryRun", "-infiniteLoop", "-interval=0.2") as (process, log):
    _eventually(lambda: _last_printed(log) == _expected(), log)
    ioc.set("S92ID:USID:EnergyM", -48)
    changed = _expected(dict(ENERGY, **{"S92ID:USID": -48}))
    _eventually(lambda: _last_printed(log) == changed, log)
    process.send_signal(signal.SIGTERM)
    assert process.wait(timeout=5) == 0, log.read_text()
  assert ioc.offsets() == [UNTOUCHED] * 2


def test_steps_and_interval(ioc, tmp_path):
  result = ioc.run(PROGRAM, *_arguments(tmp_path, ioc), "-steps=3", "-interval=0.4", "-verbose")

  starts = [float(line.split()[3]) for line in result.stdout.splitlines() if line.startswith("Step ")]
  assert len(starts) == 3, result.stdout
  assert starts[2] - starts[0] == pytest.approx(0.8, abs=0.3)


@posix_only
@pytest.mark.parametrize("stop", [signal.SIGINT, signal.SIGTERM])
def test_loop_follows_the_energy_until_it_is_stopped(ioc, tmp_path, stop):
  with _running(ioc, tmp_path, PROGRAM, *_arguments(tmp_path, ioc), "-infiniteLoop", "-interval=0.2") as (process, log):
    _eventually(lambda: ioc.offsets() == _expected(), log)
    ioc.set("S92ID:USID:EnergyM", -48)
    changed = _expected(dict(ENERGY, **{"S92ID:USID": -48}))
    _eventually(lambda: ioc.offsets() == changed, log)
    process.send_signal(stop)
    assert process.wait(timeout=5) == 0, log.read_text()
  assert ioc.offsets() == changed


# --- Problems must be reported, without writing offsets ------------------------------------------

@pytest.mark.parametrize("dry_run", [False, True], ids=["write", "dry"])
def test_every_pv_must_connect(ioc, tmp_path, dry_run):
  arguments = _arguments(tmp_path, ioc, [*SECTORS, (94, 0, 1)], rows={**RESPONSE, "absent": (1, 1, 1, 1)},
                         devices=("S91ID:USID", "S94ID:DSID", "S92ID:USID", "S92ID:DSID"))

  result = ioc.run(PROGRAM, *arguments, *(["-dryRun"] if dry_run else []), check=False)

  assert result.returncode == 1
  missing = [line for line in result.stderr.splitlines() if line.endswith("not connected")]
  assert missing == ["S94ID:DSID:EnergyM not connected", f"{ioc.offset('absent')} not connected"]
  assert ioc.offsets() == [UNTOUCHED] * 2


def test_every_listed_device_needs_a_response(ioc, tmp_path):
  result = ioc.run(PROGRAM, *_arguments(tmp_path, ioc, [*SECTORS, (94, 1, 0)]), check=False)
  assert result.returncode == 1 and "name is not recognized" in result.stderr, result.stderr
  assert ioc.offsets() == [UNTOUCHED] * 2


@posix_only
def test_energy_that_cannot_be_read_ends_the_program(ioc, tmp_path):
  source, sectors, _ = _arguments(tmp_path, ioc)
  with _running(ioc, tmp_path, PROGRAM, source, sectors, "-pendIOtime=1", "-infiniteLoop", "-interval=0.2") as (process, log):
    _eventually(lambda: ioc.offsets() == _expected(), log)
    with _hung(ioc):
      _eventually(lambda: "Error: problem" in log.read_text(), log)
    # Channel Access may take 30 s to close the connection if the IOC stays silent.
    assert process.wait(timeout=20) == 1, log.read_text()
  assert ioc.offsets() == _expected()


@pytest.mark.parametrize("options", [[], ["-dryRun"]], ids=["write", "dry"])
@pytest.mark.parametrize("energy", ["nan", "inf", "-inf"])
def test_energy_that_is_not_finite_ends_the_program(ioc, tmp_path, energy, options):
  ioc.set("S92ID:DSID:EnergyM", energy)
  result = ioc.run(PROGRAM, *_arguments(tmp_path, ioc), *options, check=False)
  assert result.returncode == 1 and f"the value of S92ID:DSID:EnergyM is {energy}" in result.stderr, result.stderr
  assert result.stdout == ""
  assert ioc.offsets() == [UNTOUCHED] * 2


def test_energy_of_an_unused_device_is_not_checked(ioc, tmp_path):
  ioc.set("S91ID:DSID:EnergyM", "nan")
  ioc.run(PROGRAM, *_arguments(tmp_path, ioc))
  assert ioc.offsets() == _expected()


def test_clipped_offset_stops_before_another_correction(ioc, tmp_path):
  target = ioc.offset("S91A:P1")
  ioc.set(target + ".DRVH", 10)
  try:
    args = _arguments(tmp_path, ioc, [(91, 1, 0)], rows={"S91A:P1": (15,)}, devices=("S91ID:USID",))
    result = ioc.run(PROGRAM, *args, "-infiniteLoop", "-interval=0.2", check=False, timeout=5)
    assert result.returncode == 1 and target in result.stderr and "read back 10" in result.stderr
    assert ioc.offsets() == [10, UNTOUCHED]
  finally:
    ioc.set(target + ".DRVH", 0)


def test_response_that_is_not_finite_ends_the_program(ioc, tmp_path):
  """The first BPM is fine, but must not be written without the second one."""
  rows = {"S91A:P1": RESPONSE["S91A:P1"], "S91A:P2": (1, 1, float("nan"), 1)}
  result = ioc.run(PROGRAM, *_arguments(tmp_path, ioc, rows=rows), check=False)
  assert result.returncode == 1 and f"{ioc.prefix}S91A:P2 is nan" in result.stderr, result.stderr
  assert ioc.offsets() == [UNTOUCHED] * 2


@pytest.mark.parametrize("options", [["-interval=0.001"], ["-infiniteLoop", "-interval=0.2"]], ids=["one step", "loop"])
def test_refused_write_ends_the_program(ioc, tmp_path, options):
  refused = ioc.offset("S91A:P1")
  ioc.set(f"{refused}.DISP", 1)
  try:
    result = ioc.run(PROGRAM, *_arguments(tmp_path, ioc), *options, check=False)
  finally:
    ioc.set(f"{refused}.DISP", 0)
  assert result.returncode == 1 and f"write request failed ({refused})" in result.stderr, result.stderr
  assert ioc.offsets() == [UNTOUCHED, _expected()[1]]


@pytest.mark.parametrize("options,message", [
  (["-beamEnergy=high"], "Invalid value provided for beamEnergy"), (["-beamEnergy"], "invalid -beamEnergy syntax"),
  (["-beamEnergy=0"], "must be greater than zero"), (["-beamEnergy=-6"], "must be greater than zero"),
  (["-beamEnergy=nan"], "Invalid value provided for beamEnergy"), (["-steps=0"], "invalid -steps syntax"), (["-interval=0"], "invalid -interval syntax"),
  (["-pendIOtime=-1"], "invalid -pendIOtime syntax"), (["-IDsectorFile"], "invalid -IDsectorFile syntax"),
  (["-runControl=description=test"], "bad -runControlPV syntax"),
  (["-runControl=pv=unused"], "description should not be null"), (["second.sdds"], "Too many filenames"),
  (["-IDsectorFile=absent.sdds"], "absent.sdds"),
], ids=lambda value: " ".join(value) if isinstance(value, list) else "")
def test_invalid_command_line(ioc, tmp_path, options, message):
  result = ioc.run(PROGRAM, *_arguments(tmp_path, ioc), *options, check=False)
  assert result.returncode == 1
  assert message in result.stdout + result.stderr, result.stdout + result.stderr
  assert ioc.offsets() == [UNTOUCHED] * 2


def test_response_file_is_required(ioc, tmp_path):
  _, sectors, _ = _arguments(tmp_path, ioc)
  result = ioc.run(PROGRAM, sectors, check=False)
  assert result.returncode == 1 and "no response filename" in result.stderr
  assert "responseFile" in ioc.run(PROGRAM, check=False).stderr


# --- Run control ---------------------------------------------------------------------------------

@contextmanager
def _run_controlled(ioc, run_control, tmp_path, *options, **response):
  """Start the program with run control and yield (process, log)."""
  env = dict(ioc.env, EPICS_CA_ADDR_LIST=f"{run_control.address} {ioc.env['EPICS_CA_ADDR_LIST']}")
  option = f"-runControl=pv={run_control.name},pingTimeout=20,pingTimeInterval=0.5,description=dispersion"
  with _running(SimpleNamespace(env=env), tmp_path, PROGRAM, *_arguments(tmp_path, ioc, **response), option, *options) as running:
    yield running


def _steps(log):
  return log.read_text().count("Step ")


def test_offsets_are_written_with_run_control(ioc, run_control, tmp_path):
  for energy in (6, -18): # the record would refuse the second run if it was not released
    ioc.set("S91ID:USID:EnergyM", energy)
    with _run_controlled(ioc, run_control, tmp_path, "-steps=2", "-interval=0.2") as (process, log):
      assert process.wait(timeout=20) == 0, log.read_text()
    assert log.read_text() == ""
    assert ioc.offsets() == _expected(dict(ENERGY, **{"S91ID:USID": energy}))
  assert run_control.get("DESC") == "dispersion"
  assert run_control.get("MSG") == "Iterations started"
  assert float(run_control.get("SEM")) == 1


def test_dry_run_loops_with_run_control(ioc, run_control, tmp_path):
  with _run_controlled(ioc, run_control, tmp_path, "-dryRun", "-steps=3", "-interval=0.2", "-verbose") as (process, log):
    assert process.wait(timeout=20) == 0, log.read_text()
  assert _steps(log) == 3
  assert log.read_text().count("pretending writing Offset4C pvs done") == 3
  assert ioc.offsets() == [UNTOUCHED] * 2
  assert float(run_control.get("SEM")) == 1


def test_run_control_pauses_and_aborts_the_program(ioc, run_control, tmp_path):
  def set_field(field, value):
    run_control._client("cavput", f"-list={run_control.name}.{field}={value}", "-pendIoTime=2")

  with _run_controlled(ioc, run_control, tmp_path, "-infiniteLoop", "-interval=0.2", "-verbose") as (process, log):
    _eventually(lambda: ioc.offsets() == _expected(), log)
    set_field("SUSP", 1)
    time.sleep(0.5)
    paused = _steps(log)
    time.sleep(1)
    assert _steps(log) == paused
    ioc.set("S91ID:USID:EnergyM", 60)
    set_field("SUSP", 0)
    _eventually(lambda: ioc.offsets() == _expected(dict(ENERGY, **{"S91ID:USID": 60})), log)
    set_field("ABRT", 1)
    assert process.wait(timeout=10) == 1, log.read_text()
    assert "aborted" in log.read_text()
  assert float(run_control.get("SEM")) == 1


@pytest.mark.parametrize("fault", ["energy", "column", "PV"])
def test_run_control_is_released_after_an_error(ioc, run_control, tmp_path, fault):
  if fault == "energy":
    ioc.set("S91ID:USID:EnergyM", "nan")
  arguments = {"energy": {}, "column": {"devices": ("S91ID:USID",)}, "PV": {"rows": {"absent": (1, 1, 1, 1)}}}[fault]
  with _run_controlled(ioc, run_control, tmp_path, "-steps=2", "-interval=0.2", **arguments) as (process, log):
    assert process.wait(timeout=20) == 1
  assert float(run_control.get("SEM")) == 1, log.read_text()
  assert ioc.offsets() == [UNTOUCHED] * 2


def test_loss_of_run_control_ends_the_program(ioc, run_control, tmp_path):
  with _run_controlled(ioc, run_control, tmp_path, "-infiniteLoop", "-interval=0.5", "-verbose") as (process, log):
    _eventually(lambda: ioc.offsets() == _expected(), log)
    steps = _steps(log)
    run_control.process.kill()
    assert process.wait(timeout=20) == 1, log.read_text()
  assert "communications error with run control record" in log.read_text()
  # Without a pause between steps there would be thousands.
  assert _steps(log) - steps < 20
