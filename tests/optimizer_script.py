"""Test setter and measurement script for sddsoptimize."""

from pathlib import Path
import subprocess
import sys


if __name__ == "__main__":
  if len(sys.argv) == 1:
    # The Windows optimizer reads the measurement from stderr.
    print(0, file=sys.stderr)
  elif sys.argv[1] == "report":
    message, stream, status = sys.argv[2:5]
    assert "-tagList" in sys.argv and "-valueList" in sys.argv
    output = sys.stdout if stream == "stdout" else sys.stderr
    output.write(Path(message).read_text())
    sys.exit(int(status))
  elif sys.argv[1] == "move":
    notes, cavput, pv = sys.argv[2:5]
    value = float(sys.argv[sys.argv.index("-valueList") + 1])
    with Path(notes).open("a") as record:
      record.write(f"{value!r}\n")
    subprocess.run([cavput, f"-list={pv}={value!r}", "-pendIoTime=3"], check=True)
  else:
    sys.exit("Unknown optimizer test mode")
