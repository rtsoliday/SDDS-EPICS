"""sddslogTurnByTurnDAQ and sddswget must not wait for a PVAccess answer that will never come.

These programs do not read through pvaSDDS.cc, see test_fix_lost_answers.py for the others.
"""

from __future__ import annotations

import os
import socket
import struct
import threading
import time

import pytest

from conftest import _invoke, _sdds_executable
from test_fix_unsafe_values import _eventually, _table
from test_logger_files import _pages
from test_release_workflows import _running

TURNS = "S-DAQTBT:TurnsOnSrInjection"
X = [0.5, 1.5, 2.5]
# Reads wait for -pendIOtime, but at least this long. See GetAnswerTimeLimit.
SHORTEST_LIMIT = 5
LOST = 'did not respond to a "get" request'


def _size(number):
  assert number < 254
  return bytes([number])


def _string(text):
  return _size(len(text)) + text.encode()


class PVAServer:
  """A small PVAccess server on the loopback interface. The test decides when it answers.

  softIocPVA can't be used here: it adds structures to all PVs, and sddslogTurnByTurnDAQ only
  stores scalars and arrays. It also can't hold back a single answer.
  """

  TYPES = {int: (0x22, "i"), float: (0x43, "d")}

  def __init__(self):
    self.requests = 0 # readings that clients have asked for
    self.channels = 0 # channels that clients have created, also after an interruption
    self.held = 0 # number of the request that is not answered before release is set
    self.release = threading.Event()
    self.connections = []
    self.udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    self.udp.bind(("127.0.0.1", 0))
    self.tcp = socket.create_server(("127.0.0.1", 0))
    self.env = dict(os.environ, EPICS_PVA_AUTO_ADDR_LIST="NO", EPICS_PVA_ADDR_LIST="127.0.0.1:%d" % self.udp.getsockname()[1])
    for function in (self._search, self._accept):
      threading.Thread(target=function, daemon=True).start()

  def close(self):
    self.udp.close()
    self.tcp.close()
    self.drop()

  def drop(self):
    """End all connections. The server can be found again at once."""
    for connection in self.connections:
      try:
        connection.shutdown(socket.SHUT_RDWR)
      except OSError:
        pass # the client has ended it
      connection.close()
    self.connections = []
    self.release.set()

  def fields(self, name):
    if name == TURNS:
      return {"turn": self.requests, "x": X}
    return {"noValue": {"other": X}, "one": {"value": X}, "two": {"value": X[:2]}}.get(name)

  def _search(self):
    while True:
      try:
        data, client = self.udp.recvfrom(65536)
      except ConnectionResetError:
        continue # Windows reports here that a client has ended
      except OSError:
        return
      order = ">" if data[2] & 0x80 else "<"
      port, protocols = struct.unpack_from(order + "HB", data, 32)
      position = 35
      for _ in range(protocols):
        position += 1 + data[position]
      count, = struct.unpack_from(order + "H", data, position)
      position += 2
      for _ in range(count):
        number, length = struct.unpack_from(order + "iB", data, position)
        name = data[position + 5:position + 5 + length].decode()
        position += 5 + length
        if self.fields(name):
          answer = (bytes(12) + data[8:12] + bytes(16) + struct.pack(order + "H", self.tcp.getsockname()[1]) +
                    _string("tcp") + b"\x01" + struct.pack(order + "Hi", 1, number))
          self.udp.sendto(struct.pack(order + "BBBBi", 0xCA, 2, 0x40 | data[2] & 0x80, 4, len(answer)) + answer, (client[0], port))

  def _accept(self):
    while True:
      try:
        connection, _ = self.tcp.accept()
      except OSError:
        return
      self.connections.append(connection)
      threading.Thread(target=self._serve, args=(connection,), daemon=True).start()

  def _serve(self, connection):
    names = {}

    def send(command, payload):
      connection.sendall(struct.pack("<BBBBi", 0xCA, 2, 0x40, command, len(payload)) + payload)

    try:
      stream = connection.makefile("rb")
      connection.sendall(struct.pack("<BBBBi", 0xCA, 2, 0x41, 2, 0)) # all messages are little endian
      send(1, struct.pack("<ih", 0x4000, 0x7fff) + _size(1) + _string("anonymous"))
      while True:
        header = stream.read(8)
        if len(header) < 8:
          return
        _, _, flags, command, size = struct.unpack("<BBBBi", header)
        if flags & 1:
          continue # a control message
        payload = stream.read(size)
        if command == 1: # the connection is valid
          send(9, b"\xff")
        elif command == 2: # echo
          send(2, payload)
        elif command == 7: # create a channel
          number, length = struct.unpack_from("<iB", payload, 2)
          names[number] = payload[7:7 + length].decode()
          self.channels += 1
          send(7, struct.pack("<ii", number, number) + b"\xff")
        elif command == 10: # get
          number, request, kind = struct.unpack_from("<iiB", payload)
          start = struct.pack("<iB", request, kind) + b"\xff"
          if kind & 8:
            send(10, start + self._description(self.fields(names[number])))
            continue
          self.requests += 1
          answer = start + b"\x01\x01" + self._values(self.fields(names[number]))
          if self.requests == self.held:
            self.release.wait()
          send(10, answer)
    except OSError:
      pass # the connection has ended

  def _description(self, fields):
    text = b"\x80" + _string("") + _size(len(fields))
    for name, value in fields.items():
      array = isinstance(value, list)
      text += _string(name) + bytes([self.TYPES[type(value[0] if array else value)][0] | 8 * array])
    return text

  def _values(self, fields):
    text = b""
    for value in fields.values():
      if isinstance(value, list):
        text += _size(len(value))
      else:
        value = [value]
      text += struct.pack(f"<{len(value)}{self.TYPES[type(value[0])][1]}", *value)
    return text


@pytest.fixture
def server():
  instance = PVAServer()
  try:
    yield instance
  finally:
    instance.close()


# --- sddslogTurnByTurnDAQ -----------------------------------------------------------------------

def _logger(server, tmp_path, *options):
  return _running(server, tmp_path, "sddslogTurnByTurnDAQ", tmp_path / "turns.sdds", *options)


def _check_pages(tmp_path, turns):
  """Each page has the values of one reading."""
  path = tmp_path / "turns.sdds"
  result = _invoke([str(_sdds_executable("sdds2stream")), str(path), "-parameters=turn"], dict(os.environ))
  assert result.returncode == 0, result.stderr
  assert list(map(int, result.stdout.split())) == turns
  assert _pages(path) == len(turns)
  assert _table(path, "x") == [(x,) for x in X] * len(turns)


def test_turn_logger_ends_after_the_last_step(server, tmp_path):
  """On Windows, it saved the data, but it never ended."""
  with _logger(server, tmp_path, "-sampleInterval=0.1", "-steps=5") as (process, log):
    assert process.wait(timeout=20) == 0, log.read_text()
  _check_pages(tmp_path, [1, 2, 3, 4, 5])


@pytest.mark.parametrize("reading", [1, 4])
def test_turn_logger_ends_after_a_lost_request(server, tmp_path, reading):
  """The time limit is much longer, so only the end of the connection can end the program."""
  server.held = reading
  with _logger(server, tmp_path, "-sampleInterval=0.1", "-steps=100", "-pendIOtime=60") as (process, log):
    _eventually(lambda: server.requests == reading, log)
    server.drop()
    _eventually(lambda: LOST in log.read_text(), log, timeout=15)
    assert process.wait(timeout=10) == 1
  if reading > 1:
    _check_pages(tmp_path, list(range(1, reading)))


def test_turn_logger_ends_if_the_server_hangs(server, tmp_path):
  server.held = 3
  with _logger(server, tmp_path, "-sampleInterval=0.1", "-steps=100", "-pendIOtime=1") as (process, log):
    _eventually(lambda: LOST in log.read_text(), log, timeout=3 * SHORTEST_LIMIT)
    assert process.wait(timeout=10) == 1
  _check_pages(tmp_path, [1, 2])


def test_turn_logger_waits_for_a_slow_server(server, tmp_path):
  """This is longer than -pendIOtime, which is often set for the connections only."""
  server.held = 2
  with _logger(server, tmp_path, "-sampleInterval=0.1", "-steps=3", "-pendIOtime=1") as (process, log):
    _eventually(lambda: server.requests == 2, log)
    time.sleep(SHORTEST_LIMIT - 2)
    server.release.set()
    assert process.wait(timeout=20) == 0, log.read_text()
  _check_pages(tmp_path, [1, 2, 3])


def test_turn_logger_goes_on_after_an_interruption_between_two_readings(server, tmp_path):
  with _logger(server, tmp_path, "-sampleInterval=8", "-steps=2") as (process, log):
    _eventually(lambda: server.requests == 1, log)
    time.sleep(0.5) # the program receives the values
    server.drop()
    _eventually(lambda: server.channels == 2, log)
    assert server.requests == 1, "the interruption was too long for this test"
    assert process.wait(timeout=20) == 0, log.read_text()
  _check_pages(tmp_path, [1, 2])


# --- sddswget -----------------------------------------------------------------------------------

def _waveforms(server, tmp_path, names, *options):
  return _running(server, tmp_path, "sddswget", f"-PVnames={names}", tmp_path / "waves.sdds", "-provider=pva", *options)


def test_waveforms_are_read(server, tmp_path):
  with _waveforms(server, tmp_path, "one,two") as (process, log):
    assert process.wait(timeout=20) == 0, log.read_text()
  assert _table(tmp_path / "waves.sdds", "Index,Waveform") == [(0, 0.5), (1, 1.5), (2, 2.5), (0, 0.5), (1, 1.5)]


@pytest.mark.parametrize("request_number,missing", [(1, ["one", "two"]), (2, ["two"])])
def test_waveform_reader_ends_after_a_lost_request(server, tmp_path, request_number, missing):
  server.held = request_number
  with _waveforms(server, tmp_path, "one,two", "-pendIOtime=60") as (process, log):
    _eventually(lambda: server.requests == request_number, log)
    time.sleep(0.5) # the program receives the values of the first PV
    server.drop()
    assert process.wait(timeout=15) == 1, log.read_text()
  assert [line for line in log.read_text().splitlines() if line] == [f'error: {name} {LOST.replace(" a ", " the ")}' for name in missing]


def test_waveform_reader_ends_if_the_server_hangs(server, tmp_path):
  server.held = 2
  with _waveforms(server, tmp_path, "one,two", "-pendIOtime=1") as (process, log):
    assert process.wait(timeout=3 * SHORTEST_LIMIT) == 1, log.read_text()
  assert f'error: two {LOST.replace(" a ", " the ")}' in log.read_text()


def test_waveform_reader_rejects_a_pv_without_a_value(server, tmp_path):
  with _waveforms(server, tmp_path, "one,noValue") as (process, log):
    assert process.wait(timeout=20) == 1, log.read_text()
  assert "noValue did not return a scalar array" in log.read_text()
