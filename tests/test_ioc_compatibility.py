"""Native PVA waveform reads and CA/PVA subscription recovery using a local IOC.

PVA array types that softIocPVA cannot serve are covered without an IOC by the
test-only pvaWaveformTest program.

EPICS_BASE selects the built Base used to run softIocPVA, and EPICS_HOST_ARCH
its bin directory when several are built. Client binaries are selected through
the normal SDDS_EPICS_BIN_DIR test setting.
"""
import csv
import json
import os
import re
import socket
import subprocess
import time
from pathlib import Path
import pytest
from conftest import _binary_directory, _executable, _invoke, _sdds_executable
ROOT = Path(__file__).resolve().parents[1]
CLIENT = _binary_directory()
EXE = '.exe' if os.name == 'nt' else ''
# rsrv prints this line under each channel in casr(3) (caservertask.c).
CA_SUBSCRIPTION = re.compile(r'#\s*on eventq=\s*[1-9]')
# GUARDED is rewritten by IOC.set_guarded_read to revoke read access at runtime.
ACCESS_RULES = 'ASG(DEFAULT) {{ RULE(1, WRITE) }}\nASG(NOREAD)\nASG(GUARDED){guarded}\n'

def free_ports(count):
  """Return distinct localhost ports that are currently free for both TCP and UDP."""
  ports = []
  while len(ports) < count:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as tcp, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
      tcp.bind(('127.0.0.1', 0))
      candidate = tcp.getsockname()[1]
      try:
        udp.bind(('127.0.0.1', candidate))
      except OSError:
        continue
    if candidate not in ports:
      ports.append(candidate)
  return ports

def epics_bin(base):
  """Return the Base bin directory holding softIocPVA, or None."""
  arch = os.environ.get('EPICS_HOST_ARCH')
  candidates = [base / 'bin' / arch] if arch else sorted((base / 'bin').glob('*'))
  return next((directory for directory in candidates if (directory / f'softIocPVA{EXE}').is_file()), None)

class IOC:

  def __init__(self, bin_dir, directory):
    self.directory = directory
    self.bin_dir = bin_dir
    self.prefix = f'compat:{os.getpid()}:'
    ca, pva, broadcast, repeater = free_ports(4)
    self.env = dict(
      os.environ,
      EPICS_BASE=str(bin_dir.parents[1]),
      EPICS_CA_AUTO_ADDR_LIST='NO',
      EPICS_CA_ADDR_LIST=f'127.0.0.1:{ca}',
      EPICS_CA_SERVER_PORT=str(ca),
      EPICS_CAS_INTF_ADDR_LIST='127.0.0.1',
      EPICS_CA_REPEATER_PORT=str(repeater),
      EPICS_CAS_AUTO_BEACON_ADDR_LIST='NO',
      EPICS_CAS_BEACON_ADDR_LIST=f'127.0.0.1:{repeater}',
      EPICS_CA_MAX_ARRAY_BYTES='2000000',
      EPICS_CAS_MAX_ARRAY_BYTES='2000000',
      EPICS_PVA_AUTO_ADDR_LIST='NO',
      EPICS_PVA_ADDR_LIST=f'127.0.0.1:{broadcast}',
      EPICS_PVAS_INTF_ADDR_LIST='127.0.0.1',
      EPICS_PVAS_SERVER_PORT=str(pva),
      EPICS_PVAS_BROADCAST_PORT=str(broadcast),
      EPICS_PVAS_AUTO_BEACON_ADDR_LIST='NO',
    )
    records = [
      'record(ao,"$(P)double") { field(PREC,"6") field(EGU,"volts") field(HOPR,"100") field(LOPR,"-100") field(HIHI,"90") field(HHSV,"MAJOR") }',
      'record(longout,"$(P)integer") {}',
      'record(stringout,"$(P)text") {}',
      'record(mbbo,"$(P)enum") { field(ZRST,"OFF") field(ONST,"ON") field(TWST,"AUTO") }',
      # The text "1" is the label of state 0 and the number of state 1.
      'record(mbbo,"$(P)gain") { field(ZRST,"1") field(ONST,"2") field(TWST,"5") }',
      'record(int64out,"$(P)int64") {}',
      'record(waveform,"$(P)large") { field(FTVL,"DOUBLE") field(NELM,"100000") }',
      # Every IOC restart resets this record to 123.
      'record(ao,"$(P)preset") { field(VAL,"123") }',
      'record(ao,"$(P)secret") { field(ASG,"NOREAD") }',
      'record(ao,"$(P)guarded") { field(ASG,"GUARDED") }',
    ]
    for ft in ('CHAR', 'SHORT', 'USHORT', 'LONG', 'FLOAT', 'DOUBLE', 'STRING'):
      records.append(f'record(waveform,"$(P)wave{ft}") {{ field(FTVL,"{ft}") field(NELM,"16") }}')
    records.append('record(waveform,"$(P)waveINT64") { field(FTVL,"INT64") field(NELM,"16") }')
    self.db = directory / 'records.db'
    self.db.write_text('\n'.join(records) + '\n')
    self.acf = directory / 'access.acf'
    self.acf.write_text(ACCESS_RULES.format(guarded=' { RULE(1, WRITE) }'))
    self.log = (directory / 'ioc.log').open('a+')
    self.repeater_log = (directory / 'repeater.log').open('a+')
    self.repeater = subprocess.Popen([str(bin_dir / f'caRepeater{EXE}')], env=self.env, stdout=self.repeater_log, stderr=self.repeater_log)
    self.process = None

  def run(self, program, *args, check=True, timeout=15):
    binary = program if isinstance(program, Path) else CLIENT / program
    command = [str(binary), *map(str, args)]
    result = _invoke(command, self.env, timeout)
    if check:
      assert result.returncode == 0, f'{command}: {result.stdout}\n{result.stderr}'
    return result

  def pv(self, name):
    return self.prefix + name

  def put(self, name, value, provider='ca'):
    return self.run('cavput', f'-list={self.pv(name)}={value}', f'-provider={provider}', '-pendIoTime=3')

  def get(self, name, provider='ca', *args):
    return self.run('cavget', f'-list={self.pv(name)}', f'-provider={provider}', '-pendIoTime=3', *args).stdout.strip()

  def start(self):
    command = [str(self.bin_dir / f'softIocPVA{EXE}'), '-a', str(self.acf), '-m', f'P={self.prefix}', '-d', str(self.db)]
    self.process = subprocess.Popen(command, env=self.env, stdin=subprocess.PIPE, stdout=self.log, stderr=self.log, text=True)
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
      assert self.process.poll() is None, 'IOC stopped during startup'
      result = self.run('cavget', f"-list={self.pv('double')}", '-pendIoTime=0.2', check=False, timeout=3)
      if result.returncode == 0 and result.stdout.strip():
        return
      time.sleep(0.1)
    pytest.fail('IOC startup timed out')

  def ensure_running(self):
    """Restart the shared IOC if a test stopped it, so later tests see a live server."""
    if self.process is None or self.process.poll() is not None:
      self.start()

  def shell(self, command):
    self.process.stdin.write(command + '\n')
    self.process.stdin.flush()

  def set_guarded_read(self, readable):
    """Grant or revoke all access to the guarded record and reload the access rules."""
    self.acf.write_text(ACCESS_RULES.format(guarded=' { RULE(1, WRITE) }' if readable else ''))
    self.shell('asInit')

  def wait_for_ca_monitor(self, process):
    """Wait for casr to show the restored CA event subscription."""
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
      assert process.poll() is None, "cawait exited before its CA monitor was restored"
      offset = (self.directory / 'ioc.log').stat().st_size
      self.shell('casr(3)')
      time.sleep(.2)
      report = (self.directory / 'ioc.log').read_text()[offset:]
      if CA_SUBSCRIPTION.search(report):
        # Allow cawait to consume the initial value before asking for a change.
        time.sleep(.3)
        return
    pytest.fail("CA subscription was not restored after IOC restart (no '# on eventq=' line in casr(3) output)")

  def stop(self):
    if self.process and self.process.poll() is None:
      self.process.terminate()
      self.process.wait(timeout=10)

@pytest.fixture(scope='module')
def ioc(tmp_path_factory):
  base = Path(os.environ.get('EPICS_BASE', ROOT.parent / 'epics-base')).resolve()
  bin_dir = epics_bin(base)
  if bin_dir is None:
    pytest.skip('native PVA/reconnect tests require a built softIocPVA; set EPICS_BASE (and EPICS_HOST_ARCH)')
  instance = IOC(bin_dir, tmp_path_factory.mktemp('native_ioc'))
  try:
    instance.start()
    yield instance
  finally:
    instance.stop()
    instance.repeater.terminate()
    instance.repeater.wait(timeout=5)
    instance.log.close()
    instance.repeater_log.close()

@pytest.mark.parametrize('provider', ['ca', 'pva'])
def test_scalar_string_enum_and_metadata(ioc, provider):
  for name, value in (('double', '12.375'), ('integer', '-1234567')):
    ioc.put(name, value, provider)
    assert float(ioc.get(name, provider)) == pytest.approx(float(value))
  for text in ('', 'x', 'spaces and punctuation !?', 'X' * 39):
    ioc.put('text', text, provider)
    assert ioc.get('text', provider, '-noQuotes') == text
  for index, label in enumerate(('OFF', 'ON', 'AUTO')):
    ioc.put('enum', label, provider)
    assert ioc.get('enum', provider) == label
    assert int(ioc.get('enum', provider, '-numerical')) == index
  info = ioc.get('double', provider, '-info')
  assert 'Element Count:' in info and 'Native Data Type:' in info

@pytest.mark.parametrize('native,sdds_type,values', [('CHAR', 'short', [0, 1, 127, 255]), ('SHORT', 'short', [-32768, -1, 0, 32767]), ('LONG', 'long', [-2147483648, -1, 0, 2147483647]), ('FLOAT', 'float', [-12.5, 0, 0.125, 65536]), ('DOUBLE', 'double', [-12.5, 0, 0.125, 1000000000000.0]), ('STRING', 'string', ['a', 'hello world', 'X' * 39, 'last'])])
def test_native_waveform_types(ioc, tmp_path, native, sdds_type, values):
  source = tmp_path / 'wave.sdds'
  source.write_text('SDDS1\n&parameter name=WaveformPV, type=string, fixed_value="' + ioc.pv('wave' + native) + '", &end\n&column name=Waveform, type=' + sdds_type + ', &end\n&data mode=ascii, no_row_counts=1, &end\n' + '\n'.join((json.dumps(v) if isinstance(v, str) else str(v) for v in values)) + '\n')
  ioc.run('sddswput', source, '-pendIOtime=3')
  saved = tmp_path / 'native-pva.sdds'
  ioc.run('sddswget', saved, f"-PVnames={ioc.pv('wave' + native)}", '-provider=pva', '-pendIOtime=3')
  text = source.read_text()
  source.write_text(text[:text.index('&data')] + '&data mode=ascii, no_row_counts=1, &end\n' + ('"cleared"\n' if sdds_type == 'string' else '0\n'))
  ioc.run('sddswput', source, '-pendIOtime=3')
  ioc.run('sddswput', saved, '-pendIOtime=3')
  # Restore the PVA-produced file before checking both protocol readbacks.
  for provider in ('ca', 'pva'):
    fields = next(csv.reader([ioc.get('wave' + native, provider)]))
    assert int(fields[0]) == len(values)
    output = fields[1:]
    if sdds_type == 'string':
      assert output == values
    elif native == 'CHAR':
      assert [int(v) & 255 for v in output] == values
    else:
      assert list(map(float, output)) == pytest.approx(values)

@pytest.mark.parametrize('count', [1, 3, 8191, 8192, 8193, 100000])
def test_array_counts_and_extended_messages(ioc, tmp_path, count):
  values = [i % 97 - 48 + 0.25 for i in range(count)]
  source = tmp_path / 'large.sdds'
  source.write_text('SDDS1\n&parameter name=WaveformPV, type=string, fixed_value="' + ioc.pv('large') + '", &end\n&column name=Waveform, type=double, &end\n&data mode=ascii, no_row_counts=1, &end\n' + '\n'.join(map(str, values)) + '\n')
  ioc.run('sddswput', source, '-pendIOtime=5', timeout=30)
  for provider in ('ca', 'pva'):
    fields = next(csv.reader([ioc.get('large', provider)]))
    assert int(fields[0]) == count
    actual = fields[1:]
    assert list(map(float, actual)) == pytest.approx(values)
  pva_output = tmp_path / 'pva.sdds'
  ioc.run('sddswget', pva_output, f"-PVnames={ioc.pv('large')}", '-provider=pva', '-pendIOtime=5', timeout=30)
  pva_result = ioc.run(_sdds_executable('sdds2stream'), pva_output, '-columns=Waveform', timeout=30)
  assert list(map(float, pva_result.stdout.split())) == pytest.approx(values)
  output = tmp_path / 'ca.sdds'
  ioc.run('sddswget', output, f"-PVnames={ioc.pv('large')}", '-provider=ca', '-pendIOtime=5', timeout=30)
  result = ioc.run(_sdds_executable('sdds2stream'), output, '-columns=Waveform', timeout=30)
  actual = list(map(float, result.stdout.split()))
  assert len(actual) == 100000
  assert actual[:count] == pytest.approx(values)

def test_sddswget_native_pva_waveform(ioc, tmp_path):
  source = tmp_path / 'pva-wave.sdds'
  source.write_text('SDDS1\n&parameter name=WaveformPV, type=string, fixed_value="' + ioc.pv('waveDOUBLE') + '", &end\n&column name=Waveform, type=double, &end\n&data mode=ascii, no_row_counts=1, &end\n1\n2\n3\n4\n')
  ioc.run('sddswput', source, '-pendIOtime=3')
  output = tmp_path / 'pva.sdds'
  ioc.run('sddswget', output, f"-PVnames={ioc.pv('waveDOUBLE')}", '-provider=pva', '-pendIOtime=3')
  result = ioc.run(_sdds_executable('sdds2stream'), output, '-columns=Waveform')
  assert list(map(float, result.stdout.split())) == pytest.approx([1, 2, 3, 4])

@pytest.mark.parametrize('provider', ['ca', 'pva'])
@pytest.mark.parametrize('restart', [False, True], ids=['live', 'restart'])
@pytest.mark.parametrize('criterion', ['equal', 'sameAs', 'changed', 'monitor', 'not'])
def test_subscription_delivery_and_ioc_reconnection(ioc, tmp_path, provider, restart, criterion):
  name = 'text' if criterion == 'sameAs' else 'double'
  ioc.put(name, 'initial' if name == 'text' else '7' if criterion == 'changed' else '0')
  condition = {'equal': 'equal=123', 'sameAs': 'sameAs=ready', 'changed': 'changed', 'monitor': 'monitor', 'not': 'equal=0'}[criterion]
  with (tmp_path / 'monitor.out').open('w+') as out, (tmp_path / 'monitor.err').open('w+') as err:
    command = [str(CLIENT / 'cawait'), f'-waitFor={ioc.pv(name)},{condition}', f'-provider={provider}', '-timeLimit=25', '-totalTimeLimit=25', '-repeat=1', '-emit=event=COMPAT_EVENT,timeout=COMPAT_TIMEOUT']
    if criterion == 'not':
      command.append('-not')
    process = subprocess.Popen(command, env=ioc.env, stdout=out, stderr=err, text=True)
    try:
      time.sleep(1)
      assert process.poll() is None, 'monitor exited before a change'
      if restart:
        ioc.stop()
        time.sleep(1)
        assert process.poll() is None, 'monitor exited or evaluated stale data during the outage'
        ioc.start()
        if provider == 'ca':
          ioc.wait_for_ca_monitor(process)
        else:
          time.sleep(1)
        assert process.poll() is None, 'initial reconnect value incorrectly triggered the event'
      ioc.put(name, 'ready' if name == 'text' else '123')
      process.wait(timeout=30)
      out.seek(0)
      err.seek(0)
      stdout, stderr = (out.read(), err.read())
      assert process.returncode == 0 and 'COMPAT_EVENT' in stdout and ('COMPAT_TIMEOUT' not in stdout), (stdout, stderr)
    finally:
      if process.poll() is None:
        process.terminate()
        process.wait(timeout=5)
      ioc.ensure_running()

@pytest.mark.parametrize('provider', ['ca', 'pva'])
def test_disconnected_monitor_honors_timeout(ioc, tmp_path, provider):
  ioc.put('double', '0')
  with (tmp_path / 'timeout.out').open('w+') as out, (tmp_path / 'timeout.err').open('w+') as err:
    command = [str(CLIENT / 'cawait'), f"-waitFor={ioc.pv('double')},equal=123", f'-provider={provider}', '-timeLimit=3', '-totalTimeLimit=3', '-repeat=1', '-emit=event=EVENT,timeout=TIMEOUT']
    started = time.monotonic()
    process = subprocess.Popen(command, env=ioc.env, stdout=out, stderr=err, text=True)
    try:
      time.sleep(0.75)
      assert process.poll() is None
      ioc.stop()
      process.wait(timeout=8)
      out.seek(0)
      err.seek(0)
      assert process.returncode == 1 and out.read().strip() == 'TIMEOUT', err.read()
      assert 2.5 <= time.monotonic() - started < 8
    finally:
      if process.poll() is None:
        process.terminate()
        process.wait(timeout=5)
      ioc.ensure_running()

@pytest.mark.parametrize('name,value,criterion', [('double', '123', 'equal=123'), ('text', 'ready', 'sameAs=ready')])
def test_ca_initial_condition_with_interval_longer_than_timeout(ioc, name, value, criterion):
  ioc.put(name, value)
  result = ioc.run(
    'cawait', f'-waitFor={ioc.pv(name)},{criterion}', '-provider=ca',
    '-interval=2', '-timeLimit=1', '-repeat=1',
    '-emit=event=EVENT,timeout=TIMEOUT', check=False, timeout=5,
  )
  assert result.returncode == 0 and result.stdout.strip() == 'EVENT', (result.stdout, result.stderr)

# libca's own search schedule takes about 10 s to reconnect here, so only the
# PVA limit is short enough to fail if cawait waited a full interval to recheck.
@pytest.mark.parametrize('provider,limit', [('ca', 20), ('pva', 10)])
def test_reconnect_value_is_evaluated_before_the_next_interval(ioc, tmp_path, provider, limit):
  # The IOC is down at the first in-loop check (about one interval after start),
  # and its restart value (123) meets the condition; waiting another full
  # interval before rechecking would pass the PVA time limit. The outage is kept
  # short because this IOC sends no PVA beacons and pvAccess re-searches at
  # power-of-two multiples of ~0.24 s, so a long outage delays the reconnect.
  interval = 5
  ioc.put('preset', '0')
  with (tmp_path / 'preset.out').open('w+') as out, (tmp_path / 'preset.err').open('w+') as err:
    command = [str(CLIENT / 'cawait'), f"-waitFor={ioc.pv('preset')},equal=123", f'-provider={provider}', f'-interval={interval}', f'-timeLimit={limit}', f'-totalTimeLimit={limit}', '-repeat=1', '-emit=event=EVENT,timeout=TIMEOUT']
    started = time.monotonic()
    process = subprocess.Popen(command, env=ioc.env, stdout=out, stderr=err, text=True)
    try:
      time.sleep(max(0, started + interval - 0.5 - time.monotonic()))
      assert process.poll() is None, 'cawait exited before the restart'
      ioc.stop()
      time.sleep(max(0, started + interval + 0.5 - time.monotonic()))
      assert process.poll() is None, 'cawait exited during the outage'
      ioc.start()
      process.wait(timeout=limit + 5)
      out.seek(0)
      err.seek(0)
      assert process.returncode == 0 and out.read().strip() == 'EVENT', err.read()
    finally:
      if process.poll() is None:
        process.terminate()
        process.wait(timeout=5)
      ioc.ensure_running()

def test_ca_rejects_pv_without_read_access(ioc):
  result = ioc.run('cawait', f"-waitFor={ioc.pv('secret')},equal=1", '-provider=ca', '-timeLimit=20', '-repeat=1', check=False, timeout=10)
  assert result.returncode != 0 and 'no read access' in result.stderr, (result.stdout, result.stderr)

def test_ca_read_access_loss_warns_and_recovers(ioc, tmp_path):
  ioc.put('guarded', '0')
  with (tmp_path / 'guarded.out').open('w+') as out, (tmp_path / 'guarded.err').open('w+') as err:
    command = [str(CLIENT / 'cawait'), f"-waitFor={ioc.pv('guarded')},equal=123", '-provider=ca', '-timeLimit=25', '-totalTimeLimit=25', '-repeat=1', '-emit=event=EVENT,timeout=TIMEOUT']
    process = subprocess.Popen(command, env=ioc.env, stdout=out, stderr=err, text=True)
    try:
      time.sleep(1)
      assert process.poll() is None, 'cawait exited before access was revoked'
      ioc.set_guarded_read(False)
      deadline = time.monotonic() + 10
      while 'Read access denied' not in (tmp_path / 'guarded.err').read_text() and time.monotonic() < deadline:
        time.sleep(0.1)
      err.seek(0)
      assert 'Read access denied' in err.read(), 'revoked read access was not reported'
      assert process.poll() is None, 'cawait exited after read access was revoked'
      ioc.set_guarded_read(True)
      ioc.put('guarded', '123')
      process.wait(timeout=15)
      out.seek(0)
      err.seek(0)
      assert process.returncode == 0 and out.read().strip() == 'EVENT', err.read()
    finally:
      if process.poll() is None:
        process.terminate()
        process.wait(timeout=5)
      ioc.set_guarded_read(True)

@pytest.mark.parametrize('criterion', ['changed', 'monitor'])
def test_pva_reconnect_between_polls_establishes_new_baseline(ioc, tmp_path, criterion):
  interval = 8
  ioc.put('double', '7')
  with (tmp_path / 'reconnect.out').open('w+') as out, (tmp_path / 'reconnect.err').open('w+') as err:
    command = [str(CLIENT / 'cawait'), f"-waitFor={ioc.pv('double')},{criterion}", '-provider=pva', f'-interval={interval}', '-timeLimit=25', '-repeat=1', '-emit=event=EVENT,timeout=TIMEOUT']
    started = time.monotonic()
    process = subprocess.Popen(command, env=ioc.env, stdout=out, stderr=err, text=True)
    try:
      time.sleep(1)
      assert process.poll() is None, 'cawait exited before the restart'
      ioc.stop()
      ioc.start()
      # The complete outage, plus a second for the reconnect value, must fit
      # inside the first polling interval.
      assert time.monotonic() - started < interval - 1, 'IOC restart was too slow to occur between polls'
      time.sleep(max(0, started + interval + 1 - time.monotonic()))
      out.seek(0)
      err.seek(0)
      assert process.poll() is None, ('initial reconnect value triggered an event', out.read(), err.read())
      ioc.put('double', '123', 'pva')
      process.wait(timeout=15)
      out.seek(0)
      err.seek(0)
      assert process.returncode == 0 and out.read().strip() == 'EVENT', err.read()
    finally:
      if process.poll() is None:
        process.terminate()
        process.wait(timeout=5)
      ioc.ensure_running()

@pytest.mark.parametrize('waveforms,expected', [
  # (native type, sddswput column type, values) for each PV read together.
  ([('SHORT', 'short', [1, 2, 3, 4]), ('DOUBLE', 'double', [0.125, 0.25, 0.5, 1.0])], [1, 2, 3, 4, 0.125, 0.25, 0.5, 1.0]),
  # A shared short column would turn 65535 into -1; a shared unsigned one would wrap the negatives.
  ([('USHORT', 'long', [65535, 1, 0, 40000]), ('SHORT', 'short', [-1, -32768, 0, 5])], [65535, 1, 0, 40000, -1, -32768, 0, 5]),
  # A shared float column would round 16777217.
  ([('FLOAT', 'float', [0.5, 1.5, 2.5, 3.5]), ('LONG', 'long', [16777217, -16777217, 0, 1])], [0.5, 1.5, 2.5, 3.5, 16777217, -16777217, 0, 1]),
], ids=['short-double', 'ushort-short', 'float-long'])
def test_pva_waveform_numeric_type_promotion(ioc, tmp_path, waveforms, expected):
  for native, kind, values in waveforms:
    source = tmp_path / (native + '.sdds')
    source.write_text('SDDS1\n&parameter name=WaveformPV, type=string, fixed_value="' + ioc.pv('wave' + native) + '", &end\n&column name=Waveform, type=' + kind + ', &end\n&data mode=ascii, no_row_counts=1, &end\n' + '\n'.join(map(str, values)) + '\n')
    ioc.run('sddswput', source, '-pendIOtime=3')
  output = tmp_path / 'promoted.sdds'
  names = ','.join(ioc.pv('wave' + native) for native, _, _ in waveforms)
  ioc.run('sddswget', output, f'-PVnames={names}', '-provider=pva', '-pendIOtime=3')
  result = ioc.run(_sdds_executable('sdds2stream'), output, '-columns=Waveform')
  assert list(map(float, result.stdout.split())) == expected

def test_pva_waveform_conversions_for_types_softiocpva_cannot_serve():
  # Booleans and unsigned 64-bit arrays need no IOC; the program builds pvData arrays itself.
  result = _invoke([str(_executable('pvaWaveformTest'))], dict(os.environ))
  assert result.returncode == 0 and 'checks passed' in result.stdout, (result.stdout, result.stderr)

def _run_cawait(ioc, tmp_path, condition, action, *options):
  """Run a one-shot PVA cawait, perform action while it waits, and return (code, stdout, stderr)."""
  with (tmp_path / 'cawait.out').open('w+') as out, (tmp_path / 'cawait.err').open('w+') as err:
    command = [str(CLIENT / 'cawait'), f'-waitFor={condition}', '-provider=pva', '-timeLimit=10', '-totalTimeLimit=10', '-repeat=1', '-emit=event=EVENT,timeout=TIMEOUT', *options]
    process = subprocess.Popen(command, env=ioc.env, stdout=out, stderr=err, text=True)
    try:
      time.sleep(1)
      assert process.poll() is None, 'cawait exited before the update'
      action()
      process.wait(timeout=15)
      out.seek(0)
      err.seek(0)
      return process.returncode, out.read().strip(), err.read()
    finally:
      if process.poll() is None:
        process.terminate()
        process.wait(timeout=5)

def test_pva_monitor_accepts_string_pv(ioc, tmp_path):
  # monitor only counts updates, so it must not demand a numeric value.
  ioc.put('text', 'initial')
  code, stdout, stderr = _run_cawait(ioc, tmp_path, f"{ioc.pv('text')},monitor", lambda: ioc.put('text', 'updated', 'pva'))
  assert code == 0 and stdout == 'EVENT', (stdout, stderr)

def test_pva_evaluates_each_queued_update(ioc, tmp_path):
  # Both puts land inside one 2 s interval; the 123 pulse must be evaluated before the 0 that follows it.
  ioc.put('double', '0')
  def pulse():
    ioc.put('double', '123', 'pva')
    ioc.put('double', '0', 'pva')
  code, stdout, stderr = _run_cawait(ioc, tmp_path, f"{ioc.pv('double')},equal=123", pulse, '-interval=2')
  assert code == 0 and stdout == 'EVENT', (stdout, stderr)
