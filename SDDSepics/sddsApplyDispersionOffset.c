/*************************************************************************\
 * Copyright (c) 2002 The University of Chicago, as Operator of Argonne
 * National Laboratory.
 * Copyright (c) 2002 The Regents of the University of California, as
 * Operator of Los Alamos National Laboratory.
 * This file is distributed subject to a Software License Agreement found
 * in the file LICENSE that is included with this distribution. 
\*************************************************************************/

/* program: sddsApplyDispersionOffset.c
 * purpose: writes the dispersion orbit from ID energy loss to the <bpm>:x:Offset4C PVs
 * input: response matrix file of dispersion vs. ID energy loss.
 *      Columns: ElementName (string, bpm name), S<nn>ID:USID and S<nn>ID:DSID (double)
 *
 * Michael Borland, 2001.
 * Hairong Shang, 2019 
 * Louis Emery 2026
 */
#include "mdb.h"
#include "scan.h"
#include "match_string.h"
#include "SDDS.h"
#include "sddsInput.h"
#include "SDDSepics.h"
#include <time.h>
#if !defined(vxWorks)
#  include <sys/timeb.h>
#endif
/*#include <chandata.h>*/
#include <signal.h>
#ifdef _WIN32
#  include <windows.h>
#  include <process.h>
#  define usleep(usecs) Sleep(usecs / 1000)
#else
#  include <unistd.h>
#endif
#include <alarm.h>
#if defined(vxWorks)
#  include <taskLib.h>
#  include <taskVarLib.h>
#  include <taskHookLib.h>
#  include <sysLib.h>
#endif

#ifdef _WIN32
#  include <windows.h>
#  define usleep(usecs) Sleep(usecs / 1000)
#  define sleep(sec) Sleep(sec * 1000)
#else
#  include <unistd.h>
#endif

#if defined(DBAccess)
#  include "dbDefs.h"
#  include "dbAccess.h"
#  include "errlog.h"
#  include "link.h"
#else
#  include <cadef.h>
#endif
#include <epicsVersion.h>

#ifdef USE_RUNCONTROL
#  include <libruncontrol.h>
#endif

#ifdef USE_LOGDAEMON
#  include <logDaemonLib.h>
#endif

void interrupt_handler(int sig);
void interrupt_handler2(int sig);
void sigint_interrupt_handler(int sig);
void rc_interrupt_handler();

#define CLO_PENDIOTIME 0
#define CLO_INTERVAL 1
#define CLO_RUNCONTROL 2
#define CLO_DRY_RUN 3
#define CLO_VERBOSE 4
#define CLO_STEPS 5
#define CLO_INFINITELOOP 6
#define CLO_ID_SECTOR_FILE 7
#define CLO_BEAM_ENERGY 8
#define COMMANDLINE_OPTIONS 9
char *commandline_option[COMMANDLINE_OPTIONS] = {
  "pendiotime", "interval", "runControl", "dryRun", "verbose", "steps", "infiniteLoop", "IDsectorFile", "beamEnergy"};

/* remove mention of rf bpm setpoints. We will be writing to Offset4C for x-plane rf bpms */
/* There is no rf bpm waveforms to write to. We allow the aggregator to get updates from scalar epics pvs */
/* dispersion response from rf cavities are not taken into account. We assume all rf bpm setpoints have absorbed that orbit */
static char *USAGE1 = "sddsApplyDispersionOffset <responseFile>\n\
    [-pendIOtime=<seconds>] [-interval=<seconds>] [-runControl=pv=<string>,pingTimeOut=<value>,pingTimeInterval=<value>,description=<string>] \n\
    [-dryRun] [-verbose] [-steps=<integer>] [-infiniteLoop] [-IDsectorFile=<filename>] [-beamEnergy=<energy-in-GeV>] \n\
sddsApplyDispersionOffset does following:\n\
<bpm>:x:Offset4C  <-  dispersionOrbit \n\
the dispersionOrbit is computed from dispersion response matrix and energy loss at each ID. \n\n\
responseFile       response matrix file for dispersion (units m) vs. ID energy loss (deltap/p).\n\
                   Column ElementName gives the bpm names (e.g. S01A:P3); columns S<nn>ID:USID and S<nn>ID:DSID\n\
                   give the response to the upstream and downstream IDs listed in the IDsectorFile.\n\
interval           provide the looping interval \n\
runcontrol         provide runcontrol pv information \n\
dryRun             if provided in dryRun mode, the Offset4C pvs will not be updated; the computed offsets are printed at each step.\n\
                   -steps, -interval, -infiniteLoop and -runControl work as in normal mode.\n\
steps              number of steps to run.\n\
infiniteLoop       if given, it will run endless.\n\
IDsectorFile       provided ID information: columns Sector, Upstream and Downstream. The energy loss is read from\n\
                   S<nn>ID:USID:EnergyM and S<nn>ID:DSID:EnergyM. (default use /home/helios/oagData/sr/IDs/sectors.sdds)\n\
verbose            print out the message \n\
beamEnergy         beam energy in GeV, default is 6 GeV\n\
Program by H. Shang, L. Emery.\n\
Link date: "__DATE__
                      " "__TIME__
                      ", SVN revision: " SVN_VERSION ", " EPICS_VERSION_STRING "\n";

typedef struct
{
  long step, steps, dryRun, verbose;
  double interval, *elapsedTime, *epochTime;
  char *searchPath;
  double pendIOTime;
  char *inputfile;
} LOOP_PARAM;

typedef struct {
  double **resp_data;
  double *delta_setpoint; /*computed from response matrix and energy loss */
  double *offsetReadback;
  char **bpmName, **IDname;
  chid *energyID;
  chid *offsetID; /* <bpmName>:x:Offset4C, one for each bpm */
  double *energyLoss;
  int32_t resp_rows, IDs;
  /*validIDs is the sum of valid ds and us ID */
  /*resp_data is in row order, one row for each bpm */
} RESPONSE_MATRIX;

#ifdef USE_RUNCONTROL
typedef struct
{
  char *PV, *Desc; /* name of run control PV and run control description PV */
  double pingInterval;
  float pingTimeout;
  char message[39], handle[256];
  long alarmSeverity;
  int status;
#  if !defined(vxWorks)
  RUNCONTROL_INFO rcInfo;
#  endif
} RUNCONTROL_PARAM;

RUNCONTROL_PARAM rcParam; /* need to be global because some quantities are used
                             in signal and interrupt handlers */

int runControlPingWhileSleep(double sleepTime, LOOP_PARAM *loopParam);
#endif

volatile int sigint = 0;
/* set if Channel Access reports a problem later than the call that caused it, such as a refused write */
volatile int caException = 0;

#define FPINFO stdout

void InitializeLoopParam(LOOP_PARAM *loopParam);

void readResponseDataAndIDsectorFile(char *respFile, char *IDsectorFile, RESPONSE_MATRIX *resp_matrix, double pendIOTime);

void free_response_memory(RESPONSE_MATRIX *resp_matrix);

void offsetExceptionHandler(struct exception_handler_args args);

long computeOffsets(RESPONSE_MATRIX *resp_matrix, double beamEnergy);

long confirmWrites(RESPONSE_MATRIX *resp_matrix, double pendIOTime);

int main(int argc, char **argv) {
#ifdef USE_RUNCONTROL
  unsigned long dummyFlags;
#endif
  SCANNED_ARG *scArg;
  long i_arg, i;
  LOOP_PARAM loopParam;
  long infinite = 0;
  char *IDsectorFile = NULL;
  double lastRCPingTime = 0.0, timeLeft, targetTime, startTime0, beamEnergy = 6;
  RESPONSE_MATRIX resp_matrix;

  startTime0 = getTimeInSecs();
  /*initialize rcParam */
#ifdef USE_RUNCONTROL
  rcParam.PV = rcParam.Desc = NULL;
  /* pingInterval should be short enough so
     that operators get a response from an abort command */
  rcParam.pingInterval = 2;
  rcParam.pingTimeout = 10;
  rcParam.alarmSeverity = NO_ALARM;
#endif
  signal(SIGINT, sigint_interrupt_handler);
  signal(SIGTERM, sigint_interrupt_handler);
  signal(SIGILL, interrupt_handler);
  signal(SIGABRT, interrupt_handler);
  signal(SIGFPE, interrupt_handler);
  signal(SIGSEGV, interrupt_handler);
#ifndef _WIN32
  signal(SIGHUP, interrupt_handler);
  signal(SIGQUIT, sigint_interrupt_handler);
  signal(SIGTRAP, interrupt_handler);
  signal(SIGBUS, interrupt_handler);
#endif

  SDDS_RegisterProgramName(argv[0]);

  argc = scanargs(&scArg, argc, argv);
  if (argc == 1) {
    fprintf(stderr, "%s\n", USAGE1);
    exit(1);
  }
  InitializeLoopParam(&loopParam);

  for (i_arg = 1; i_arg < argc; i_arg++) {
    if (scArg[i_arg].arg_type == OPTION) {
      delete_chars(scArg[i_arg].list[0], "_");
      switch (match_string(scArg[i_arg].list[0], commandline_option, COMMANDLINE_OPTIONS, 0)) {
      case CLO_PENDIOTIME:
        if (scArg[i_arg].n_items != 2 || sscanf(scArg[i_arg].list[1], "%lf", &loopParam.pendIOTime) != 1 ||
            loopParam.pendIOTime <= 0)
          bomb("invalid -pendIOtime syntax\n", NULL);
        break;
      case CLO_DRY_RUN:
        loopParam.dryRun = 1;
        break;
      case CLO_INTERVAL:
        if (scArg[i_arg].n_items != 2 || sscanf(scArg[i_arg].list[1], "%lf", &loopParam.interval) != 1 ||
            loopParam.interval <= 0)
          bomb("invalid -interval syntax\n", NULL);
        break;
      case CLO_BEAM_ENERGY:
        if (scArg[i_arg].n_items != 2)
          bomb("invalid -beamEnergy syntax\n", NULL);
        if (!get_double(&beamEnergy, scArg[i_arg].list[1]))
          SDDS_Bomb("Invalid value provided for beamEnergy!");
        if (!isfinite(beamEnergy) || beamEnergy <= 0)
          SDDS_Bomb("The value of beamEnergy must be greater than zero!");
        break;
      case CLO_RUNCONTROL:
#ifdef USE_RUNCONTROL
        scArg[i_arg].n_items -= 1;
        if ((scArg[i_arg].n_items < 0) ||
            !scanItemList(&dummyFlags, scArg[i_arg].list + 1, &scArg[i_arg].n_items, 0,
                          "pv", SDDS_STRING, &rcParam.PV, 1, 0,
                          "pingTimeout", SDDS_FLOAT, &rcParam.pingTimeout, 1, 0,
                          "pingTimeInterval", SDDS_DOUBLE, &rcParam.pingInterval, 1, 0,
                          "description", SDDS_STRING, &rcParam.Desc, 1, 0,
                          NULL) ||
            !rcParam.PV)
          bomb("bad -runControlPV syntax", "-runcontrol=pv=<string>,pingTimeout=<value>,pingInterval=<value>,description=<string>");
        rcParam.pingTimeout *= 1000;
        if (rcParam.pingTimeout < 0) {
          fprintf(stderr, "Ping timeout for run control PV should be >= 0.");
          exit(1);
        }
        scArg[i_arg].n_items += 1;
#else
        fprintf(stderr, "runControl is not available. Option -runControlPV ignored.\n");
#endif
        break;
      case CLO_VERBOSE:
        loopParam.verbose = 1;
        break;
      case CLO_STEPS:
        if (scArg[i_arg].n_items != 2 || sscanf(scArg[i_arg].list[1], "%ld", &loopParam.steps) != 1 ||
            loopParam.steps <= 0)
          bomb("invalid -steps syntax\n", NULL);
        break;
      case CLO_INFINITELOOP:
        infinite = 1;
        break;
      case CLO_ID_SECTOR_FILE:
        if (scArg[i_arg].n_items != 2)
          bomb("invalid -IDsectorFile syntax\n", NULL);
        SDDS_CopyString(&IDsectorFile, scArg[i_arg].list[1]);
        break;
      default:
        fprintf(stderr, "Unrecognized option given: %s.\n", scArg[i_arg].list[0]);
        exit(1);
      }
    } else {
      if (!loopParam.inputfile)
        loopParam.inputfile = scArg[i_arg].list[0];
      else
        bomb("Too many filenames given", NULL);
    }
  }
  if (infinite)
    loopParam.steps = INT_MAX;
  if (!loopParam.inputfile)
    SDDS_Bomb("no response filename");
  if (!IDsectorFile)
    SDDS_CopyString(&IDsectorFile, "/home/helios/oagData/sr/IDs/sectors.sdds");

#ifdef USE_RUNCONTROL
  if (rcParam.PV && !rcParam.Desc) {
    fprintf(stderr, "The runControl description should not be null!");
    exit(1);
  }
#endif
  /* The run control library uses its own context, and returns to this one after every call.
     That is possible only for a context with preemptive callbacks. */
  if (ca_context_create(ca_enable_preemptive_callback) != ECA_NORMAL) {
    fprintf(stderr, "Unable to initiate channel access context\n");
    exit(1);
  }
  ca_add_exception_event(offsetExceptionHandler, NULL);

#ifdef USE_RUNCONTROL
  if (rcParam.PV) {
    if (loopParam.pendIOTime * 1000 > rcParam.pingTimeout) {
      /* runcontrol will time out if CA connection
         takes longer than its timeout, so the runcontrol ping timeout should be longer
         than the pendIOTime*/
      rcParam.pingTimeout = (loopParam.pendIOTime + 10) * 1000;
    }
    rcParam.handle[0] = (char)0;
    rcParam.Desc = (char *)realloc(rcParam.Desc, 41 * sizeof(char));
    rcParam.PV = (char *)realloc(rcParam.PV, 41 * sizeof(char));

    rcParam.status = runControlInit(rcParam.PV,
                                    rcParam.Desc,
                                    rcParam.pingTimeout,
                                    rcParam.handle,
                                    &(rcParam.rcInfo),
                                    30.0);
    if (rcParam.status != RUNCONTROL_OK) {
      fprintf(stderr, "Error initializing run control.\n");
      if (rcParam.status == RUNCONTROL_DENIED) {
        fprintf(stderr, "Another application instance is using the same runcontrol record,\n\tor has the same description string,\n\tor the runcontrol record has not been cleared from previous use.\n");
      }
      exit(1);
    }
  }
#endif
  /* releases the run control record, so it must not be called before the record is ours */
  atexit(rc_interrupt_handler);
#ifdef USE_RUNCONTROL
  if (rcParam.PV) {
    runControlPingWhileSleep(0.0, &loopParam);
    lastRCPingTime = getTimeInSecs();
    strcpy(rcParam.message, "Running");
    rcParam.status = runControlLogMessage(rcParam.handle, rcParam.message, NO_ALARM, &(rcParam.rcInfo));
    if (rcParam.status != RUNCONTROL_OK) {
      fprintf(stderr, "Unable tp write status message and alarm severity\n");
      exit(1);
    }
  }
#endif

  if (loopParam.verbose) {
    fprintf(FPINFO, "Reading response file %s and setup CA connections.\n", loopParam.inputfile);
    fflush(FPINFO);
  }
  readResponseDataAndIDsectorFile(loopParam.inputfile, IDsectorFile, &resp_matrix, loopParam.pendIOTime);

  /*********************
   * Iteration loop    *
   *********************/
  if (loopParam.verbose) {
    fprintf(FPINFO, "At %lf seconds starting loop of %ld steps.\n", getTimeInSecs() - startTime0, loopParam.steps);
    fflush(FPINFO);
  }
#ifdef USE_RUNCONTROL
  if (rcParam.PV) {
    strcpy(rcParam.message, "Iterations started");
    rcParam.status = runControlLogMessage(rcParam.handle, rcParam.message, NO_ALARM, &(rcParam.rcInfo));
    if (rcParam.status != RUNCONTROL_OK) {
      fprintf(stderr, "Unable to write status message and alarm severity\n");
      exit(1);
    }
  }
#endif

  targetTime = getTimeInSecs();
  for (loopParam.step = 0; loopParam.step < loopParam.steps; loopParam.step++) {
    if (loopParam.verbose) {
      fprintf(stdout, "Step %ld at %f seconds\n", loopParam.step, getTimeInSecs() - startTime0);
      fflush(stdout);
    }
    /*read energy loss */
    for (i = 0; i < resp_matrix.IDs; i++) {
#ifdef USE_RUNCONTROL
      if (rcParam.PV) {
        if (getTimeInSecs() >= lastRCPingTime + 2) {
          lastRCPingTime = getTimeInSecs();
          runControlPingWhileSleep(0.0, &loopParam);
        }
      }
#endif
      if (ca_get(DBR_DOUBLE, resp_matrix.energyID[i], &resp_matrix.energyLoss[i]) != ECA_NORMAL) {
        fprintf(stderr, "Error reading ID %s energy loss\n", resp_matrix.IDname[i]);
        exit(1);
      }
    }
    if (ca_pend_io(loopParam.pendIOTime) != ECA_NORMAL) {
      fprintf(stderr, "Error: problem reading the energy loss of some IDs\n");
      exit(1);
    }
#ifdef USE_RUNCONTROL
    if (rcParam.PV) {
      if (getTimeInSecs() >= lastRCPingTime + 2) {
        lastRCPingTime = getTimeInSecs();
        runControlPingWhileSleep(0.0, &loopParam);
      }
    }
#endif
    if (!computeOffsets(&resp_matrix, beamEnergy)) {
      fprintf(stderr, "Error: no offsets were written for step %ld\n", loopParam.step);
      exit(1);
    }
    if (loopParam.dryRun) {
      for (i = 0; i < resp_matrix.resp_rows; i++)
        fprintf(stdout, "%s:x:Offset4C = %g\n", resp_matrix.bpmName[i], resp_matrix.delta_setpoint[i]);
      if (loopParam.verbose)
        fprintf(stdout, "At %lf seconds, pretending writing Offset4C pvs done.\n", getTimeInSecs() - startTime0);
      fflush(stdout);
    }
    if (!loopParam.dryRun) {
      for (i = 0; i < resp_matrix.resp_rows; i++) {
        if (!ca_read_access(resp_matrix.offsetID[i])) {
          fprintf(stderr, "Error: cannot read back %s, no offsets written for this step\n", ca_name(resp_matrix.offsetID[i]));
          exit(1);
        }
      }
      for (i = 0; i < resp_matrix.resp_rows; i++) {
#ifdef USE_RUNCONTROL
        if (rcParam.PV) {
          if (getTimeInSecs() >= lastRCPingTime + 2) {
            lastRCPingTime = getTimeInSecs();
            runControlPingWhileSleep(0.0, &loopParam);
          }
        }
#endif
        if (ca_put(DBR_DOUBLE, resp_matrix.offsetID[i], &resp_matrix.delta_setpoint[i]) != ECA_NORMAL) {
          fprintf(stderr, "Error setting %s:x:Offset4C\n", resp_matrix.bpmName[i]);
          exit(1);
        }
      }
      if (!confirmWrites(&resp_matrix, loopParam.pendIOTime)) {
        fprintf(stderr, "Error: could not confirm the offsets for step %ld\n", loopParam.step);
        exit(1);
      }
#ifdef USE_RUNCONTROL
      if (rcParam.PV) {
        if (getTimeInSecs() >= lastRCPingTime + 2) {
          lastRCPingTime = getTimeInSecs();
          runControlPingWhileSleep(0.0, &loopParam);
        }
      }
#endif
      if (loopParam.verbose) {
        fprintf(stdout, "At %lf seconds, writing Offset4C pvs done.\n", getTimeInSecs() - startTime0);
        fflush(stdout);
      }
    }

    targetTime += loopParam.interval;
    timeLeft = targetTime - getTimeInSecs();
    if (timeLeft < 0) {
      /* if the runcontrol PV had been paused for a long time, say, the target
         time is no longer valid, since it is substantially in the past.
         The target time should be reset to now.
      */
      targetTime = getTimeInSecs();
      timeLeft = 0;
    }
#ifdef USE_RUNCONTROL
    if (rcParam.PV) {
      lastRCPingTime = getTimeInSecs();
      runControlPingWhileSleep(timeLeft, &loopParam);
    } else {
      oag_ca_pend_event(timeLeft, &sigint);
    }
#else
    oag_ca_pend_event(timeLeft, &sigint);
#endif
    /* oag_ca_pend_event returns at once after a SIGINT/SIGTERM, so stop here instead of looping without delay */
    if (sigint || caException)
      break;
  }
  if (caException) {
    fprintf(stderr, "Error: stopped because some offsets may not have been written\n");
    exit(1);
  }
#ifdef USE_RUNCONTROL
  /* exit runcontrol */
  if (rcParam.PV) {
    switch (runControlExit(rcParam.handle, &(rcParam.rcInfo))) {
    case RUNCONTROL_OK:
      break;
    case RUNCONTROL_ERROR:
      fprintf(stderr, "Error exiting run control.\n");
      break;
    default:
      fprintf(stderr, "Unrecognized error return code from runControlExit.\n");
      break;
    }
  }
#endif
  ca_task_exit();
  free_response_memory(&resp_matrix);
  free(IDsectorFile);
  if (rcParam.PV)
    free(rcParam.PV);
  if (rcParam.Desc)
    free(rcParam.Desc);
  free_scanargs(&scArg, argc);
  return 0;
}

void InitializeLoopParam(LOOP_PARAM *loopParam) {
  loopParam->step = 0;
  loopParam->steps = 1;
  loopParam->verbose = 0;
  loopParam->searchPath = NULL;
  loopParam->interval = 0.5;
  loopParam->dryRun = 0;
  loopParam->elapsedTime = NULL;
  loopParam->epochTime = NULL;
  loopParam->pendIOTime = 30;
  loopParam->inputfile = NULL;
}

void interrupt_handler(int sig) {
  exit(1);
}

void sigint_interrupt_handler(int sig) {
  signal(SIGINT, interrupt_handler);
  signal(SIGTERM, interrupt_handler);
#ifndef _WIN32
  signal(SIGQUIT, interrupt_handler);
#endif
  sigint = 1;
  return;
}

void rc_interrupt_handler() {
  int ca = 1;
#ifndef EPICS313
  if (ca_current_context() == NULL)
    ca = 0;
  if (ca)
    ca_attach_context(ca_current_context());
#endif
  if (ca) {
#ifdef USE_RUNCONTROL
    if (rcParam.PV) {
      switch (runControlExit(rcParam.handle, &(rcParam.rcInfo))) {
      case RUNCONTROL_OK:
        break;
      case RUNCONTROL_ERROR:
        fprintf(stderr, "Error exiting run control.\n");
        break;
      default:
        fprintf(stderr, "Unrecognized error return code from runControlExit.\n");
        break;
      }
    }
#endif
    ca_task_exit();
  }
}

#ifdef USE_RUNCONTROL
int runControlPingWhileSleep(double sleepTime, LOOP_PARAM *loopParam) {
  double timeLeft;

  timeLeft = sleepTime;
  do {
    rcParam.status = runControlPing(rcParam.handle, &(rcParam.rcInfo));
    switch (rcParam.status) {
    case RUNCONTROL_ABORT:
      if (loopParam->verbose)
        fprintf(stderr, "Run control %s aborted.\n", rcParam.PV);
      exit(1);
      break;
    case RUNCONTROL_TIMEOUT:
      if (loopParam->verbose)
        fprintf(stderr, "Run control %s timed out.\n", rcParam.PV);
      snprintf(rcParam.message, sizeof(rcParam.message), "%s timed out", rcParam.PV);
      runControlLogMessage(rcParam.handle, rcParam.message, MAJOR_ALARM, &(rcParam.rcInfo));
      exit(1);
      break;
    case RUNCONTROL_OK:
      break;
    case RUNCONTROL_ERROR:
      /* The ping returns at once, so without the record there would be no pause between steps,
         and nobody could stop the program through the record. */
      fprintf(stderr, "Error: communications error with run control record %s.\n", rcParam.PV);
      exit(1);
      break;
    default:
      if (loopParam->verbose)
        fprintf(stderr, "Unknown run control error code.\n");
      break;
    }
    oag_ca_pend_event(MIN(timeLeft, rcParam.pingInterval), &sigint);
    if (sigint)
      exit(1);
    timeLeft -= rcParam.pingInterval;
  } while (timeLeft > 0);
  return (RUNCONTROL_OK);
}
#endif

void readResponseDataAndIDsectorFile(char *respFile, char *IDsectorFile, RESPONSE_MATRIX *resp_matrix, double pendIOTime) {
  SDDS_DATASET SDDSin, SDDSresp;
  int32_t *us = NULL, *ds = NULL, *sector = NULL;
  int32_t IDrows, i, j, respRows, IDs = 0;
  char pvName[256], col_name[256];
  double **value = NULL;

  resp_matrix->IDs = resp_matrix->resp_rows = 0;
  resp_matrix->bpmName = NULL;
  resp_matrix->resp_data = NULL;
  resp_matrix->energyID = NULL;
  resp_matrix->offsetID = NULL;
  resp_matrix->energyLoss = NULL;
  resp_matrix->IDname = NULL;

  if (!SDDS_InitializeInput(&SDDSin, IDsectorFile))
    SDDS_PrintErrors(stderr, SDDS_VERBOSE_PrintErrors | SDDS_EXIT_PrintErrors);
  if (SDDS_ReadPage(&SDDSin) <= 0) {
    fprintf(stderr, "Error reading ID sector file %s\n", IDsectorFile);
    exit(1);
  }
  if (!SDDS_InitializeInput(&SDDSresp, respFile))
    SDDS_PrintErrors(stderr, SDDS_VERBOSE_PrintErrors | SDDS_EXIT_PrintErrors);
  if (SDDS_ReadPage(&SDDSresp) <= 0) {
    fprintf(stderr, "Error reading response file %s\n", respFile);
    exit(1);
  }

  IDs = 0;
  IDrows = SDDS_RowCount(&SDDSin);
  respRows = SDDS_RowCount(&SDDSresp);
  if (!(ds = SDDS_GetColumnInLong(&SDDSin, "Downstream")) ||
      !(us = SDDS_GetColumnInLong(&SDDSin, "Upstream")) ||
      !(sector = SDDS_GetColumnInLong(&SDDSin, "Sector")) ||
      !checkRemainingEnumPages(&SDDSin) || !SDDS_Terminate(&SDDSin))
    SDDS_PrintErrors(stderr, SDDS_VERBOSE_PrintErrors | SDDS_EXIT_PrintErrors);

  resp_matrix->resp_rows = respRows;
  resp_matrix->resp_data = malloc(sizeof(*resp_matrix->resp_data) * respRows);
  resp_matrix->delta_setpoint = tmalloc(sizeof(double) * respRows);
  resp_matrix->offsetReadback = tmalloc(sizeof(double) * respRows);
  if (SDDS_CheckColumn(&SDDSresp, "ElementName", NULL, SDDS_STRING, stderr) != SDDS_CHECK_OKAY ||
      !(resp_matrix->bpmName = (char **)SDDS_GetColumn(&SDDSresp, "ElementName"))) {
    SDDS_PrintErrors(stderr, SDDS_VERBOSE_PrintErrors | SDDS_EXIT_PrintErrors);
    exit(1);
  }

  resp_matrix->energyID = malloc(sizeof(chid) * IDrows * 2);
  resp_matrix->energyLoss = malloc(sizeof(double) * IDrows * 2);
  resp_matrix->IDname = malloc(sizeof(*resp_matrix->IDname) * IDrows * 2);
  value = malloc(sizeof(*value) * IDrows * 2);
  IDs = 0;
  for (i = 0; i < IDrows; i++) {
    if (us[i]) {
      sprintf(col_name, "S%02dID:USID", sector[i]);
      /* units of keV */
      sprintf(pvName, "S%02dID:USID:EnergyM", sector[i]);
      SDDS_CopyString(&resp_matrix->IDname[IDs], pvName);
      if (ca_search(pvName, &resp_matrix->energyID[IDs]) != ECA_NORMAL) {
        fprintf(stderr, "Error: problem doing search for %s\n", pvName);
        exit(1);
      }
      value[IDs] = NULL;
      if (!(value[IDs] = SDDS_GetColumnInDoubles(&SDDSresp, col_name)))
        SDDS_PrintErrors(stderr, SDDS_VERBOSE_PrintErrors | SDDS_EXIT_PrintErrors);
      IDs++;
    }
    if (ds[i]) {
      sprintf(col_name, "S%02dID:DSID", sector[i]);
      sprintf(pvName, "S%02dID:DSID:EnergyM", sector[i]);
      SDDS_CopyString(&resp_matrix->IDname[IDs], pvName);
      if (ca_search(pvName, &resp_matrix->energyID[IDs]) != ECA_NORMAL) {
        fprintf(stderr, "Error: problem doing search for %s\n", pvName);
        exit(1);
      }
      value[IDs] = NULL;
      if (!(value[IDs] = SDDS_GetColumnInDoubles(&SDDSresp, col_name)))
        SDDS_PrintErrors(stderr, SDDS_VERBOSE_PrintErrors | SDDS_EXIT_PrintErrors);
      IDs++;
    }
  }
  if (!checkRemainingEnumPages(&SDDSresp) || !SDDS_Terminate(&SDDSresp))
    SDDS_PrintErrors(stderr, SDDS_VERBOSE_PrintErrors | SDDS_EXIT_PrintErrors);
  resp_matrix->IDs = IDs;
  /*assign matrix to each bpm (transpose matrix) */
  for (i = 0; i < respRows; i++) {
    resp_matrix->resp_data[i] = malloc(sizeof(double) * resp_matrix->IDs);
    for (j = 0; j < IDs; j++)
      resp_matrix->resp_data[i][j] = value[j][i];
  }
  free(sector);
  free(ds);
  free(us);
  /*assign matrix to each bpm (transpose matrix) */
  for (i = 0; i < IDs; i++)
    if (value[i])
      free(value[i]);
  free(value);
  resp_matrix->offsetID = malloc(sizeof(chid) * respRows);
  for (i = 0; i < respRows; i++) {
    sprintf(pvName, "%s:x:Offset4C", resp_matrix->bpmName[i]);
    if (ca_search(pvName, &resp_matrix->offsetID[i]) != ECA_NORMAL) {
      fprintf(stderr, "Error: problem doing search for %s\n", pvName);
      exit(1);
    }
  }
  if (ca_pend_io(pendIOTime) != ECA_NORMAL) {
    fprintf(stderr, "error1: problem doing search for some channels\n");
    for (i = 0; i < IDs; i++) {
      if (ca_state(resp_matrix->energyID[i]) != cs_conn)
        fprintf(stderr, "%s not connected\n", resp_matrix->IDname[i]);
    }
    for (i = 0; i < respRows; i++) {
      if (ca_state(resp_matrix->offsetID[i]) != cs_conn)
        fprintf(stderr, "%s:x:Offset4C not connected\n", resp_matrix->bpmName[i]);
    }
    exit(1);
  }
}

/**
 * @brief Reports a Channel Access exception and tells the main loop to stop.
 *
 * This runs in a Channel Access thread, which must not exit the program because the
 * run control record has to be released first.
 */
void offsetExceptionHandler(struct exception_handler_args args) {
  fprintf(stderr, "Error: %s (%s)\n", ca_message(args.stat), args.chid ? ca_name(args.chid) : (args.ctx ? args.ctx : "no PV"));
  caException = 1;
}

/**
 * @brief Computes the offset of every BPM from the energy loss of the IDs.
 *
 * The relative energy loss of each ID is (EnergyM in keV / beam energy in GeV) / 1e6.
 * Multiplied by the response (m per relative energy) this gives the orbit in m, so
 * leaving out the 1e6 gives the orbit in microns, the units of Offset4C.
 *
 * @return 1 on success, 0 if an energy or offset is NaN or infinite.  Nothing may then be
 * written, not even for other BPMs, because each ID contributes to every offset.
 */
long computeOffsets(RESPONSE_MATRIX *resp_matrix, double beamEnergy) {
  long i, j, valid = 1;

  for (j = 0; j < resp_matrix->IDs; j++) {
    if (!isfinite(resp_matrix->energyLoss[j])) {
      fprintf(stderr, "Error: the value of %s is %g\n", resp_matrix->IDname[j], resp_matrix->energyLoss[j]);
      valid = 0;
    }
  }
  for (i = 0; i < resp_matrix->resp_rows && valid; i++) {
    resp_matrix->delta_setpoint[i] = 0;
    for (j = 0; j < resp_matrix->IDs; j++)
      resp_matrix->delta_setpoint[i] += resp_matrix->resp_data[i][j] * resp_matrix->energyLoss[j] / beamEnergy;
    if (!isfinite(resp_matrix->delta_setpoint[i])) {
      fprintf(stderr, "Error: the offset computed for %s is %g; check the response file\n",
              resp_matrix->bpmName[i], resp_matrix->delta_setpoint[i]);
      valid = 0;
    }
  }
  return valid;
}

/**
 * @brief Detect refused or clipped offsets before the next correction.
 */
long confirmWrites(RESPONSE_MATRIX *resp_matrix, double pendIOTime) {
  long i;
  for (i = 0; i < resp_matrix->resp_rows; i++) {
    resp_matrix->offsetReadback[i] = NAN;
    if (ca_get(DBR_DOUBLE, resp_matrix->offsetID[i], &resp_matrix->offsetReadback[i]) != ECA_NORMAL) {
      fprintf(stderr, "Error reading back %s\n", ca_name(resp_matrix->offsetID[i]));
      return 0;
    }
  }
  if (ca_pend_io(pendIOTime) != ECA_NORMAL || caException)
    return 0;
  for (i = 0; i < resp_matrix->resp_rows; i++) {
    double expected = resp_matrix->delta_setpoint[i];
    if (ca_field_type(resp_matrix->offsetID[i]) == DBF_FLOAT)
      expected = (float)expected;
    if (!isfinite(expected) || resp_matrix->offsetReadback[i] != expected) {
      fprintf(stderr, "Error: %s requested %.17g, read back %.17g\n", ca_name(resp_matrix->offsetID[i]),
              resp_matrix->delta_setpoint[i], resp_matrix->offsetReadback[i]);
      return 0;
    }
  }
  return 1;
}

void free_response_memory(RESPONSE_MATRIX *resp_matrix) {
  long i, j;
  for (i = 0; i < resp_matrix->resp_rows; i++) {
    free(resp_matrix->resp_data[i]);
    free(resp_matrix->bpmName[i]);
  }
  free(resp_matrix->resp_data);
  free(resp_matrix->bpmName);
  for (j = 0; j < resp_matrix->IDs; j++)
    free(resp_matrix->IDname[j]);
  free(resp_matrix->IDname);
  free(resp_matrix->delta_setpoint);
  free(resp_matrix->offsetReadback);
  free(resp_matrix->energyLoss);
  free(resp_matrix->energyID);
  free(resp_matrix->offsetID);
}
