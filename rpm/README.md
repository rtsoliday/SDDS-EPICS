# SDDS EPICS ToolKit RPM

Use [SDDSEpicsToolKit.spec](SDDSEpicsToolKit.spec) for the package version and
the list of programs to ship. The Linux build produces additional executables.
Keep the spec in sync with `epics/extensions/src/SDDSepics/rpm` in SVN when
changing a release. The SVN build helper reads the version from the spec.

The spec packages prebuilt binaries. Place the programs listed in its
`%install` section, including `caRepeater` from EPICS Base, in a directory
named `SDDSEpicsToolKit-<version>`. Archive that directory as a gzip-compressed
tar file with the same base name in the RPM sources directory.

For distribution builds, pass `OPENSSL_COMPAT_LIB_DIR= GSL_COMPAT_LIB_DIR=`
to make to omit the APS compatibility library search path. On Fedora 44 and
45, pass `CC="gcc -include unistd.h"` to select the POSIX headers in
`logDaemon/BSlib.c`.

## Running sddsSoftIOC

Install EPICS Base separately. Set `EPICS_BASE` to its installation directory
and `EPICS_HOST_ARCH` to the architecture directory under `$EPICS_BASE/bin`
(typically `linux-x86_64`). The wrapper runs
`$EPICS_BASE/bin/$EPICS_HOST_ARCH/softIoc`.
