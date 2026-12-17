# SDDS-EPICS C/C++ Toolkit

SDDS-EPICS is a collection of command-line applications and libraries for
working with EPICS process variables and Self-Describing Data Set (SDDS)
files. The toolkit includes Channel Access (CA) and PVAccess (PVA) clients,
data loggers and monitors, save/restore and control applications, run-control
support, a distributed log daemon, and SDDS-configured PV servers.

The software is maintained by Accelerator Operations and Physics at the
Advanced Photon Source.

## Unreleased changes

- [`sddsoptimize`](doc/sddsoptimize.tex) checks each `-varScript` output line
  for the word `error` at the start, ignoring case and leading whitespace.
  It now catches `Error setting pv values` and accepts `0 errors`. A nonzero
  script exit status still stops the run.
- [`sumSignalLifetime`](doc/sumSignalLifetime.tex) fits beam lifetime from
  BPM sum signals between injections. Each contributing BPM needs a valid
  reading and at least one fresh sample in the fit since the previous check.
  It rejects nonfinite readings and fits. Each BPM contributes at most one
  value per bin to step detection, which needs at least half the valid BPMs.
  When too few BPMs qualify, the program skips the log row and PV write.
  Check the timestamp of the last value. With `-localTimeStamps`, every
  valid poll counts as a new sample.
- [`sddsApplyDispersionOffset`](doc/sddsApplyDispersionOffset.tex) is a new
  program that writes the orbit from insertion device energy loss to the
  `<bpm>:x:Offset4C` PVs. It stops without writing if an energy reading is
  missing, NaN or infinite, and stops if the run control record is lost.
  Each offset must be readable. An IOC that clips an offset stops the loop.
- [`sddsexperiment`](doc/sddsexperiment.tex) now leaves variable PVs alone
  on dry-run interruption and suppresses configured commands in dry runs.
  Knob settings are saved under the requested `column_name`. The separate
  `sddsvexperiment` command retains its documented system-call behavior.
- [`sddslogonchange`](doc/sddslogonchange.tex) saves pending events on an
  inhibit stop, including events collected during the initial wait.
- With `LOG_HOST` and an explicit service ID, the [logging client](doc/APSlogDaemon.tex)
  registers the source and tags directly with the named service. The ID
  must match the daemon. With just `LOG_HOST`, clients continue to use
  previously registered sources.
- A PV that gives no reply before the Channel Access timeout now counts as a
  read error in the monitors, loggers and feedforward programs. Its value is
  zero instead of the last one, and options such as `-onCAerror=exit` apply.
  `sddsfeedforward` and `sdds2dfeedforward` therefore hold their actuators when
  a test PV does not answer.
- `sddscontrollaw` and `sddspvacontrollaw` use every page of a waveform test
  file and end if the run control record is lost. A nonfinite required
  waveform element fails its test before despiking.
- `sddsfeedforward` and `sdds2dfeedforward` apply `ActuatorChangeLimit` to each
  actuator. Previously only one actuator of a group was checked.
- [`sddspermissive`](doc/sddspermissive.tex) raises its alarm for NaN values
  and for PVs that are not connected.
- [`sddswput`](doc/sddswput.tex) and [`sddscasr`](doc/sddscasr.tex) write
  unsigned and 64-bit integer waveforms correctly, and refuse values that the
  PV or Channel Access cannot represent. Ambiguous waveform types may
  require access to the record’s `.FTVL` field, or to the type field of an
  aSub argument, such as `.FTA`. If the type cannot be read, only the range that
  Channel Access reports is checked.
- [`sumSignalLifetime`](doc/sumSignalLifetime.tex) keeps running when an IOC is
  lost, and makes no updates until the trigger PV is back. It ignores samples
  with a wrong IOC time, which could crash it or give a wrong lifetime.
- [`sddscasr`](doc/sddscasr.tex) and
  [`sddspvasaverestore`](doc/sddspvasaverestore.tex) skip snapshot rows that
  hold no saved value, instead of writing `_NoConnection_` to the PV. `-unique`
  no longer leaves an empty row at the end of the file. Saves with `-numerical`
  are marked with the parameter `NumericalEnums`, so that a restore sets the
  state with that number and not a state whose label is that number. For older
  files, give `-numerical` to the restore too. `cavput -numerical` does the same.
- Scalar snapshots preserve integer digits beyond the precision of a double.
  Reading a large CA value may require the record's `.RTYP` and `.VAL` fields.
- `sddscasr` restores numbers with an exponent to 64-bit and other integer PVs,
  writes nothing with `-add` if a current value cannot be read, and keeps the
  values of waveforms of different types in one file. Its save daemon marks PVs
  that did not reply with `CAError` and goes on when an IOC is lost. Its restore
  daemon reads waveform files again for every restore.
- [`sddsexperiment`](doc/sddsexperiment.tex) and
  [`sddsvexperiment`](doc/sddsvexperiment.tex) stop a ramp when they are
  interrupted, instead of sending the remaining steps at once. They return the
  variable PVs to their original values even if the output file cannot be
  written. `delta_limit` now works with `relative_to_original`, `function` and
  several cycles; previously the ramp started from a wrong value.
- [`sddsoptimize`](doc/sddsoptimize.tex) moves knobs that have a `StepSize` to
  the requested value. Previously they could end far from it.
- [`squishPVs`](doc/squishPVs.tex) returns a corrector to its previous value
  after a trial step that was cut short by a limit or interrupted.
- [`sddslogger`](doc/sddslogger.tex) with `-append` no longer erases existing
  output files if another one is missing, or when it changes files within a
  day. Values stay in the right columns if an existing file has another column
  order.
- [`sddspvalogger`](doc/sddspvalogger.tex) writes all its rows when it ends or
  changes files, also those not yet flushed. Trigger captures are complete if
  midnight falls within them.
- [`sddspvtest`](doc/sddspvtest.tex) waits for the IOC to complete output
  writes, including the final one. A refusal, timeout or mismatch on a
  readable output returns status 1. The program writes the fail value
  if a tested PV cannot be read. Previously the PV kept its last value. A NaN
  reading now fails the test.
- [`sddsglitchlogger`](doc/sddsglitchlogger.tex) and
  [`sddspvaglitchlogger`](doc/sddspvaglitchlogger.tex) no longer lose
  triggers. Previously a trigger stayed off until the logger was restarted if
  it fired together with another one of the same output file. Values that
  could not be read are now counted in `CAerrors`, which was always zero.
- With `-dataStrobePV`, [`sddslogger`](doc/sddslogger.tex) uses each strobe
  for at most one sample, including when averaging. A strobe received during
  a read stays pending for the next step.
- Channel Access write checks and `sddscasr` verification now cancel
  unanswered reads before releasing their buffers. Repeated timeouts no
  longer retain a new set of buffers on each cycle.
- Averages in [`sddslogger`](doc/sddslogger.tex) and
  [`sddspvalogger`](doc/sddspvalogger.tex) use only the samples that were read.
  Previously missing samples counted as zero. With `-oncaerror=skip`,
  [`sddsstatmon`](doc/sddsstatmon.tex) no longer mixes samples of earlier rows
  into its statistics, and writes no row if fewer than two samples were read.
- [`sddsmonitor`](doc/sddsmonitor.tex) with `-oncaerror=skiprow` no longer
  leaves empty rows or stops with a row number error.
- [`sddswmonitor`](doc/sddswmonitor.tex) calculates correct `-rms` and
  `-bandwidthLimitedRMS` values for waveforms of type `long`.
- [`sddscontrollaw`](doc/sddscontrollaw.tex) with `-filterFile` no longer
  moves actuators when there is no error. The filter started from the actuator
  values, although it works on changes. Loops that were tuned with the old
  behavior need a check.
- [`sddspvacontrollaw`](doc/sddspvacontrollaw.tex) uses all `b` coefficients of
  a filter. Previously it used only `b0`, unless there was a `b` of a higher
  order than the last `a`. Loops that were tuned with the old behavior need a
  check. On Windows it waits for `-interval` between corrections, which it did
  not do.
- `sddscontrollaw` and `sddspvacontrollaw` with integral control keep the
  values of actuator waveform elements that have no matching actuator, instead
  of setting them to 0. With `-proportional` these elements are still
  zeroed. Both modes refresh the write waveform on every correction to
  account for changes in length.
  They stop if a waveform has more elements than the file has rows and `Index`
  is not 0, 1, 2 and so on. `sddspvacontrollaw` now works with a single
  `WaveformPV`. It needs one row for each element of the waveforms that it
  reads.
- [`sddsoptimize`](doc/sddsoptimize.tex) stays within the limits with `-1dscan`
  and `-rcds`, and does not vary variables that have `Disable`=1 or equal
  limits. They are still set to their `InitialValue` at the start. The
  optimizer checks knob readings and computed targets before moving. A
  failed `-varScript` stops the run even if the script prints nothing.
- `sddsfeedforward` and `sdds2dfeedforward` use the full interval between
  corrections for `-advance`. With `-averageOf` the ramp rate was too high, or
  NaN was written. With `-offsetOnly`, `ActuatorChangeLimit` no longer limits
  the offset, which moved the actuator without a change of the readback. If a
  new setpoint is NaN or infinite, no actuator is changed. If this happens
  while the offsets are computed, the program stops.
- [`sddsgencontrolbits`](doc/sddsgencontrolbits.tex) with `-planeMode=xy2`
  switches the plane every two turns and no longer changes the accumulator bit.
- [`cavput`](doc/cavput.tex) reports an error if an integer PV cannot hold the
  value, and sends nothing. Previously it wrote another number. The other
  PVAccess programs that write PVs do the same. Through Channel Access, which
  does not report all types, 8-bit and unsigned PVs can still get another
  number. On Windows, `-charArray` no longer sets scalar PVs to 0.
- [`sddslogger`](doc/sddslogger.tex) applies `DeadBand` to each output file
  separately. Previously one file without changes stopped the rows of all files.
  Files of the same run can now have different numbers of rows; use `Time` or
  `Step` to match them. With `-erase`, the files started by `rowlimit` and
  `timelimit` no longer overwrite the ones written before on the same day or in
  the same month. They get a number instead.
- [`sddslogonchange`](doc/sddslogonchange.tex) with `-sddslogger` writes the
  present value of every PV in each row. PVs that had not changed since the start
  were written as 0. The first rows of a new daily file had the same error, and
  now also contain the whole waveform of waveform PVs.
- [`sddsmonitor`](doc/sddsmonitor.tex) with `-dailyFiles` no longer loses the
  rows that `-updateinterval` keeps in memory at midnight, and no longer stops if
  midnight comes between the rows that follow a trigger.
- [`sddsimagemonitor`](doc/sddsimagemonitor.tex) with `-flushSteps` above 1
  writes every image. Previously each page had the first image of the group.
- `BPS16monitor` treats a disconnected PV as a channel access error, so that by
  default it skips the page. Previously it wrote the last waveform again as new
  data. Without `-scalars` it no longer fails to write any pages.
- [`cavput`](doc/cavput.tex), [`sddspvacontrollaw`](doc/sddspvacontrollaw.tex)
  and [`sddspvasaverestore`](doc/sddspvasaverestore.tex) notice if a PV refuses
  a value that is sent with Channel Access. They name the PV and end with exit
  status 1. Previously they reported success. Run control records are checked in
  the same way. A refusal behind a Channel Access gateway may not be noticed.
- `sddspvasaverestore -restore` restores all PVs that it can if others are not
  connected, refuse their values or cannot hold them, such as a number that is
  too large for an integer PV. It names the others and ends with exit status 1.
  Its daemon goes on, and restores a PV that was not connected at first once it
  is. Previously one such PV could keep all the others from being restored.
- `sddscontrollaw` and `sddspvacontrollaw` with `-average=PVname=<name>` keep the
  last valid number of readings if the PV goes below 0.5. Previously they read
  nothing and used 0 as the readback. The time between corrections stays at
  `-interval`; previously each step made it longer by the averaging time. They
  end if the PV asks for more readings than fit in the interval.
- [`sumSignalLifetime`](doc/sumSignalLifetime.tex) works with `-runControlPV`.
  Previously it pinged the run control record, but never calculated a lifetime.
- [`sddspvacontrollaw`](doc/sddspvacontrollaw.tex) can wait for more than 5 s
  without `-runControlPV`. Previously it stopped with a run control error.
- [`sddsoptimize`](doc/sddsoptimize.tex) `-restartFile` writes knob values
  relative to the present values of the PVs, and shifts the knob limits to match.
  Previously the next run applied the best knob value a second time. Do not use
  restart files with knobs that were written by older versions.
- [`toggle`](doc/toggle.tex) leaves the PVs at the values that `-finalSet`
  selects. Previously it always returned to the original values. It sends text to
  string PVs and state labels correctly, and changes nothing if a value cannot be
  sent or an original value cannot be read.
- [`sddsvexperiment`](doc/sddsvexperiment.tex) with `substeps` no longer starts
  below the requested range.
- `sddsexperiment` and `sddsvexperiment` end each ramp exactly at its target.
  Previously rounding errors remained, and an integer PV could end one too low.
- [`cavput`](doc/cavput.tex), [`cavget`](doc/cavget.tex) and
  [`sddspvasaverestore`](doc/sddspvasaverestore.tex) end normally on Windows when
  they use Channel Access with a waveform PV that is empty. Previously they did
  their work and then never ended.
- [`sddssynchlog`](doc/sddssynchlog.tex) writes the requested number of samples.
  Previously it could stop without any data if more had arrived. `-slowData` PVs
  are recorded during the whole run, also when they change less often than the
  synchronous PVs, and keep their last value from one step to the next.
- [`sddslogonchange`](doc/sddslogonchange.tex) `-logAlarms` logs a new alarm
  status or severity when the value stays the same, as the manual says. It and
  [`sddsalarmlog`](doc/sddsalarmlog.tex) no longer drop an event if its related
  value cannot be read: `RelatedValueString` then has the reason. Several events
  of a PV can wait for their related values at the same time.
- `sddslogonchange` no longer mixes new rows with those being written to the
  file, and keeps events that arrive while it starts a new daily file.
- `sddslogonchange`, `sddsalarmlog` and `sddssynchlog` write correct IOC times in
  every time zone. They were correct only in the US Central time zone.
- [`sddsvmonitor`](doc/sddsvmonitor.tex) with `-onCAerror=skipPage` waits for
  `-interval` after a step that was skipped. Previously it used up all remaining
  steps at once and ended, so nothing was logged when the IOC came back.
- [`sddsmonitor`](doc/sddsmonitor.tex) `-glitch` with `fraction` works if the
  baseline is negative.
- On Windows, [`sddspvaglitchlogger`](doc/sddspvaglitchlogger.tex),
  [`sddspermissive`](doc/sddspermissive.tex) and
  [`sddscainfo`](doc/sddscainfo.tex) wait for the requested time. Whole seconds
  were ignored.
- [`sddsoptimize`](doc/sddsoptimize.tex) returns the PVs to the best values that
  it measured if it ends early, for example because of failed tests, a Channel
  Access error or a run control abort. If it has measured nothing, it returns
  them to the values from before the run. Previously the last trial values
  remained. With `-varScript`, `-1dscan` and interrupted runs now also end with
  a call of the script with the best values.
- On Windows, [`sddscontrollaw`](doc/sddscontrollaw.tex) and
  [`sddspvacontrollaw`](doc/sddspvacontrollaw.tex) go on if the command of
  `-postChangeExecution` writes to its standard error output. Previously they
  crashed or hung after the correction. If the command wrote nothing, each
  correction left a temporary file in the current folder.
- Programs that read or write PVs with PVAccess no longer wait forever if the
  connection to an IOC ends while a request is under way. Previously loggers and
  control programs could hang without a message, also after the IOC was back.
  `sddspvalogger` could also crash at that moment. A connected PV that does not
  answer a reading counts as not connected after `-pendIOtime`, or after 5 s if
  that is less. Writes have no time limit while the PV stays connected. If the
  connection ends before the answer, the program names the PV, because it may not
  have the new value.
- `sddslogTurnByTurnDAQ` ends on Windows. Previously it wrote its data and then
  never ended. It and [`sddswget`](doc/sddswget.tex) with `-provider=pva` also no
  longer wait forever for an answer that was lost with the connection. They end
  with exit status 1, with the same time limit for readings as above.
  `sddslogTurnByTurnDAQ` keeps the readings that it already has.
- [`sumSignalLifetime`](doc/sumSignalLifetime.tex) starts a new fit if part of
  the beam is lost, and makes no updates without beam until the next injection.
  Previously it wrote wrong lifetimes in both cases. It pings the run control
  record also while it waits for PVs, and ends with exit status 1 if the record
  has timed out.
- [`sddscasr`](doc/sddscasr.tex) `-restore` ends with exit status 1 if a PV is not
  connected, or if the file has a single value for an array PV. It names these PVs
  and restores the others, as before. `sddspvasaverestore` now also counts a
  single value for an array as an error. Scripts that check the exit status may
  need a change.
- [`sddsfeedforward`](doc/sddsfeedforward.tex) and
  [`sdds2dfeedforward`](doc/sdds2dfeedforward.tex) wait for the `SleepTime` of a
  failed test. Previously they ignored this column, so loops with `SleepTime` will
  now pause longer. After such a pause, `-advance` uses the real time since the
  previous readings. The run control alarm is set when a test fails, and no longer
  one step later.
- [`sddslogger`](doc/sddslogger.tex) can use `-append` together with
  `-dataStrobePV`. Previously it stopped at the first row or time limit.
  `-append=toPage` works with every `-flushInterval`.
- [`sddslogonchange`](doc/sddslogonchange.tex) and
  [`sddsalarmlog`](doc/sddsalarmlog.tex) write the events that are still in memory
  if the run control record requests an abort or has timed out.
- [`sddsoptimize`](doc/sddsoptimize.tex) returns to the best values if
  `-measScript` reports an error. Previously it could crash and leave the PVs at
  the last trial values.
- [`sddsexperiment`](doc/sddsexperiment.tex) `-dryrun` does not check
  `readback_tolerance`, because it sends no setpoints. Previously the dry run
  stopped with an error.
- `sddscontrollaw` and `sddspvacontrollaw` accept `-actionLimit=file=<filename>`
  together with `-searchPath`. Previously they stopped without a message.
- [`cavput`](doc/cavput.tex) ends with exit status 1 if a PV is not connected or
  its present value cannot be read. It still sets the other PVs, except with `-ramp`
  or `-deltaMode`. Previously the status was 0. Scripts that expect this need
  `-blunderAhead`. On Windows, `-charArray` now also sets the other PVs.
- [`sddsoptimize`](doc/sddsoptimize.tex) stops and returns to the best values if
  `-measScript` ends with a nonzero exit status. Previously it used a number that
  the script had printed, also if the measurement had failed.

## Repository layout

- `SDDSepics/` — SDDS-based EPICS applications, including monitors, loggers,
  save/restore tools, control programs, and PV servers.
- `oagca/` — general CA/PVA command-line clients: `cavget`, `cavput`, and
  `cawait`.
- `rampload/` — ramp-loading utilities.
- `runcontrol/` — the run-control library and test client.
- `logDaemon/` — the distributed logging daemon, client library, and clients.
- `tests/` — pytest unit, command-line, regression, and local integration
  tests.
- `doc/` — LaTeX sources for the EPICS Toolkit, APS Run Control, and APS Log
  Daemon manuals.

Build products are placed in `bin/<OS>-<architecture>/` and
`lib/<OS>-<architecture>/`. For example, an Apple silicon build uses
`bin/Darwin-arm64/` and `lib/Darwin-arm64/`.

## Prerequisites

The build expects these source trees to be checked out next to one another:

```text
parent-directory/
├── SDDS/
├── SDDS-EPICS/
└── epics-base/
```

Clone and build [EPICS Base 7](https://github.com/epics-base/epics-base) for
the host architecture. Clone [SDDS](https://github.com/rtsoliday/SDDS) next to
this repository; the top-level SDDS-EPICS build builds the SDDS libraries it
requires.

An explicit `EPICS_BASE`, given on the `make` command line or set in the
environment, selects EPICS Base. Unset it to use the search below. When this
repository is checked out as `<top>/src/SDDS-EPICS` in an EPICS extensions
tree, the `EPICS_BASE` from `<top>/configure/RELEASE` is used next. Otherwise
the build uses the first of these directories that contains
`include/cadef.h`: `/usr/local/oag/base`, `SDDS-EPICS/epics-base`,
`../epics-base`, `../../../base`, `$HOME/epics/base`, and
`$HOME/epics/base-7.0`, with relative paths evaluated from the SDDS-EPICS
repository root. The adjacent layout above satisfies the `../epics-base`
search. The architecture is taken from `EPICS_HOST_ARCH` when it is set, and
otherwise from the selected Base's `EpicsHostArch.pl` (`windows-x64` on
Windows).

Additional platform requirements are:

- A C and C++ compiler, GNU Make, and the libraries required by SDDS and EPICS
  Base.
- On macOS, install LLVM `libomp` with MacPorts (`port install libomp`) or
  Homebrew (`brew install libomp`) when the SDDS libraries use OpenMP. The
  build detects the standard MacPorts, Apple silicon Homebrew, and Intel
  Homebrew locations.
- On Windows/Cygwin, clone [gsl](https://github.com/rtsoliday/gsl) next to this
  repository. The top-level makefile builds that copy.
- `sddspcas` is optional with EPICS Base 7. To build it, install and build the
  EPICS `pcas` module so that `casdef.h` and the PCAS libraries are either in
  EPICS Base or in a `pcas` directory next to `epics-base`. If PCAS is absent,
  the rest of the toolkit still builds and the makefile reports that
  `sddspcas` is disabled.

## Building

From the repository root:

```sh
make -j4
```

Use a suitable job count for the machine. A parallel build is supported. The
top-level build processes SDDS dependencies first, then builds `oagca`,
`rampload`, `runcontrol`, `logDaemon`, and `SDDSepics`.

Git and SVN checkouts supply revision information for the usage banners.
Git archives use the abbreviated commit ID when exported with the repository
attributes. For a source copy without metadata, supply the revision on the
first build, for example `make -j4 SVN_VERSION=GIT_d286b95` for that commit.
An unidentified source copy reports `unknown`.

To remove intermediate object directories while retaining installed products:

```sh
make clean
```

To also remove this platform's `bin/` and `lib/` output directories:

```sh
make distclean
```

## Testing

The test suite requires Python 3 and pytest. Install pytest in the selected
Python environment, then run:

```sh
python3 -m pip install pytest
make test
```

`make test` runs `make test-binaries` before pytest. This builds the repository,
the sibling SDDS libraries required by the helpers, and `sdds2stream`,
`sddsquery`, and `sddscast`. The test-only programs include the legacy
readers `sddswgetdata`, `sddstransferFFtoWaveform`,
`sddstransferscalartowaveform`, `getinjectiontrajectory`, `makeboosterbump`,
`sddsSubtractDispersionOrbit`, `srinitbpmvector`, `srinitcorrvector`, and
`srinitvector`, plus the legacy `ramploadnew` utility. They are left in their
component `O.<os>-<arch>` build directories rather than installed with the
production programs; pytest finds them there (through `SDDS_EPICS_TEST_BIN_DIRS`
when run by `make test`). `getinjectiontrajectory`, `makeboosterbump`, and
`ramploadnew` are not built with MSVC, and their tests are skipped on Windows.
The integration tests start temporary local CA servers and log-daemon
processes, use dynamically selected loopback ports, and clean them up
afterward. The host must therefore permit local UDP and TCP socket use.
The selected `EPICS_BASE` and `EPICS_HOST_ARCH` are passed to pytest so native
PVA and reconnect tests use the same Base as the build. Those tests are skipped
if that Base does not provide `softIocPVA`.

To rerun pytest without rebuilding first:

```sh
python3 -m pytest tests
```

For direct pytest runs, set `EPICS_BASE` (and `EPICS_HOST_ARCH` when needed) to
enable the native PVA and reconnect tests.

An unavailable optional `sddspcas` executable is reported as a skipped test,
not a test failure.

## CA and PVA selection

`cavget`, `cavput`, and `cawait` accept `-provider=ca` or `-provider=pva`; CA
is the default. Several programs in `SDDSepics/` select a provider per PV from
an SDDS `Provider` column or from provider qualifiers in their command-line
options. See the program's generated usage text or the
[EPICS Toolkit manual sources](doc/EPICStoolkit.tex) for its exact input
schema and options.

## SDDS6 and categorical data

Build SDDS-EPICS against the updated SDDS headers and libraries together. SDDS6
changes the SDDS layout structures, so existing executables must be rebuilt.
SDDS input parsing and enum dictionary preservation are provided by the SDDS
library; programs that copy input metadata retain enum columns, parameters,
and arrays with their dictionaries.

An SDDS enum stores signed 32-bit dictionary keys. These keys need not match
EPICS enum state indices. The following inputs resolve enum values to their
dictionary labels before sending them to EPICS:

- `sddswput`: enum `Waveform` columns.
- `sddscasr` and `sddspvasaverestore`: enum `ValueString` columns for scalar
  restores and enum `Waveform` columns. Quotes in enum labels are preserved
  literally. Save requests still require primitive string `ValueString` storage.
- `sddscaramp`: enum final-value columns. Categorical values are set as labels
  and are not interpolated during a numeric ramp.
- `rampload`: enum `ControlName` and `ControlType` parameters.
- `sddsgencontrolbits`: categorical labels and modes in preset and bunch-pattern
  tables, and textual parameters in raw RAM files (including per-receiver modes).
  The RAM `Waveform` bit masks may be `long` or `ulong` (for example, from
  `sddswget` of a `DBF_LONG` record). As before, optional RAM parameters of
  other primitive types are ignored; an enum where a count is required is an
  error.

CA string values must fit in the protocol's 40-byte string buffer, including
the terminating null byte. Enum labels that do not fit are rejected by the CA
restore and ramp readers above, because truncating a label would select a
different state; `sddscaramp` checks every `-rampTo` file before ramping any
PV. Plain string waveform elements are truncated to 39 bytes, as in earlier
releases. Enum `ValueString` labels are checked only for scalar rows, which are
the rows sent through Channel Access. `sddspvasaverestore` checks enum labels
for CA destinations before sending any restored values; PVA destinations retain
their existing string length support.

Numeric inputs, including ramp times, ramp setpoints, and optimization
matrices, remain numeric. Both feedback controllers reject enum columns in primary
and auxiliary response matrices instead of silently omitting their readbacks;
unrelated enum parameter metadata is accepted. Feedback filter `DeviceName` columns require strings;
filter coefficient columns reject enums instead of silently using default values.
Convert enums explicitly with `sddscast` when numeric codes are intended.
Other configuration fields continue to require the types
documented for each program. PV-name aliases (`ControlName`, `Device`,
`DeviceName`, and the optimizer's `controlPV`) reject enum storage before
selecting a fallback name column. This prevents a categorical name field from
silently selecting a different PV list. An explicit `sddscaramp`
`-controlNameColumn` selection still permits unrelated enum metadata.
The `sddslogger` units aliases `ReadbackUnits`,
`ReadbackUnit`, and `Units` require strings and reject enums before selecting
units from a fallback source. Optional fields that a program reads also reject
unsupported enums, including scaling and dead bands, waveform lengths and name
prefixes, save/restore providers and validation settings, logger trigger
thresholds and array indices, optimization limits (when they are consulted) and
orbit modes, permissive masks, and feedforward exit policies. A supplied enum is
reported as a type error instead of selecting the default for an absent field;
enum fields that the selected mode or caller never reads are ignored, like other
unused fields. Raw magnet, feedback-offset, orbit-bump, vector, measurement, and
knob readers validate the storage types of the fields they use before using
input buffers, so enums in those fields are reported as type errors.
`standardize` checks only the optional columns of its selected mode, and a
non-string `SuffixName` is ignored as before (an enum `SuffixName` is an error)
in `degauss` and `standardize`. Append-mode timestamps use numeric conversions
and reject categorical data. The scalar, statistical, vector, and waveform
monitors also reject enums in existing sample columns before opening the file
for append, while retaining unrelated enum parameter metadata. Event and alarm
loggers apply the same checks to their primitive output fields and carry
non-fixed enum parameter values from the existing file into appended pages.
`sddslogonchange -sddslogger -append` matches the existing file's columns by
name and checks their types before appending.

Page-read failures after the first page are handled according to the file
contents. In files that define enums, a failed read of a later page (for
example, an undefined enum key) is an error, so enum validation errors cannot
silently truncate the input. This applies to scalar and waveform restores
(which check every snapshot page and the whole waveform file before writing
PVs), configuration and condition files, multi-page values files, control and
signal lists, knob files, waveform specifications, the `wmonitor` input style
of `sddswget` and `sddswgetdata`, `sddspvtest`, `sddssnapshot`, `sddscainfo`,
and the CA and PVA loggers. Enum-free files behave as in earlier releases: a
failed read after valid pages, such as a trailing blank line in an ASCII file
with row counts or a truncated final page, ends the input, and readers that use
only the first page do not read further pages. `sddswget` preserves the first
page's enum metadata while checking the extra page, including when reading from
standard input. A running `sddstransferscalartowaveform -watchInput` keeps its
previous configuration when a modified enum input cannot be read.

Save/restore clients retain the waveform file's element count and storage type
even when the destination PV has a larger capacity. For CA destinations, a file
with more elements than the PV is truncated to the PV's element count with a
warning, and a scalar snapshot row whose PV is an array is reported and not
written. One-element enum waveforms also restore their dictionary labels.
Collected EPICS values retain their existing output types; copying enum
metadata causes SDDS to select SDDS6 automatically. Waveform and image monitors
reject `enum` as a requested output storage type: they have no input dictionary
for assigning labels to the collected values. `sddswmonitor -dataType` accepts
type names in any case.
`MV20image2sdds` requires a character pixel column and checks the parsed type,
including when an enum label contains text resembling a type declaration.

The distributed `logDaemon` also rejects enum columns in an existing SDDS log
before appending raw ASCII messages. Only the header is checked: existing rows
are not read, and an unreadable header is logged and the file is appended to as
before. `setbcorr` validates an existing ramp file before appending raw ASCII
pages. It requires its own primitive ASCII page layout and rejects enum columns,
nonfixed enum parameters, enum arrays, and compressed files before opening the
file for append. Additional fixed parameters, including enum metadata, are
retained; existing pages are checked before any ramp data is appended, and a
missing final newline is added first. A missing or empty target file receives
pages without a header, as before.

PV server registries require string `rec_name` columns when they have rows;
`-pcasPVFile` also requires a string `host_name` column. Both servers validate
these types before reading name buffers, checking dynamic PV additions,
appending entries, or cleaning the registry on exit. An enum in a
name column is a type error; unrelated enum metadata remains valid in the
read-only `-masterPVFile` lookup. Writable `-pcasPVFile` registries reject enum
columns, parameters, and arrays before updates, since adding rows cannot supply
their dictionary keys and cleanup cannot preserve that metadata.
In a registry that defines enums, a failed registry page read, including an
undefined enum key, also prevents dynamic PV additions; `sddsSoftIOC` skips an
unreadable enum-free registry with a warning, as for a registry that cannot be
opened.

## SDDS-configured PV servers

- `sddsSoftIOC` reads one or more SDDS files, generates a temporary EPICS
  database, starts the EPICS Base `softIoc`, and removes generated files on
  exit. It is always built.
- `sddspcas` is an optional Portable Channel Access Server configured with the
  same basic SDDS input schema. It can also evaluate equations involving other
  PVs and can merge definitions submitted by later instances on the same host.

Both require a string `ControlName` column. Optional columns describe the
record type, limits, units, and array length; `sddsSoftIOC` also supports enum
definitions through `EnumStrings`. See
[`doc/sddsSoftIOC.tex`](doc/sddsSoftIOC.tex) and
[`doc/sddspcas.tex`](doc/sddspcas.tex) for details.
These configuration columns retain their documented primitive types. An SDDS
enum in one of them is rejected instead of silently applying the default for an
absent optional column. Unrelated enum metadata is accepted.

## Portable macOS deployment

On macOS, the build copies the detected `libomp.dylib` into
`lib/Darwin-<architecture>/`, changes its install name to
`@rpath/libomp.dylib`, ad-hoc signs it, and links executables with a path
relative to their own location. When available, the LLVM runtime license is
copied beside it as `LICENSE.libomp.txt`.

Deploy the matching `bin` and `lib` directories together, preserving their
relative layout:

```text
deployment-root/
├── bin/Darwin-arm64/<programs>
└── lib/Darwin-arm64/
    ├── libomp.dylib
    └── LICENSE.libomp.txt
```

The destination Mac does not need MacPorts or Homebrew for `libomp`. Binaries
remain architecture-specific and may still depend on operating-system
compatibility and any other non-system dynamic libraries shown by `otool -L`.

## Building the manuals

The manuals have a separate toolchain. From the repository root:

```sh
make -C doc check-deps
make -C doc
```

This produces PostScript, PDF, and HTML versions of three manuals. See
[`doc/README.md`](doc/README.md) for package requirements and output names.

## Maintaining `pvaSDDS`

`pvaSDDS.cc` and `pvaSDDS.h` are intentionally present in `SDDSepics/`,
`oagca/`, and `runcontrol/` so each directory can be built independently. A
change to this shared implementation must be copied to all three locations.
Verify the copies before committing:

```sh
cmp SDDSepics/pvaSDDS.cc oagca/pvaSDDS.cc
cmp SDDSepics/pvaSDDS.cc runcontrol/pvaSDDS.cc
cmp SDDSepics/pvaSDDS.h oagca/pvaSDDS.h
cmp SDDSepics/pvaSDDS.h runcontrol/pvaSDDS.h
```

## License and authors

This software is distributed under the [Software License Agreement](LICENSE).
The principal authors are M. Borland, L. Emery, C. Saunders, R. Soliday, and
H. Shang.

Additional SDDS documentation is available from the
[Advanced Photon Source](https://www.aps.anl.gov/Accelerator-Operations-Physics/Documentation).
