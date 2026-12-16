SDDS_REPO = $(firstword $(wildcard ../../SDDS))
ifeq ($(SDDS_REPO),)
  $(error SDDS source code not found. Run 'git clone https://github.com/rtsoliday/SDDS.git' next to the SDDS-EPICS repository)
endif

EPICS_REQUIRED_LIBS := pvaClient nt pvAccessCA pvAccess pvData ca Com
# Retain the compiler-default C++ mode for legacy Windows builds.
WINDOWS_CXX_STD_FLAGS :=
ENABLE_OPENMP := 1
BUNDLE_OPENMP := 1
include ../Makefile.rules

READLINE_LIBS = $(EPICS_READLINE_LIBS)

PROD = MV20image2sdds sddssnapshot sddscontrollaw sddscaramp sddsgencontrolbits sddslogTurnByTurnDAQ \
       degauss standardize \
       sddssynchlog sddsmonitor sddsstatmon sddsvmonitor sddswmonitor BPS16monitor squishPVs \
       sddsalarmlog toggle sddslogger sddsfeedforward sdds2dfeedforward sddsglitchlogger sddsoptimize \
       sddspvtest sddslogonchange  sddswput sddsbcontrol sddscasr sddsimagemonitor makesrbump \
       sddsexperiment sddsvexperiment sddspvalogger sddswget sddspvasaverestore sddspermissive \
       sddspvaglitchlogger sddscainfo sddspvacontrollaw sumSignalLifetime sddsApplyDispersionOffset

# sddsSoftIOC (Soft IOC wrapper compatible with sddspcas input files)
PROD += sddsSoftIOC

# sddspcas (Portable Channel Access Server)
# EPICS Base 3.x shipped PCAS headers/libraries as part of Base.
# With EPICS Base 7, PCAS is typically provided as a separate EPICS module ("pcas").
PCAS_BASE = $(firstword $(wildcard $(EPICS_BASE)/../pcas $(EPICS_BASE)/../PCAS ../../pcas))
ifneq ($(wildcard $(EPICS_BASE)/include/casdef.h),)
	# (avoid tab-indented assignments; tabs are reserved for recipes)
  PCAS_INC_DIR = $(EPICS_BASE)/include
  PCAS_LIB_DIR = $(EPICS_BASE)/lib/$(EPICS_HOST)-$(EPICS_ARCH)
else ifneq ($(wildcard $(PCAS_BASE)/include/casdef.h),)
  PCAS_INC_DIR = $(PCAS_BASE)/include
  PCAS_LIB_DIR = $(PCAS_BASE)/lib/$(EPICS_HOST)-$(EPICS_ARCH)
else
  PCAS_INC_DIR =
  PCAS_LIB_DIR =
  $(warning sddspcas disabled: casdef.h not found. Install/build the EPICS 'pcas' module and place it next to epics-base (../pcas), or set up EPICS Base with PCAS headers.)
endif

ifneq ($(PCAS_INC_DIR),)
  PROD += sddspcas
  sddspcas_SRC = sddspcas.cc sddspcasServer.cc sddspcasPV.cc sddspcasChannel.cc sddspcasScalarPV.cc sddspcasVectorPV.cc sddspcasAsyncPV.cc
endif

sddssynchlog_SRC = sddssynchlog.c SDDSepics.c
sddsmonitor_SRC = sddsmonitor.c SDDSepics.c
sddsstatmon_SRC = sddsstatmon.c SDDSepics.c
sddsvmonitor_SRC = sddsvmonitor.c SDDSepics.c
sddswmonitor_SRC = sddswmonitor.cc SDDSepics.c
BPS16monitor_SRC = BPS16monitor.c SDDSepics.c
squishPVs_SRC = squishPVs.c SDDSepics.c
sddsalarmlog_SRC = sddsalarmlog.c SDDSepics.c
toggle_SRC = toggle.c SDDSepics.c
sddslogger_SRC = sddslogger.c SDDSepics.c
sddsfeedforward_SRC = sddsfeedforward.c SDDSepics.c
sdds2dfeedforward_SRC = sdds2dfeedforward.c SDDSepics.c
sddsglitchlogger_SRC = sddsglitchlogger.c SDDSepics.c
sddsoptimize_SRC = sddsoptimize.c SDDSepics.c
sddspvtest_SRC = sddspvtest.c SDDSepics.c
sddslogonchange_SRC = sddslogonchange.c SDDSepics.c
sddswput_SRC = sddswput.c SDDSepics.c
sddsbcontrol_SRC = sddsbcontrol.c SDDSepics.c
sddscasr_SRC = sddscasr.c SDDSepics.c
sddsimagemonitor_SRC = sddsimagemonitor.c SDDSepics.c
makesrbump_SRC = makesrbump.c SDDSepics.c
sddsexperiment_SRC = sddsexperiment.c SDDSepics.c
sddsvexperiment_SRC = sddsvexperiment.c SDDSepics.c
sddspvalogger_SRC = sddspvalogger.cc SDDSepics.c pvaSDDS.cc
sddswget_SRC = sddswget.cc SDDSepics.c
sddspvasaverestore_SRC = sddspvasaverestore.cc SDDSepics.c pvaSDDS.cc
sddspvaglitchlogger_SRC = sddspvaglitchlogger.cc SDDSepics.c pvaSDDS.cc
sddscainfo_SRC = sddscainfo.cc pvaSDDS.cc
sddspermissive_SRC = sddspermissive.cc pvaSDDS.cc
sddspvacontrollaw_SRC = sddspvacontrollaw.cc pvaSDDS.cc
sumSignalLifetime_SRC = sumSignalLifetime.c SDDSepics.c
sddsApplyDispersionOffset_SRC = sddsApplyDispersionOffset.c SDDSepics.c
sddsSoftIOC_SRC = sddsSoftIOC.cc

include ../Makefile.version

CFLAGS += -I$(EPICS_BASE)/include  -I$(SDDS_REPO)/include -DUSE_RUNCONTROL -I../runcontrol -I$(OBJ_DIR) -DSVN_VERSION=\"$(SVN_VERSION)\" -DACCESS_SECURITY -D_NO_PROTO
override CXXFLAGS += -I$(EPICS_BASE)/include -I$(SDDS_REPO)/include -DUSE_RUNCONTROL -I../runcontrol -I$(OBJ_DIR) -DSVN_VERSION=\"$(SVN_VERSION)\" -DACCESS_SECURITY -D_NO_PROTO

ifneq ($(PCAS_INC_DIR),)
  ifeq ($(OS),Windows)
	CFLAGS += -I$(PCAS_INC_DIR)
	override CXXFLAGS += -I$(PCAS_INC_DIR)
  else
	# PCAS is an external dependency. Treat its headers as system headers so
	# compiler diagnostics remain focused on code maintained in this repository.
	CFLAGS += -isystem $(PCAS_INC_DIR)
	override CXXFLAGS += -isystem $(PCAS_INC_DIR)
  endif
endif

ifeq ($(OS), Linux)
  CFLAGS += -I$(EPICS_BASE)/include/compiler/gcc -I$(EPICS_BASE)/include/os/$(OS) -DUSE_LOGDAEMON -I../logDaemon
  override CXXFLAGS += -fpermissive -I$(EPICS_BASE)/include/compiler/gcc -I$(EPICS_BASE)/include/os/$(OS) -DUSE_LOGDAEMON -I../logDaemon
	LDFLAGS := -L$(SDDS_REPO)/lib/$(OS)-$(ARCH) -L$(EPICS_BASE)/lib/$(EPICS_HOST)-$(EPICS_ARCH) -fopenmp $(LDFLAGS)
	ifneq ($(PCAS_LIB_DIR),)
		LDFLAGS := -L$(PCAS_LIB_DIR) $(LDFLAGS)
	endif
  PROD_SYS_LIBS := -lrunControl -lLogD $(EPICS_LIBS) \
	$(LZMA_LIB) $(GSL_LINK_LIBS) $(Z_LIB) $(READLINE_LIBS) $(NCURSES_LIBS) $(PROD_SYS_LIBS)
  PROD_LIBS_SDDS = -lmdbcommon -lmatlib -lfftpack -lSDDS1 -lnamelist -lrpnlib -lmdbmth -lmdblib
endif

ifeq ($(OS), Darwin)
  CFLAGS += -I$(EPICS_BASE)/include/compiler/clang -I$(EPICS_BASE)/include/os/$(OS) -Wno-overloaded-virtual -Wno-deprecated-builtins -DUSE_LOGDAEMON -I../logDaemon
  override CXXFLAGS += -fpermissive -Wvla-cxx-extension -I$(EPICS_BASE)/include/compiler/clang -I$(EPICS_BASE)/include/os/$(OS) -Wno-overloaded-virtual -Wno-deprecated-builtins -DUSE_LOGDAEMON -I../logDaemon
	LDFLAGS := -L$(SDDS_REPO)/lib/$(OS)-$(ARCH) -L$(EPICS_BASE)/lib/$(EPICS_HOST)-$(EPICS_ARCH) $(LDFLAGS)
	ifneq ($(PCAS_LIB_DIR),)
		LDFLAGS := -L$(PCAS_LIB_DIR) $(LDFLAGS)
	endif
  PROD_SYS_LIBS := -lrunControl -lLogD $(EPICS_LIBS) \
	$(LZMA_LIB) $(GSL_LINK_LIBS) $(Z_LIB) $(READLINE_LIBS) $(NCURSES_LIBS) $(PROD_SYS_LIBS)
  PROD_LIBS_SDDS = -lmdbcommon -lmatlib -lfftpack -lSDDS1 -lnamelist -lrpnlib -lmdbmth -lmdblib
endif

ifeq ($(OS), Windows)
  # There are no dependency files with MSVC. A change of the structures in this header
  # must reach every program that uses them.
  EXTRA_CXX_OBJ_DEPS += pvaSDDS.h pvaThreadSleep.h
  CFLAGS += -wd4101 -wd4244 -wd4250 -wd4267 -wd4275 -w44355 -w44344 -w44251 -I$(EPICS_BASE)/include/compiler/msvc -I$(EPICS_BASE)/include/os/WIN32 -I$(SDDS_REPO)/lzma -D_SILENCE_TR1_NAMESPACE_DEPRECATION_WARNING -DEPICS_CALL_DLL
  override CXXFLAGS += -wd4101 -wd4244 -wd4250 -wd4267 -wd4275 -w44355 -w44344 -w44251 -I$(EPICS_BASE)/include/compiler/msvc -I$(EPICS_BASE)/include/os/WIN32 -I$(SDDS_REPO)/lzma -permissive -D_SILENCE_TR1_NAMESPACE_DEPRECATION_WARNING -DEPICS_CALL_DLL
  PROD_LIBS += runControl.lib $(GSL_LINK_LIBS)
  PROD_LIBS_SDDS = mdbcommon.lib matlib.lib fftpack.lib SDDS1.lib namelist.lib rpnlib.lib mdbmth.lib mdblib.lib lzma.lib z.lib
  PROD_SYS_LIBS += $(EPICS_LIBS) ws2_32.lib
  LIB_LINK_DIRS += -LIBPATH:$(SDDS_REPO)/lib/$(OS)-$(ARCH) -LIBPATH:$(EPICS_BASE)/lib/$(EPICS_HOST)-$(EPICS_ARCH)
endif
CUSTOM_LINK_PRODUCTS += sddssynchlog sddsmonitor sddsstatmon sddsvmonitor sddswmonitor BPS16monitor squishPVs sddsalarmlog toggle sddslogger sddsfeedforward sdds2dfeedforward sddspcas sddsglitchlogger sddsoptimize sddspvtest sddslogonchange sddswput sddsbcontrol sddscasr sddsimagemonitor makesrbump sddsexperiment sddsvexperiment sddspvalogger sddswget sddspvasaverestore sddspvaglitchlogger sddscainfo sddspermissive sddspvacontrollaw sumSignalLifetime sddsSoftIOC

# Compile legacy input readers for compatibility tests without changing the
# production program list. These programs stay in OBJ_DIR and are not
# installed. MSVC lacks <pthread.h> (getinjectiontrajectory) and <sys/time.h>
# (makeboosterbump), so those two are not built on Windows.
LEGACY_TEST_PROD = sddswgetdata sddstransferFFtoWaveform sddstransferscalartowaveform \
                  sddsSubtractDispersionOrbit srinitbpmvector srinitcorrvector srinitvector
ifneq ($(OS), Windows)
  LEGACY_TEST_PROD += getinjectiontrajectory makeboosterbump
endif
LEGACY_TEST_TARGETS = $(addprefix $(OBJ_DIR)/,$(addsuffix $(EXEEXT),$(LEGACY_TEST_PROD)))
BUILD_OBJECTS += $(addprefix $(OBJ_DIR)/,$(addsuffix .$(OBJEXT),$(LEGACY_TEST_PROD)))
LEGACY_CORR_TARGETS = $(addprefix $(OBJ_DIR)/,$(addsuffix $(EXEEXT),srinitcorrvector srinitvector))
BUILD_OBJECTS += $(OBJ_DIR)/SDDSsrcorr.$(OBJEXT)

# Unit checks for sddswget's PVA conversions. softIocPVA cannot serve every
# pvData array type, so the program builds the arrays itself. It is not installed.
UNIT_TEST_PROD = pvaWaveformTest
UNIT_TEST_TARGETS = $(addprefix $(OBJ_DIR)/,$(addsuffix $(EXEEXT),$(UNIT_TEST_PROD)))
BUILD_OBJECTS += $(addprefix $(OBJ_DIR)/,$(addsuffix .$(OBJEXT),$(UNIT_TEST_PROD)))

include ../Makefile.build

$(OBJ_DIR)/pvaSDDS.$(OBJEXT) $(OBJ_DIR)/sddspvasaverestore.$(OBJEXT) \
$(OBJ_DIR)/SDDSepics.$(OBJEXT) $(OBJ_DIR)/sddscasr.$(OBJEXT): ../epicsNumeric.h
$(OBJ_DIR)/pvaSDDS.$(OBJEXT) $(OBJ_DIR)/sddscasr.$(OBJEXT): ../caReadBatch.h

$(OBJ_DIR)/sddssynchlog$(EXEEXT): $(sddssynchlog_OBJS) $(PROD_DEPS)
	$(LINKEXE) $(OUTPUTEXE) $(sddssynchlog_OBJS) $(LDFLAGS) $(LIB_LINK_DIRS) $(PROD_LIBS) $(PROD_LIBS_SDDS) $(PROD_SYS_LIBS)

$(OBJ_DIR)/sddsmonitor$(EXEEXT): $(sddsmonitor_OBJS) $(PROD_DEPS)
	$(LINKEXE) $(OUTPUTEXE) $(sddsmonitor_OBJS) $(LDFLAGS) $(LIB_LINK_DIRS) $(PROD_LIBS) $(PROD_LIBS_SDDS) $(PROD_SYS_LIBS)

$(OBJ_DIR)/sddsstatmon$(EXEEXT): $(sddsstatmon_OBJS) $(PROD_DEPS)
	$(LINKEXE) $(OUTPUTEXE) $(sddsstatmon_OBJS) $(LDFLAGS) $(LIB_LINK_DIRS) $(PROD_LIBS) $(PROD_LIBS_SDDS) $(PROD_SYS_LIBS)

$(OBJ_DIR)/sddsvmonitor$(EXEEXT): $(sddsvmonitor_OBJS) $(PROD_DEPS)
	$(LINKEXE) $(OUTPUTEXE) $(sddsvmonitor_OBJS) $(LDFLAGS) $(LIB_LINK_DIRS) $(PROD_LIBS) $(PROD_LIBS_SDDS) $(PROD_SYS_LIBS)

$(OBJ_DIR)/sddswmonitor$(EXEEXT): $(sddswmonitor_OBJS) $(PROD_DEPS)
	$(LINKEXE) $(OUTPUTEXE) $(sddswmonitor_OBJS) $(LDFLAGS) $(LIB_LINK_DIRS) $(PROD_LIBS) $(PROD_LIBS_SDDS) $(PROD_SYS_LIBS)

$(OBJ_DIR)/BPS16monitor$(EXEEXT): $(BPS16monitor_OBJS) $(PROD_DEPS)
	$(LINKEXE) $(OUTPUTEXE) $(BPS16monitor_OBJS) $(LDFLAGS) $(LIB_LINK_DIRS) $(PROD_LIBS) $(PROD_LIBS_SDDS) $(PROD_SYS_LIBS)

$(OBJ_DIR)/squishPVs$(EXEEXT): $(squishPVs_OBJS) $(PROD_DEPS)
	$(LINKEXE) $(OUTPUTEXE) $(squishPVs_OBJS) $(LDFLAGS) $(LIB_LINK_DIRS) $(PROD_LIBS) $(PROD_LIBS_SDDS) $(PROD_SYS_LIBS)

$(OBJ_DIR)/sddsalarmlog$(EXEEXT): $(sddsalarmlog_OBJS) $(PROD_DEPS)
	$(LINKEXE) $(OUTPUTEXE) $(sddsalarmlog_OBJS) $(LDFLAGS) $(LIB_LINK_DIRS) $(PROD_LIBS) $(PROD_LIBS_SDDS) $(PROD_SYS_LIBS)

$(OBJ_DIR)/toggle$(EXEEXT): $(toggle_OBJS) $(PROD_DEPS)
	$(LINKEXE) $(OUTPUTEXE) $(toggle_OBJS) $(LDFLAGS) $(LIB_LINK_DIRS) $(PROD_LIBS) $(PROD_LIBS_SDDS) $(PROD_SYS_LIBS)

$(OBJ_DIR)/sddslogger$(EXEEXT): $(sddslogger_OBJS) $(PROD_DEPS)
	$(LINKEXE) $(OUTPUTEXE) $(sddslogger_OBJS) $(LDFLAGS) $(LIB_LINK_DIRS) $(PROD_LIBS) $(PROD_LIBS_SDDS) $(PROD_SYS_LIBS)

$(OBJ_DIR)/sddsfeedforward$(EXEEXT): $(sddsfeedforward_OBJS) $(PROD_DEPS)
	$(LINKEXE) $(OUTPUTEXE) $(sddsfeedforward_OBJS) $(LDFLAGS) $(LIB_LINK_DIRS) $(PROD_LIBS) $(PROD_LIBS_SDDS) $(PROD_SYS_LIBS)

$(OBJ_DIR)/sdds2dfeedforward$(EXEEXT): $(sdds2dfeedforward_OBJS) $(PROD_DEPS)
	$(LINKEXE) $(OUTPUTEXE) $(sdds2dfeedforward_OBJS) $(LDFLAGS) $(LIB_LINK_DIRS) $(PROD_LIBS) $(PROD_LIBS_SDDS) $(PROD_SYS_LIBS)

$(OBJ_DIR)/sddspcas$(EXEEXT): $(sddspcas_OBJS) $(PROD_DEPS)
	$(LINKEXE) $(OUTPUTEXE) $(sddspcas_OBJS) $(LDFLAGS) $(LIB_LINK_DIRS) $(PROD_LIBS) $(PROD_LIBS_SDDS) \
	  $(if $(PCAS_LIB_DIR),$(PCAS_LIB_DIR)/libcas.a $(PCAS_LIB_DIR)/libgdd.a,) \
	  $(PROD_SYS_LIBS)

$(OBJ_DIR)/sddsglitchlogger$(EXEEXT): $(sddsglitchlogger_OBJS) $(PROD_DEPS)
	$(LINKEXE) $(OUTPUTEXE) $(sddsglitchlogger_OBJS) $(LDFLAGS) $(LIB_LINK_DIRS) $(PROD_LIBS) $(PROD_LIBS_SDDS) $(PROD_SYS_LIBS)

$(OBJ_DIR)/sddsoptimize$(EXEEXT): $(sddsoptimize_OBJS) $(PROD_DEPS)
	$(LINKEXE) $(OUTPUTEXE) $(sddsoptimize_OBJS) $(LDFLAGS) $(LIB_LINK_DIRS) $(PROD_LIBS) $(PROD_LIBS_SDDS) $(PROD_SYS_LIBS)

$(OBJ_DIR)/sddspvtest$(EXEEXT): $(sddspvtest_OBJS) $(PROD_DEPS)
	$(LINKEXE) $(OUTPUTEXE) $(sddspvtest_OBJS) $(LDFLAGS) $(LIB_LINK_DIRS) $(PROD_LIBS) $(PROD_LIBS_SDDS) $(PROD_SYS_LIBS)

$(OBJ_DIR)/sddslogonchange$(EXEEXT): $(sddslogonchange_OBJS) $(PROD_DEPS)
	$(LINKEXE) $(OUTPUTEXE) $(sddslogonchange_OBJS) $(LDFLAGS) $(LIB_LINK_DIRS) $(PROD_LIBS) $(PROD_LIBS_SDDS) $(PROD_SYS_LIBS)

$(OBJ_DIR)/sddswput$(EXEEXT): $(sddswput_OBJS) $(PROD_DEPS)
	$(LINKEXE) $(OUTPUTEXE) $(sddswput_OBJS) $(LDFLAGS) $(LIB_LINK_DIRS) $(PROD_LIBS) $(PROD_LIBS_SDDS) $(PROD_SYS_LIBS)

$(OBJ_DIR)/sddsbcontrol$(EXEEXT): $(sddsbcontrol_OBJS) $(PROD_DEPS)
	$(LINKEXE) $(OUTPUTEXE) $(sddsbcontrol_OBJS) $(LDFLAGS) $(LIB_LINK_DIRS) $(PROD_LIBS) $(PROD_LIBS_SDDS) $(PROD_SYS_LIBS)

$(OBJ_DIR)/sddscasr$(EXEEXT): $(sddscasr_OBJS) $(PROD_DEPS)
	$(LINKEXE) $(OUTPUTEXE) $(sddscasr_OBJS) $(LDFLAGS) $(LIB_LINK_DIRS) $(PROD_LIBS) $(PROD_LIBS_SDDS) $(PROD_SYS_LIBS)

$(OBJ_DIR)/sddsimagemonitor$(EXEEXT): $(sddsimagemonitor_OBJS) $(PROD_DEPS)
	$(LINKEXE) $(OUTPUTEXE) $(sddsimagemonitor_OBJS) $(LDFLAGS) $(LIB_LINK_DIRS) $(PROD_LIBS) $(PROD_LIBS_SDDS) $(PROD_SYS_LIBS)

$(OBJ_DIR)/makesrbump$(EXEEXT): $(makesrbump_OBJS) $(PROD_DEPS)
	$(LINKEXE) $(OUTPUTEXE) $(makesrbump_OBJS) $(LDFLAGS) $(LIB_LINK_DIRS) $(PROD_LIBS) $(PROD_LIBS_SDDS) $(PROD_SYS_LIBS)

$(OBJ_DIR)/sddsexperiment$(EXEEXT): $(OBJ_DIR)/sddsexperiment.h $(sddsexperiment_OBJS) $(PROD_DEPS)
	$(LINKEXE) $(OUTPUTEXE) $(sddsexperiment_OBJS) $(LDFLAGS) $(LIB_LINK_DIRS) $(PROD_LIBS) $(PROD_LIBS_SDDS) $(PROD_SYS_LIBS)

$(OBJ_DIR)/sddsexperiment.$(OBJEXT): $(OBJ_DIR)/sddsexperiment.h
$(OBJ_DIR)/sddsvexperiment.$(OBJEXT): $(OBJ_DIR)/sddsvexperiment.h

$(OBJ_DIR)/sddsexperiment.h: sddsexperiment.nl
	$(SDDS_REPO)/bin/$(OS)-$(ARCH)/nlpp sddsexperiment.nl $(OBJ_DIR)/sddsexperiment.h

$(OBJ_DIR)/sddsvexperiment$(EXEEXT): $(OBJ_DIR)/sddsvexperiment.h $(sddsvexperiment_OBJS) $(PROD_DEPS)
	$(LINKEXE) $(OUTPUTEXE) $(sddsvexperiment_OBJS) $(LDFLAGS) $(LIB_LINK_DIRS) $(PROD_LIBS) $(PROD_LIBS_SDDS) $(PROD_SYS_LIBS)

$(OBJ_DIR)/sddsvexperiment.h: sddsvexperiment.nl
	$(SDDS_REPO)/bin/$(OS)-$(ARCH)/nlpp sddsvexperiment.nl $(OBJ_DIR)/sddsvexperiment.h

$(OBJ_DIR)/sddspvalogger$(EXEEXT): $(sddspvalogger_OBJS) $(PROD_DEPS)
	$(LINKEXE) $(OUTPUTEXE) $(sddspvalogger_OBJS) $(LDFLAGS) $(LIB_LINK_DIRS) $(PROD_LIBS) $(PROD_LIBS_SDDS) $(PROD_SYS_LIBS)

$(OBJ_DIR)/sddswget$(EXEEXT): $(sddswget_OBJS) $(PROD_DEPS)
	$(LINKEXE) $(OUTPUTEXE) $(sddswget_OBJS) $(LDFLAGS) $(LIB_LINK_DIRS) $(PROD_LIBS) $(PROD_LIBS_SDDS) $(PROD_SYS_LIBS)

$(OBJ_DIR)/sddspvasaverestore$(EXEEXT): $(sddspvasaverestore_OBJS) $(PROD_DEPS)
	$(LINKEXE) $(OUTPUTEXE) $(sddspvasaverestore_OBJS) $(LDFLAGS) $(LIB_LINK_DIRS) $(PROD_LIBS) $(PROD_LIBS_SDDS) $(PROD_SYS_LIBS)

$(OBJ_DIR)/sddspvaglitchlogger$(EXEEXT): $(sddspvaglitchlogger_OBJS) $(PROD_DEPS)
	$(LINKEXE) $(OUTPUTEXE) $(sddspvaglitchlogger_OBJS) $(LDFLAGS) $(LIB_LINK_DIRS) $(PROD_LIBS) $(PROD_LIBS_SDDS) $(PROD_SYS_LIBS)

$(OBJ_DIR)/sddscainfo$(EXEEXT): $(sddscainfo_OBJS) $(PROD_DEPS)
	$(LINKEXE) $(OUTPUTEXE) $(sddscainfo_OBJS) $(LDFLAGS) $(LIB_LINK_DIRS) $(PROD_LIBS) $(PROD_LIBS_SDDS) $(PROD_SYS_LIBS)
 
$(OBJ_DIR)/sddspermissive$(EXEEXT): $(sddspermissive_OBJS) $(PROD_DEPS)
	$(LINKEXE) $(OUTPUTEXE) $(sddspermissive_OBJS) $(LDFLAGS) $(LIB_LINK_DIRS) $(PROD_LIBS) $(PROD_LIBS_SDDS) $(PROD_SYS_LIBS)
 
$(OBJ_DIR)/sddspvacontrollaw$(EXEEXT): $(sddspvacontrollaw_OBJS) $(PROD_DEPS)
	$(LINKEXE) $(OUTPUTEXE) $(sddspvacontrollaw_OBJS) $(LDFLAGS) $(LIB_LINK_DIRS) $(PROD_LIBS) $(PROD_LIBS_SDDS) $(PROD_SYS_LIBS)

$(OBJ_DIR)/sumSignalLifetime$(EXEEXT): $(sumSignalLifetime_OBJS) $(PROD_DEPS)
	$(LINKEXE) $(OUTPUTEXE) $(sumSignalLifetime_OBJS) $(LDFLAGS) $(LIB_LINK_DIRS) $(PROD_LIBS) $(PROD_LIBS_SDDS) $(PROD_SYS_LIBS)

$(OBJ_DIR)/sddsSoftIOC$(EXEEXT): $(sddsSoftIOC_OBJS) $(PROD_DEPS)
	$(LINKEXE) $(OUTPUTEXE) $(sddsSoftIOC_OBJS) $(LDFLAGS) $(LIB_LINK_DIRS) $(PROD_LIBS) $(PROD_LIBS_SDDS) $(PROD_SYS_LIBS)

.PHONY: sddsSoftIOC
sddsSoftIOC: $(OBJ_DIR) $(BIN_DIR) $(OBJ_DIR)/sddsSoftIOC$(EXEEXT)
	$(MAKE) install-programs INSTALL_PROGRAMS="$(OBJ_DIR)/sddsSoftIOC$(EXEEXT)"

TEST_PROD_TARGETS = $(FULLPROD) $(LEGACY_TEST_TARGETS) $(UNIT_TEST_TARGETS)

$(UNIT_TEST_TARGETS): %$(EXEEXT): %.$(OBJEXT) $(PROD_DEPS)
	$(LINKEXE) $(OUTPUTEXE) $< $(LDFLAGS) $(LIB_LINK_DIRS) $(PROD_LIBS) $(PROD_LIBS_SDDS) $(PROD_SYS_LIBS)

$(LEGACY_TEST_TARGETS): %$(EXEEXT): %.$(OBJEXT) $(OBJ_DIR)/SDDSepics.$(OBJEXT) $(PROD_DEPS)
	$(LINKEXE) $(OUTPUTEXE) $< $(OBJ_DIR)/SDDSepics.$(OBJEXT) $(LEGACY_EXTRA_OBJS) $(LDFLAGS) $(LIB_LINK_DIRS) $(PROD_LIBS) $(PROD_LIBS_SDDS) $(PROD_SYS_LIBS)

$(LEGACY_CORR_TARGETS): LEGACY_EXTRA_OBJS = $(OBJ_DIR)/SDDSsrcorr.$(OBJEXT)
$(LEGACY_CORR_TARGETS): $(OBJ_DIR)/SDDSsrcorr.$(OBJEXT)

.PHONY: test-programs
test-programs: $(OBJ_DIR) $(BIN_DIR) $(TEST_PROD_TARGETS) install-programs
	@true
