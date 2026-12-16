/*************************************************************************\
 * Copyright (c) 2026 The University of Chicago, as Operator of Argonne
 * National Laboratory.
 * This file is distributed subject to a Software License Agreement found
 * in the file LICENSE that is included with this distribution.
\*************************************************************************/

/**
 * @file sumSignalLifetime.c
 * @brief Computes the beam lifetime from BPM sum signals.
 *
 * The sum signals listed in an SDDS input file are sampled continuously using
 * Channel Access, with IOC timestamps.  An injection trigger-count PV is
 * monitored; each time it changes, a straight line is fitted to the samples
 * from each BPM taken since the previous injection (excluding a holdoff after
 * that injection and a guard interval before the new one).  The lifetime from
 * each BPM is -<S>/(dS/dt), and the reported lifetime is the median over BPMs.
 *
 * The sum signals of all BPMs can step together by a small fraction (seen at
 * the ~2e-4 level) at times unrelated to injection, with no corresponding
 * change in the DCCT current.  Such steps bias a straight-line fit.  To allow
 * for them, steps are found in the binned median of the normalized sum signals
 * and each BPM is fitted with a common slope and separate offsets between steps.
 *
 * A larger common fall of the sum signals is a loss of beam.  Data from before and
 * after it are never fitted together.  If nearly all of the signal is lost, there
 * are no updates until the next injection.
 *
 * The injection period request PV gives the minimum interval between
 * injections.  If no injection is seen within (1+lateFraction) periods of the
 * last update, an update is made anyway from the data accumulated since the
 * last injection, so that the lifetime is refreshed at roughly the injection
 * period even when injections are skipped. Each contributing BPM must have
 * a valid reading and a new sample in the fit since the last update check.
 *
 * Results are optionally written to an SDDS log file and/or to a PV.  The log
 * file also gives statistics of the sum signals over all BPMs (mean, standard
 * deviation, minimum, and maximum of the per-BPM mean sum in the fit window).
 * PVs in the input file whose names do not end in the sum-signal suffix
 * (-sumSuffix) are not used for the lifetime; instead, the mean, standard
 * deviation, minimum, and maximum of each over the fit window are logged.
 * Other PVs listed in an sddsmonitor-style file (-extraPVs) can be logged in the
 * same file.
 *
 * @author M. Borland
 * @copyright UChicago Argonne, LLC; distributed subject to the LICENSE file.
 */

#include "mdb.h"
#include "scan.h"
#include "match_string.h"
#include "SDDS.h"
#include "SDDSepics.h"
#ifdef USE_RUNCONTROL
#  include <libruncontrol.h>
#endif

#include <stdlib.h>
#include <string.h>
#include <math.h>
#include <float.h>
#include <signal.h>
#include <time.h>
#ifdef _WIN32
#  include <io.h>
#  include <process.h>
#else
#  include <unistd.h>
#endif
#include <cadef.h>
#include <epicsMutex.h>
#include <epicsTime.h>

#define CLO_TRIGGERPV 0
#define CLO_PERIODPV 1
#define CLO_LIFETIMEPV 2
#define CLO_SAMPLEINTERVAL 3
#define CLO_HOLDOFF 4
#define CLO_GUARD 5
#define CLO_MINIMUMSAMPLES 6
#define CLO_MINIMUMSUM 7
#define CLO_MAXIMUMFITINTERVAL 8
#define CLO_LATEFRACTION 9
#define CLO_UNITS 10
#define CLO_PENDIOTIME 11
#define CLO_VERBOSE 12
#define CLO_LOCALTIMESTAMPS 13
#define CLO_RUNCONTROLPV 14
#define CLO_RUNCONTROLDESC 15
#define CLO_MINIMUMBPMS 16
#define CLO_STEPTHRESHOLD 17
#define CLO_STEPBINWIDTH 18
#define CLO_EXTRAPVS 19
#define CLO_DIAGNOSTICFILE 20
#define CLO_SUMSUFFIX 21
#define CLO_ERASE 22
#define N_OPTIONS 23
char *option[N_OPTIONS] = {
  "triggerpv", "periodpv", "lifetimepv", "sampleinterval", "holdoff", "guard",
  "minimumsamples", "minimumsum", "maximumfitinterval", "latefraction", "units",
  "pendiotime", "verbose", "localtimestamps", "runcontrolpv", "runcontroldescription",
  "minimumbpms", "stepthreshold", "stepbinwidth", "extrapvs",
  "diagnosticfile", "sumsuffix", "erase",
};

#define UNITS_SECONDS 0
#define UNITS_MINUTES 1
#define UNITS_HOURS 2
#define N_UNITS_OPTIONS 3
char *unitsOption[N_UNITS_OPTIONS] = {"s", "min", "h"};
double unitsFactor[N_UNITS_OPTIONS] = {1.0, 60.0, 3600.0};

/* Suffixes of the statistics columns for the sum signals and for other input PVs */
#define N_STATS 4
static char *statName[N_STATS] = {"Mean", "StDev", "Min", "Max"};

static char *USAGE = "sumSignalLifetime <inputFile> [<outputFile>]\n\
  -triggerPV=<name> -periodPV=<name> [-lifetimePV=<name>]\n\
  [-sampleInterval=<seconds>] [-holdoff=<seconds>] [-guard=<seconds>]\n\
  [-minimumSamples=<number>] [-minimumBPMs=<number>] [-minimumSum=<value>]\n\
  [-maximumFitInterval=<seconds>] [-lateFraction=<value>] [-units={s|min|h}]\n\
  [-stepThreshold=<fraction>] [-stepBinWidth=<seconds>] [-extraPVs=<filename>]\n\
  [-sumSuffix=<string>] [-diagnosticFile=<filename>] [-localTimeStamps]\n\
  [-pendIOTime=<seconds>] [-erase] [-verbose]\n\
  [-runControlPV=string=<string>[,pingTimeout=<seconds>]] [-runControlDescription=string=<string>]\n\n\
Computes the beam lifetime from BPM sum signals by fitting a line to each sum\n\
signal between injections and taking the median of the per-BPM lifetimes.\n\n\
<inputFile>        SDDS file with ControlName (and optionally ReadbackName,\n\
                   ReadbackUnits, ScaleFactor) columns listing the sum-signal PVs,\n\
                   which are those whose ControlName ends in the -sumSuffix string.\n\
                   For each other PV, the mean, standard deviation, minimum, and\n\
                   maximum over the fit window are logged in columns named\n\
                   <ReadbackName>Mean, <ReadbackName>StDev, <ReadbackName>Min, and\n\
                   <ReadbackName>Max. Rows matching the trigger or period PV (by\n\
                   ControlName or ReadbackName) are ignored.\n\
<outputFile>       Optional SDDS log file. One row is written per update, including\n\
                   statistics over BPMs of the per-BPM mean sum signal in the fit\n\
                   window (SumSignalMean, SumSignalStDev, SumSignalMin, SumSignalMax).\n\
-triggerPV         Injection trigger-count PV (ControlName or ReadbackName from\n\
                   the input file, or a PV name). Each change of its value\n\
                   signals an injection and triggers a lifetime update.\n\
-periodPV          Injection period request PV (seconds). Gives the minimum\n\
                   interval between injections and the desired update interval.\n\
-lifetimePV        PV to which the median lifetime is written after each update.\n\
-sampleInterval    Interval between readings of the sum signals. Default: 0.1 s.\n\
-holdoff           Time after an injection during which data is ignored. Default: 1 s.\n\
-guard             Time before an injection during which data is ignored. Default: 0.1 s.\n\
-minimumSamples    Minimum number of samples needed to fit a BPM. Default: 10.\n\
-minimumBPMs       Minimum number of valid BPMs needed for an update. Default: 3.\n\
                   Each must contribute a new sample since the previous check.\n\
                   Otherwise no result is logged or posted to the lifetime PV.\n\
-minimumSum        BPMs whose mean sum signal is not above this value are ignored.\n\
                   Default: 0.\n\
-maximumFitInterval\n\
                   Maximum duration of data used in a fit. Default: 300 s.\n\
-lateFraction      If no injection occurs within (1+lateFraction) periods after the\n\
                   previous update, an update is made anyway. Default: 0.25.\n\
-units             Units for the lifetime. Default: h.\n\
-stepThreshold     Minimum size, as a fraction of the sum signal, of steps common\n\
                   to all BPMs that are allowed for in the fit. Such steps are found\n\
                   in the median of the normalized sum signals; each BPM is then fit\n\
                   with one slope and a separate offset between steps. Steps must also\n\
                   be 5-sigma significant. Give 0 to disable. Default: 7e-5.\n\
-stepBinWidth      Time bin width for finding steps. Samples within one bin width\n\
                   of a step are not used. Default: 0.5 s.\n\
-extraPVs          sddsmonitor-style file (ControlName, and optionally ReadbackName,\n\
                   ReadbackUnits, ScaleFactor) listing additional PVs to read at\n\
                   each update and log in the output file, one column per PV named\n\
                   by ReadbackName. Requires an output file.\n\
-sumSuffix         PVs in the input file whose ControlName ends in this string are\n\
                   the sum signals. Default: SumM.\n\
-erase             Overwrite the output and diagnostic files if they exist. Without\n\
                   this option, the program exits if either file exists.\n\
-diagnosticFile    SDDS file with one page per update giving the binned common-mode\n\
                   signal (median of normalized sum signals), its fit, and the\n\
                   residuals, with parameters describing the fit and the largest\n\
                   step candidate that was rejected.\n\
-localTimeStamps   Use the local clock instead of IOC timestamps for samples and\n\
                   injections.\n\
-pendIOTime        Channel access timeout. Default: 10 s.\n\
-verbose           Print the lifetime and fit details at each update.\n\
-runControlPV      Run control PV and optional ping timeout.\n\
-runControlDescription\n\
                   Run control description string.\n\n\
Program by Michael Borland.\n\
Link date: "__DATE__
                     " "__TIME__
                     ", SVN revision: " SVN_VERSION ", " EPICS_VERSION_STRING "\n";

#ifdef USE_RUNCONTROL
static char *runControlPVUsage = "-runControlPV=string=<string>[,pingTimeout=<seconds>]\n";
static char *runControlDescUsage = "-runControlDescription=string=<string>\n";
typedef struct
{
  char *PV, *Desc;
  double pingInterval;
  float pingTimeout;
  char message[39], handle[256];
  long alarmSeverity;
  int status;
  RUNCONTROL_INFO rcInfo;
} RUNCONTROL_PARAM;
RUNCONTROL_PARAM rcParam;
int runControlPing1(void);
#endif
void rc_interrupt_handler(void);
void pingRunControl(void);
int waitForReplies(double pendIOTime);
static int exitStatus = 0;

/* Count of termination requests (signals or run control abort); nonzero ends the main loop */
volatile sig_atomic_t sigint = 0;
void sigint_interrupt_handler(int sig);

/* Sample buffer for one BPM sum signal, or for one other PV from the input file.
   Times are relative to referenceTime (Unix seconds). */
typedef struct
{
  char *PV;
  chid channelID;
  double *t, *S;
  long nSamples, maxSamples;
  short readingValid; /* Last poll succeeded and was not in INVALID alarm. */
  short stampWarning; /* A warning was printed because the timestamps went back. */
  epicsTimeStamp lastStamp;
  struct dbr_time_double reading;
  /* Used only for sum signals, by findBeamLoss() */
  double newSum, newTime;          /* sum of the samples since the last check, and time of the last of them */
  long newSamples;                 /* number of samples since the last check */
  double level;                    /* mean of the samples before the last check */
  /* Used only for other (non-sum-signal) PVs */
  char *name, *units;              /* readback name (column-name stem) and units */
  double scale;                    /* scale factor applied to readings */
  double mean, stDev, min, max;    /* statistics over the fit window; NaN if no samples */
} BPM_DATA;

/* Injection trigger state, updated by CA callbacks. */
typedef struct
{
  char *PV;
  chid channelID;
  short initialized;       /* count is current; 0 while the PV is disconnected */
  short reconnected;       /* the PV has reconnected and the main loop has not yet seen it */
  double reconnectTime;    /* time (relative) at which it reconnected */
  long pending;            /* number of trigger events not yet processed */
  double firstTime;        /* time (relative) of earliest unprocessed trigger */
  double lastTime;         /* time (relative) of latest unprocessed trigger */
  double count;            /* latest trigger count */
} TRIGGER_DATA;

typedef struct
{
  char *PV;
  chid channelID;
  short valid;
  double value;
} PERIOD_DATA;

typedef struct
{
  long bpmsUsed, meanSamples, steps;
  double lifetime, lowerQuartile, upperQuartile, fitInterval;
  double fitStart, fitEnd;              /* relative times of first and last sample used */
  /* Statistics over BPMs of the per-BPM mean sum signal in the fit window */
  double sumMean, sumStDev, sumMin, sumMax;
  /* Common-mode diagnostics */
  double commonModeRms;                 /* rms residual of common-mode fit */
  double commonModeLifetime;            /* lifetime from slope of common-mode signal */
  short rejectedFound;                  /* nonzero if a step candidate was rejected */
  double rejectedStep;                  /* size of best rejected step candidate */
  double rejectedSignificance;          /* its significance, in sigma */
  double rejectedTime;                  /* its relative time */
  long nBins;                           /* number of common-mode bins used */
  double *binTime, *commonMode, *commonModeFit; /* bin data; buffers owned by computeLifetime() */
  int32_t *binSamples, *binSegment;
} LIFETIME_RESULT;

/* Search for a common fall of the sum signals that is too fast for a decay */
#define LOSS_CHECK_INTERVAL 0.5 /* seconds */
#define LOSS_HISTORY 15         /* number of earlier checks that give the usual rate of change */
#define LOSS_FRACTION 0.03      /* smallest fall between two checks */
#define LOST_FRACTION 0.1       /* with less than this part of the signal left, the beam is lost */
typedef struct
{
  double checked;              /* local time of the last check */
  double sampleTime;           /* time of the samples of the last check */
  double rate[LOSS_HISTORY];   /* relative changes per second in the last checks */
  long checks;                 /* number of changes found so far */
  double start, end;           /* times of samples just before and after the last loss; end is -DBL_MAX if none */
  double left;                 /* part of the signal that was left after it */
  short falling;               /* the last check found a loss, which may continue */
  short lost;                  /* no beam until the next injection */
} BEAM_LOSS;

static double referenceTime = 0;
static short useLocalTimeStamps = 0;
static double maximumTriggerDelay; /* An injection with an IOC timestamp that differs more than this gets the local time */
/* CA callbacks change trigger and period in another thread.  Lock dataMutex to use anything
   but their PV and channelID, which don't change after the setup. */
static epicsMutexId dataMutex = NULL;
static TRIGGER_DATA trigger;
static PERIOD_DATA period;

void lifetimeExceptionHandler(struct exception_handler_args args);
void triggerConnectionHandler(struct connection_handler_args args);
void triggerEventHandler(struct event_handler_args event);
void periodEventHandler(struct event_handler_args event);
void takeTriggerAndPeriod(TRIGGER_DATA *triggerNow, PERIOD_DATA *periodNow);
char *resolvePVName(char *name, char **controlName, char **readbackName, long n);
long isNamed(char *name, char *controlName, char *readbackName);
double stampToRelativeTime(epicsTimeStamp *stamp);
double relativeTimeNow(void);
void addSample(BPM_DATA *bpm, double t, double S);
long orderSamples(BPM_DATA *bpm, double t, double tLocal);
void discardSamplesBefore(BPM_DATA *bpm, long nBPMs, double tStart);
long readSignals(BPM_DATA *bpm, long nBPMs, double pendIOTime, long *caErrors, short everyReading);
long findBeamLoss(BEAM_LOSS *loss, BPM_DATA *bpm, long nBPMs, double tNow);
void computeChannelStatistics(BPM_DATA *pv, long nPVs, double tStart, double tEnd);
long endsWith(char *string, char *suffix);
long computeLifetime(LIFETIME_RESULT *result, BPM_DATA *bpm, long nBPMs, double tStart, double tEnd, double freshSince,
                     long minimumSamples, long minimumBPMs, double minimumSum, double unitsFactor,
                     double stepThreshold, double binWidth);
/* Additional PVs read at each update and logged in the output file */
typedef struct
{
  long n;
  char **PV, **name, **units;
  double *scale, *value;
  chid *channelID;
} EXTRA_PVS;

void setupOutputFile(SDDS_DATASET *SDDSout, char *outputFile, char *unitsName,
                     double *startTime, double *startHour, double *startDay, EXTRA_PVS *extra,
                     char *sumUnits, BPM_DATA *other, long nOther);
void setupDiagnosticFile(SDDS_DATASET *SDDSdiag, char *diagnosticFile, char *unitsName);
void writeDiagnosticPage(SDDS_DATASET *SDDSdiag, long update, double updateTime, LIFETIME_RESULT *result,
                         short injection, double injectionCount);
void writeOutputRow(SDDS_DATASET *SDDSout, long row, double updateTime, double startTime,
                    double startHour, double startDay, LIFETIME_RESULT *result, short injection,
                    double injectionCount, double injectionPeriod, long caErrors, EXTRA_PVS *extra,
                    BPM_DATA *other, long nOther);

int main(int argc, char **argv) {
  SCANNED_ARG *s_arg;
  long i_arg, i, j, nRows, nBPMs, caErrors = 0, step = 0;
  char *inputFile = NULL, *outputFile = NULL, *lifetimePV = NULL;
  char *triggerName = NULL, *periodName = NULL;
  char **controlName = NULL, **readbackName = NULL, **readbackUnits = NULL;
  char *sumSuffix = "SumM", *sumUnits = NULL;
  double *scaleFactor = NULL, tFitStart, tFitEnd;
  BPM_DATA *other = NULL;
  long nOther = 0;
  chid *dummyCHID = NULL, lifetimeCHID = NULL;
  double pendIOTime = 10.0, sampleInterval = 0.1, holdoff = 1.0, guard = 0.1;
  double minimumSum = 0, maximumFitInterval = 300, lateFraction = 0.25;
  long minimumSamples = 10, minimumBPMs = 3, unitsCode = UNITS_HOURS;
  double stepThreshold = 7e-5, stepBinWidth = 0.5;
  char *extraPVFile = NULL, *diagnosticFile = NULL;
  SDDS_DATASET SDDSdiag;
  long updates = 0;
  EXTRA_PVS extra;
  short verbose = 0, erase = 0;
  BPM_DATA *bpm = NULL;
  SDDS_DATASET SDDSout;
  double startTime = 0, startHour = 0, startDay = 0;
  double now, nextSampleTime, fitStartTime, lastUpdateTime, waitTime;
  double tInjFirst, tInjLast, injectionCount;
  short injection;
  TRIGGER_DATA triggerNow;
  PERIOD_DATA periodNow;
  LIFETIME_RESULT result;
  BEAM_LOSS loss;
#ifdef USE_RUNCONTROL
  unsigned long dummyFlags;

  rcParam.PV = NULL;
  cp_str(&rcParam.Desc, "sumSignalLifetime");
  rcParam.pingInterval = 2;
  rcParam.pingTimeout = 10;
  rcParam.alarmSeverity = NO_ALARM;
#endif

  SDDS_RegisterProgramName(argv[0]);
  argc = scanargs(&s_arg, argc, argv);
  if (argc < 2)
    bomb(NULL, USAGE);

  for (i_arg = 1; i_arg < argc; i_arg++) {
    if (s_arg[i_arg].arg_type == OPTION) {
      delete_chars(s_arg[i_arg].list[0], "_");
      switch (match_string(s_arg[i_arg].list[0], option, N_OPTIONS, 0)) {
      case CLO_TRIGGERPV:
        if (s_arg[i_arg].n_items != 2)
          SDDS_Bomb("invalid -triggerPV syntax");
        triggerName = s_arg[i_arg].list[1];
        break;
      case CLO_PERIODPV:
        if (s_arg[i_arg].n_items != 2)
          SDDS_Bomb("invalid -periodPV syntax");
        periodName = s_arg[i_arg].list[1];
        break;
      case CLO_LIFETIMEPV:
        if (s_arg[i_arg].n_items != 2)
          SDDS_Bomb("invalid -lifetimePV syntax");
        lifetimePV = s_arg[i_arg].list[1];
        break;
      case CLO_SAMPLEINTERVAL:
        if (s_arg[i_arg].n_items != 2 || sscanf(s_arg[i_arg].list[1], "%lf", &sampleInterval) != 1 ||
            sampleInterval <= 0)
          SDDS_Bomb("invalid -sampleInterval syntax");
        break;
      case CLO_HOLDOFF:
        if (s_arg[i_arg].n_items != 2 || sscanf(s_arg[i_arg].list[1], "%lf", &holdoff) != 1 || holdoff < 0)
          SDDS_Bomb("invalid -holdoff syntax");
        break;
      case CLO_GUARD:
        if (s_arg[i_arg].n_items != 2 || sscanf(s_arg[i_arg].list[1], "%lf", &guard) != 1 || guard < 0)
          SDDS_Bomb("invalid -guard syntax");
        break;
      case CLO_MINIMUMSAMPLES:
        if (s_arg[i_arg].n_items != 2 || sscanf(s_arg[i_arg].list[1], "%ld", &minimumSamples) != 1 ||
            minimumSamples < 3)
          SDDS_Bomb("invalid -minimumSamples syntax (must be at least 3)");
        break;
      case CLO_MINIMUMBPMS:
        if (s_arg[i_arg].n_items != 2 || sscanf(s_arg[i_arg].list[1], "%ld", &minimumBPMs) != 1 ||
            minimumBPMs < 1)
          SDDS_Bomb("invalid -minimumBPMs syntax");
        break;
      case CLO_DIAGNOSTICFILE:
        if (s_arg[i_arg].n_items != 2)
          SDDS_Bomb("invalid -diagnosticFile syntax");
        diagnosticFile = s_arg[i_arg].list[1];
        break;
      case CLO_EXTRAPVS:
        if (s_arg[i_arg].n_items != 2)
          SDDS_Bomb("invalid -extraPVs syntax");
        extraPVFile = s_arg[i_arg].list[1];
        break;
      case CLO_SUMSUFFIX:
        if (s_arg[i_arg].n_items != 2 || !strlen(s_arg[i_arg].list[1]))
          SDDS_Bomb("invalid -sumSuffix syntax");
        sumSuffix = s_arg[i_arg].list[1];
        break;
      case CLO_ERASE:
        erase = 1;
        break;
      case CLO_STEPTHRESHOLD:
        if (s_arg[i_arg].n_items != 2 || sscanf(s_arg[i_arg].list[1], "%lf", &stepThreshold) != 1 ||
            stepThreshold < 0)
          SDDS_Bomb("invalid -stepThreshold syntax");
        break;
      case CLO_STEPBINWIDTH:
        if (s_arg[i_arg].n_items != 2 || sscanf(s_arg[i_arg].list[1], "%lf", &stepBinWidth) != 1 ||
            stepBinWidth <= 0)
          SDDS_Bomb("invalid -stepBinWidth syntax");
        break;
      case CLO_MINIMUMSUM:
        if (s_arg[i_arg].n_items != 2 || sscanf(s_arg[i_arg].list[1], "%lf", &minimumSum) != 1)
          SDDS_Bomb("invalid -minimumSum syntax");
        break;
      case CLO_MAXIMUMFITINTERVAL:
        if (s_arg[i_arg].n_items != 2 || sscanf(s_arg[i_arg].list[1], "%lf", &maximumFitInterval) != 1 ||
            maximumFitInterval <= 0)
          SDDS_Bomb("invalid -maximumFitInterval syntax");
        break;
      case CLO_LATEFRACTION:
        if (s_arg[i_arg].n_items != 2 || sscanf(s_arg[i_arg].list[1], "%lf", &lateFraction) != 1 ||
            lateFraction < 0)
          SDDS_Bomb("invalid -lateFraction syntax");
        break;
      case CLO_UNITS:
        if (s_arg[i_arg].n_items != 2 ||
            (unitsCode = match_string(s_arg[i_arg].list[1], unitsOption, N_UNITS_OPTIONS, EXACT_MATCH)) < 0)
          SDDS_Bomb("invalid -units syntax: give s, min, or h");
        break;
      case CLO_PENDIOTIME:
        if (s_arg[i_arg].n_items != 2 || sscanf(s_arg[i_arg].list[1], "%lf", &pendIOTime) != 1 ||
            pendIOTime <= 0)
          SDDS_Bomb("invalid -pendIOTime syntax");
        break;
      case CLO_VERBOSE:
        verbose = 1;
        break;
      case CLO_LOCALTIMESTAMPS:
        useLocalTimeStamps = 1;
        break;
      case CLO_RUNCONTROLPV:
#ifdef USE_RUNCONTROL
        if ((s_arg[i_arg].n_items -= 1) < 0 ||
            !scanItemList(&dummyFlags, s_arg[i_arg].list + 1, &s_arg[i_arg].n_items, 0,
                          "string", SDDS_STRING, &rcParam.PV, 1, 0,
                          "pingTimeout", SDDS_FLOAT, &rcParam.pingTimeout, 1, 0,
                          NULL) ||
            (!rcParam.PV))
          bomb("bad -runControlPV syntax", runControlPVUsage);
        rcParam.pingTimeout *= 1000;
        if (rcParam.pingTimeout < 0)
          SDDS_Bomb("ping timeout for run control PV should be >= 0");
        s_arg[i_arg].n_items += 1;
#else
        fprintf(stderr, "runControl is not available. Option -runControlPV ignored.\n");
#endif
        break;
      case CLO_RUNCONTROLDESC:
#ifdef USE_RUNCONTROL
        if ((s_arg[i_arg].n_items -= 1) < 0 ||
            !scanItemList(&dummyFlags, s_arg[i_arg].list + 1, &s_arg[i_arg].n_items, 0,
                          "string", SDDS_STRING, &rcParam.Desc, 1, 0,
                          NULL) ||
            (!rcParam.Desc))
          bomb("bad -runControlDescription syntax", runControlDescUsage);
        s_arg[i_arg].n_items += 1;
#else
        fprintf(stderr, "runControl is not available. Option -runControlDescription ignored.\n");
#endif
        break;
      default:
        fprintf(stderr, "unrecognized option: %s\n", s_arg[i_arg].list[0]);
        exit(1);
        break;
      }
    } else {
      if (!inputFile)
        inputFile = s_arg[i_arg].list[0];
      else if (!outputFile)
        outputFile = s_arg[i_arg].list[0];
      else
        SDDS_Bomb("too many filenames given");
    }
  }

  if (!inputFile)
    SDDS_Bomb("no input file given");
  if (!triggerName)
    SDDS_Bomb("-triggerPV must be given");
  if (!periodName)
    SDDS_Bomb("-periodPV must be given");
  if (!outputFile && !lifetimePV && !verbose && !diagnosticFile)
    SDDS_Bomb("give an output file, -lifetimePV, or -verbose; otherwise the results go nowhere");
  if (extraPVFile && !outputFile)
    SDDS_Bomb("-extraPVs requires an output file");
  if (diagnosticFile && outputFile && strcmp(diagnosticFile, outputFile) == 0)
    SDDS_Bomb("diagnostic file and output file must be different");
  if (!erase) {
    if (outputFile && fexists(outputFile)) {
      fprintf(stderr, "Error: output file %s already exists (give -erase to overwrite it)\n", outputFile);
      return 1;
    }
    if (diagnosticFile && fexists(diagnosticFile)) {
      fprintf(stderr, "Error: diagnostic file %s already exists (give -erase to overwrite it)\n", diagnosticFile);
      return 1;
    }
  }

  signal(SIGINT, sigint_interrupt_handler);
  signal(SIGTERM, sigint_interrupt_handler);
#ifndef _WIN32
  signal(SIGQUIT, sigint_interrupt_handler);
#endif

  /* A trigger event can arrive late if the IOC or the network is slow. */
  maximumTriggerDelay = pendIOTime + 10;

  /* Run control needs preemptive callbacks: it uses a CA context of its own in this thread,
     and the CA library returns only contexts with preemptive callbacks to the thread. */
  if (!(dataMutex = epicsMutexCreate())) {
    fprintf(stderr, "Unable to create a mutex\n");
    return 1;
  }
  if (ca_context_create(ca_enable_preemptive_callback) != ECA_NORMAL) {
    fprintf(stderr, "Unable to initiate channel access context\n");
    return 1;
  }
  ca_add_exception_event(lifetimeExceptionHandler, NULL);

  /* Read the input file */
  if (!getScalarMonitorData(&controlName, NULL, &readbackName, &readbackUnits, &scaleFactor, NULL, &nRows,
                            inputFile, 0, &dummyCHID, pendIOTime)) {
    fprintf(stderr, "Error: problem reading input file %s\n", inputFile);
    SDDS_PrintErrors(stderr, SDDS_VERBOSE_PrintErrors);
    return 1;
  }
  trigger.PV = resolvePVName(triggerName, controlName, readbackName, nRows);
  period.PV = resolvePVName(periodName, controlName, readbackName, nRows);

  /* Sum signals are the PVs whose names end in the sum suffix; statistics are logged for the others */
  bpm = tmalloc(sizeof(*bpm) * nRows);
  other = tmalloc(sizeof(*other) * nRows);
  for (i = nBPMs = nOther = 0; i < nRows; i++) {
    if (isNamed(triggerName, controlName[i], readbackName[i]) ||
        isNamed(periodName, controlName[i], readbackName[i]))
      continue;
    if (endsWith(controlName[i], sumSuffix)) {
      memset(bpm + nBPMs, 0, sizeof(*bpm));
      bpm[nBPMs].PV = controlName[i];
      if (!sumUnits && readbackUnits && !SDDS_StringIsBlank(readbackUnits[i]))
        sumUnits = readbackUnits[i];
      nBPMs++;
    } else {
      memset(other + nOther, 0, sizeof(*other));
      other[nOther].PV = controlName[i];
      other[nOther].name = readbackName[i];
      other[nOther].units = readbackUnits ? readbackUnits[i] : NULL;
      other[nOther].scale = scaleFactor ? scaleFactor[i] : 1.0;
      nOther++;
    }
  }
  if (nBPMs < minimumBPMs) {
    fprintf(stderr, "Error: only %ld sum signals (PVs ending in \"%s\") in input file, but -minimumBPMs=%ld\n",
            nBPMs, sumSuffix, minimumBPMs);
    return 1;
  }
  if (nOther && !outputFile)
    fprintf(stderr, "Warning: %ld input PVs are not sum signals; their statistics are logged only in an output file\n",
            nOther);
  if (verbose)
    fprintf(stderr, "%ld sum signals, %ld other PVs, trigger PV %s, period PV %s\n", nBPMs, nOther,
            trigger.PV, period.PV);

#ifdef USE_RUNCONTROL
  if (rcParam.PV) {
    rcParam.handle[0] = (char)0;
    rcParam.Desc = (char *)realloc(rcParam.Desc, 41 * sizeof(char));
    rcParam.PV = (char *)realloc(rcParam.PV, 41 * sizeof(char));
    rcParam.status = runControlInit(rcParam.PV, rcParam.Desc, rcParam.pingTimeout, rcParam.handle,
                                    &(rcParam.rcInfo), 10.0);
    if (rcParam.status != RUNCONTROL_OK) {
      fprintf(stderr, "Error initializing run control.\n");
      if (rcParam.status == RUNCONTROL_DENIED)
        fprintf(stderr, "Another application instance is using the same runcontrol record,\n\tor has the same description string,\n\tor the runcontrol record has not been cleared from previous use.\n");
      return 1;
    }
  }
#endif
  atexit(rc_interrupt_handler);

  /* Connect to all channels */
  for (j = 0; j < nBPMs; j++) {
    if (ca_create_channel(bpm[j].PV, NULL, NULL, CA_PRIORITY_DEFAULT, &bpm[j].channelID) != ECA_NORMAL) {
      fprintf(stderr, "Error: problem doing search for %s\n", bpm[j].PV);
      return 1;
    }
  }
  for (j = 0; j < nOther; j++) {
    if (ca_create_channel(other[j].PV, NULL, NULL, CA_PRIORITY_DEFAULT, &other[j].channelID) != ECA_NORMAL) {
      fprintf(stderr, "Error: problem doing search for %s\n", other[j].PV);
      return 1;
    }
  }
  if (ca_create_channel(trigger.PV, NULL, NULL, CA_PRIORITY_DEFAULT, &trigger.channelID) != ECA_NORMAL ||
      ca_create_channel(period.PV, NULL, NULL, CA_PRIORITY_DEFAULT, &period.channelID) != ECA_NORMAL ||
      (lifetimePV &&
       ca_create_channel(lifetimePV, NULL, NULL, CA_PRIORITY_DEFAULT, &lifetimeCHID) != ECA_NORMAL)) {
    fprintf(stderr, "Error: problem doing search for trigger, period, or lifetime PV\n");
    return 1;
  }
  if (waitForReplies(pendIOTime) != ECA_NORMAL) {
    long unconnected = 0;
    for (j = 0; j < nBPMs; j++)
      if (ca_state(bpm[j].channelID) != cs_conn) {
        fprintf(stderr, "Warning: %s not connected\n", bpm[j].PV);
        unconnected++;
      }
    if (ca_state(trigger.channelID) != cs_conn || ca_state(period.channelID) != cs_conn ||
        (lifetimePV && ca_state(lifetimeCHID) != cs_conn)) {
      fprintf(stderr, "Error: trigger, period, or lifetime PV not connected\n");
      return 1;
    }
    if (unconnected)
      fprintf(stderr, "Warning: %ld of %ld sum signals not connected; continuing without them for now\n",
              unconnected, nBPMs);
    for (j = 0; j < nOther; j++)
      if (ca_state(other[j].channelID) != cs_conn)
        fprintf(stderr, "Warning: %s not connected; its statistics are logged as NaN until it connects\n",
                other[j].PV);
  }
  if (lifetimePV && !ca_write_access(lifetimeCHID)) {
    fprintf(stderr, "Error: no write access to %s\n", lifetimePV);
    return 1;
  }

  /* Read the extra-PV file and connect; units left blank in the file are obtained from EPICS */
  memset(&extra, 0, sizeof(extra));
  if (extraPVFile) {
    if (!getScalarMonitorData(&extra.PV, NULL, &extra.name, &extra.units, &extra.scale, NULL, &extra.n,
                              extraPVFile, GET_UNITS_IF_BLANK, &extra.channelID, pendIOTime)) {
      fprintf(stderr, "Error: problem reading extra-PV file %s\n", extraPVFile);
      SDDS_PrintErrors(stderr, SDDS_VERBOSE_PrintErrors);
      return 1;
    }
    extra.value = tmalloc(sizeof(*extra.value) * extra.n);
    for (j = 0; j < extra.n; j++)
      if (!extra.channelID[j] &&
          ca_create_channel(extra.PV[j], NULL, NULL, CA_PRIORITY_DEFAULT, &extra.channelID[j]) != ECA_NORMAL) {
        fprintf(stderr, "Error: problem doing search for %s\n", extra.PV[j]);
        return 1;
      }
    if (waitForReplies(pendIOTime) != ECA_NORMAL)
      for (j = 0; j < extra.n; j++)
        if (ca_state(extra.channelID[j]) != cs_conn)
          fprintf(stderr, "Warning: extra PV %s not connected; 0 will be logged until it connects\n", extra.PV[j]);
    if (verbose)
      fprintf(stderr, "%ld extra PVs to log\n", extra.n);
  }

  referenceTime = getTimeInSecs();

  /* Monitor the trigger and period PVs.  The trigger PV is connected by now, so this
     handler reports only later disconnects and reconnects. */
  if (ca_change_connection_event(trigger.channelID, triggerConnectionHandler) != ECA_NORMAL) {
    fprintf(stderr, "Error: unable to monitor the connection of %s\n", trigger.PV);
    return 1;
  }
  if (ca_create_subscription(DBR_TIME_DOUBLE, 1, trigger.channelID, DBE_VALUE,
                             triggerEventHandler, NULL, NULL) != ECA_NORMAL ||
      ca_create_subscription(DBR_DOUBLE, 1, period.channelID, DBE_VALUE,
                             periodEventHandler, NULL, NULL) != ECA_NORMAL) {
    fprintf(stderr, "Error: unable to set up monitors for trigger and period PVs\n");
    return 1;
  }
  ca_pend_event(0.5);
  epicsMutexLock(dataMutex);
  trigger.reconnected = 0; /* this was the initial connection */
  triggerNow = trigger;
  periodNow = period;
  epicsMutexUnlock(dataMutex);
  if (!periodNow.valid || !triggerNow.initialized) {
    fprintf(stderr, "Error: no initial values received for trigger or period PV\n");
    return 1;
  }
  if (verbose)
    fprintf(stderr, "Injection period: %g s, trigger count: %.0f\n", periodNow.value, triggerNow.count);

  if (outputFile)
    setupOutputFile(&SDDSout, outputFile, unitsOption[unitsCode], &startTime, &startHour, &startDay, &extra,
                    sumUnits, other, nOther);
  if (diagnosticFile)
    setupDiagnosticFile(&SDDSdiag, diagnosticFile, unitsOption[unitsCode]);

  fitStartTime = lastUpdateTime = nextSampleTime = relativeTimeNow();
  memset(&loss, 0, sizeof(loss));
  loss.start = loss.end = -DBL_MAX;

  while (!sigint) {
    now = relativeTimeNow();
    if (now >= nextSampleTime) {
      long errors = 0;
      readSignals(bpm, nBPMs, pendIOTime, &errors, 0);
      if (nOther)
        readSignals(other, nOther, pendIOTime, &errors, 1);
      caErrors += errors;
      if (sigint)
        break;
      tFitStart = loss.end;
      if (findBeamLoss(&loss, bpm, nBPMs, relativeTimeNow()) && tFitStart + stepBinWidth > fitStartTime)
        fitStartTime = tFitStart + stepBinWidth; /* only the last loss is kept in loss */
      discardSamplesBefore(bpm, nBPMs, now - maximumFitInterval);
      discardSamplesBefore(other, nOther, now - maximumFitInterval);
      nextSampleTime += sampleInterval;
      if (nextSampleTime < now)
        nextSampleTime = now + sampleInterval;
    }

    pingRunControl();
    if (sigint)
      break; /* abort or timeout: publish nothing more */

    takeTriggerAndPeriod(&triggerNow, &periodNow);
    if (triggerNow.reconnected) {
      /* Injections may have been missed while the trigger PV was disconnected, so a fit
         must not include data from before it reconnected. */
      fitStartTime = triggerNow.reconnectTime + holdoff;
      lastUpdateTime = triggerNow.reconnectTime;
      discardSamplesBefore(bpm, nBPMs, fitStartTime);
      discardSamplesBefore(other, nOther, fitStartTime);
    }

    injection = 0;
    if (triggerNow.pending) {
      /* Injection: fit data from the end of the last holdoff to just before this injection */
      injection = 1;
      tInjFirst = triggerNow.firstTime;
      tInjLast = triggerNow.lastTime;
      injectionCount = triggerNow.count;
      if (verbose && triggerNow.pending > 1)
        fprintf(stderr, "Warning: %ld injections seen since last update\n", triggerNow.pending);
      tFitStart = fitStartTime;
      tFitEnd = tInjFirst - guard;
      if (loss.end >= tFitEnd) {
        /* The last loss is at or after this injection, but may have begun before it. */
        if (loss.start < tFitEnd)
          tFitEnd = loss.start;
      } else if (loss.end + stepBinWidth > tFitStart)
        tFitStart = loss.end + stepBinWidth;
      computeChannelStatistics(other, nOther, tFitStart, tFitEnd);
      if (!(loss.lost && loss.end < tFitEnd) &&
          computeLifetime(&result, bpm, nBPMs, tFitStart, tFitEnd, lastUpdateTime,
                          minimumSamples, minimumBPMs, minimumSum, unitsFactor[unitsCode],
                          stepThreshold, stepBinWidth)) {
        step++;
      } else {
        injection = -1;
        if (verbose)
          fprintf(stderr, "Injection %.0f: insufficient fresh data for lifetime update\n", injectionCount);
      }
      if (loss.lost && loss.end <= tInjLast)
        loss.lost = loss.falling = 0;
      fitStartTime = tInjLast + holdoff;
      discardSamplesBefore(bpm, nBPMs, fitStartTime);
      discardSamplesBefore(other, nOther, fitStartTime);
      lastUpdateTime = relativeTimeNow();
    } else if (!triggerNow.initialized) {
      /* The trigger PV is disconnected, so data could span an injection: no update */
      injection = -2;
    } else if (!loss.lost && periodNow.valid && periodNow.value > 0 &&
               now - MAX(lastUpdateTime, loss.end) >= periodNow.value * (1 + lateFraction)) {
      /* No injection when expected: update from data accumulated since the last injection */
      injectionCount = triggerNow.count;
      if (fitStartTime < now - maximumFitInterval)
        fitStartTime = now - maximumFitInterval;
      if (fitStartTime < loss.end + stepBinWidth)
        fitStartTime = loss.end + stepBinWidth;
      tFitStart = fitStartTime;
      tFitEnd = now;
      computeChannelStatistics(other, nOther, tFitStart, tFitEnd);
      if (computeLifetime(&result, bpm, nBPMs, tFitStart, tFitEnd, lastUpdateTime,
                          minimumSamples, minimumBPMs, minimumSum, unitsFactor[unitsCode],
                          stepThreshold, stepBinWidth)) {
        step++;
      } else {
        injection = -1;
        if (verbose)
          fprintf(stderr, "Periodic update: insufficient fresh data for lifetime update\n");
      }
      lastUpdateTime = now;
    } else
      injection = -2; /* no update this pass */

    if (injection >= 0) {
      if (verbose)
        fprintf(stderr, "%s update: lifetime = %.4g %s (quartiles %.4g, %.4g), %ld BPMs, %.1f s fit, %ld samples/BPM, %ld steps\n",
                injection ? "Injection" : "Periodic", result.lifetime, unitsOption[unitsCode],
                result.lowerQuartile, result.upperQuartile, result.bpmsUsed, result.fitInterval,
                result.meanSamples, result.steps);
      if (lifetimePV) {
        if (ca_put(DBR_DOUBLE, lifetimeCHID, &result.lifetime) != ECA_NORMAL ||
            waitForReplies(pendIOTime) != ECA_NORMAL) {
          fprintf(stderr, "Warning: problem writing to %s\n", lifetimePV);
          caErrors++;
        }
      }
      if (extra.n) {
        long errors;
        pingRunControl(); /* ReadScalarValues() can wait for pendIOTime */
        errors = ReadScalarValues(extra.PV, NULL, extra.scale, extra.value, extra.n, extra.channelID, pendIOTime);
        caErrors += errors < 0 ? extra.n : errors;
      }
      {
        double updateTime = getTimeInSecs();
        if (outputFile)
          writeOutputRow(&SDDSout, step - 1, updateTime, startTime, startHour, startDay, &result,
                         injection, injectionCount, periodNow.value, caErrors, &extra, other, nOther);
        if (diagnosticFile)
          writeDiagnosticPage(&SDDSdiag, step - 1, updateTime, &result, injection, injectionCount);
        updates++;
      }
      caErrors = 0;
    }

    /* Wait for the next sample time */
    waitTime = nextSampleTime - relativeTimeNow();
    if (waitTime < 0.001)
      waitTime = 0.001;
    ca_pend_event(waitTime);
  }

  if (verbose)
    fprintf(stderr, "Exiting\n");
  if (outputFile && !SDDS_Terminate(&SDDSout))
    SDDS_PrintErrors(stderr, SDDS_VERBOSE_PrintErrors);
  if (diagnosticFile && !SDDS_Terminate(&SDDSdiag))
    SDDS_PrintErrors(stderr, SDDS_VERBOSE_PrintErrors);
  /* A late reply could still be written to the readings, so close the connections first. */
  rc_interrupt_handler();
  for (j = 0; j < nBPMs; j++) {
    free(bpm[j].t);
    free(bpm[j].S);
  }
  free(bpm);
  for (j = 0; j < nOther; j++) {
    free(other[j].t);
    free(other[j].S);
  }
  free(other);
  free_scanargs(&s_arg, argc);
  return exitStatus;
}

/**
 * @brief Returns nonzero if name matches the given control name or readback name.
 */
long isNamed(char *name, char *controlName, char *readbackName) {
  return (controlName && strcmp(name, controlName) == 0) || (readbackName && strcmp(name, readbackName) == 0);
}

/**
 * @brief Finds the PV name for a signal given by ControlName or ReadbackName.
 *
 * If the name matches a row of the input file, the ControlName of that row is
 * returned; otherwise the name itself is assumed to be a PV name.
 */
char *resolvePVName(char *name, char **controlName, char **readbackName, long n) {
  long i;
  for (i = 0; i < n; i++)
    if (isNamed(name, controlName[i], readbackName[i]))
      return controlName[i];
  return name;
}

/**
 * @brief Converts an EPICS timestamp to seconds relative to referenceTime.
 */
double stampToRelativeTime(epicsTimeStamp *stamp) {
  return ((double)stamp->secPastEpoch + POSIX_TIME_AT_EPICS_EPOCH - referenceTime) + stamp->nsec / 1e9;
}

/**
 * @brief Returns the local time in seconds relative to referenceTime.
 */
double relativeTimeNow(void) {
  return getTimeInSecs() - referenceTime;
}

/**
 * @brief Reports Channel Access exceptions without ending the program for a lost IOC.
 *
 * PVs that disconnect are skipped until they reconnect.  Only errors that are more
 * severe than a warning go to the shared handler, which exits.
 */
void lifetimeExceptionHandler(struct exception_handler_args args) {
  if (CA_EXTRACT_SEVERITY(args.stat) != CA_K_WARNING) {
    oag_ca_exception_handler(args);
    return;
  }
  fprintf(stderr, "Warning: %s", ca_message(args.stat));
  if (args.chid)
    fprintf(stderr, " (%s)", ca_name(args.chid));
  else if (args.ctx)
    fprintf(stderr, " (%s)", args.ctx);
  fprintf(stderr, "; continuing\n");
}

/**
 * @brief CA callback for a change in the connection of the injection trigger-count PV.
 *
 * Injections are not seen while the PV is disconnected.  The first value after it
 * reconnects is a new initial value, not an injection.
 */
void triggerConnectionHandler(struct connection_handler_args args) {
  if (args.op == CA_OP_CONN_DOWN) {
    epicsMutexLock(dataMutex);
    trigger.initialized = 0;
    epicsMutexUnlock(dataMutex);
    fprintf(stderr, "Warning: trigger PV %s disconnected; no lifetime updates until it reconnects\n", trigger.PV);
  } else
    fprintf(stderr, "Trigger PV %s reconnected\n", trigger.PV);
}

/**
 * @brief CA callback for the injection trigger-count PV.
 *
 * The first callback after connecting delivers the initial value and is not an
 * injection.  Subsequent callbacks record the time of the injection.  If the IOC
 * timestamp can't be right, the local time is used: otherwise the next fit could
 * start before the injection.
 */
void triggerEventHandler(struct event_handler_args event) {
  struct dbr_time_double *data;
  double t, tLocal;
  if (event.status != ECA_NORMAL || !event.dbr) {
    fprintf(stderr, "Warning: error in callback for %s\n", trigger.PV);
    return;
  }
  data = (struct dbr_time_double *)event.dbr;
  tLocal = relativeTimeNow();
  epicsMutexLock(dataMutex);
  trigger.count = data->value;
  if (!trigger.initialized) {
    trigger.initialized = 1;
    trigger.reconnected = 1;
    trigger.reconnectTime = tLocal;
    trigger.pending = 0;
    epicsMutexUnlock(dataMutex);
    return;
  }
  if (useLocalTimeStamps || data->stamp.secPastEpoch == 0)
    t = tLocal;
  else {
    t = stampToRelativeTime(&data->stamp);
    if (fabs(t - tLocal) > maximumTriggerDelay) {
      fprintf(stderr, "Warning: the timestamp of %s differs by %.1f s from the local clock; using the local time for this injection\n",
              trigger.PV, t - tLocal);
      t = tLocal;
    }
  }
  if (!trigger.pending)
    trigger.firstTime = t;
  trigger.lastTime = t;
  trigger.pending++;
  epicsMutexUnlock(dataMutex);
}

/**
 * @brief CA callback for the injection period request PV.
 */
void periodEventHandler(struct event_handler_args event) {
  if (event.status != ECA_NORMAL || !event.dbr) {
    fprintf(stderr, "Warning: error in callback for %s\n", period.PV);
    return;
  }
  epicsMutexLock(dataMutex);
  period.value = *((double *)event.dbr);
  period.valid = 1;
  epicsMutexUnlock(dataMutex);
}

/**
 * @brief Copies the trigger and period data, and marks the events of the trigger PV as processed.
 *
 * @param triggerNow Returns the trigger data with the events since the last call.
 * @param periodNow  Returns the injection period.
 */
void takeTriggerAndPeriod(TRIGGER_DATA *triggerNow, PERIOD_DATA *periodNow) {
  epicsMutexLock(dataMutex);
  *triggerNow = trigger;
  *periodNow = period;
  trigger.reconnected = 0;
  trigger.pending = 0;
  epicsMutexUnlock(dataMutex);
}

/**
 * @brief Appends a sample to a BPM's buffer, enlarging the buffer as needed.
 */
void addSample(BPM_DATA *bpm, double t, double S) {
  if (bpm->nSamples >= bpm->maxSamples) {
    bpm->maxSamples = bpm->maxSamples ? 2 * bpm->maxSamples : 1024;
    bpm->t = trealloc(bpm->t, sizeof(*bpm->t) * bpm->maxSamples);
    bpm->S = trealloc(bpm->S, sizeof(*bpm->S) * bpm->maxSamples);
  }
  bpm->t[bpm->nSamples] = t;
  bpm->S[bpm->nSamples] = S;
  bpm->nSamples++;
}

/**
 * @brief Keeps the samples of a BPM in order of time when its clock went back.
 *
 * The fits need samples that are sorted by time.  If the new sample is dated before
 * the last one, one of the two has a wrong timestamp.  The one that agrees better with
 * the local clock is kept: either the new sample is refused, or the samples that are
 * dated later are removed.
 *
 * @param bpm    Buffer of the BPM.
 * @param t      Time of the new sample.
 * @param tLocal Local time of the new sample.
 * @return 1 if the new sample can be added, 0 if it must be ignored.
 */
long orderSamples(BPM_DATA *bpm, double t, double tLocal) {
  double tLast;
  long accept = 1;
  if (bpm->nSamples == 0 || (tLast = bpm->t[bpm->nSamples - 1]) <= t) {
    bpm->stampWarning = 0;
    return 1;
  }
  if (tLast - t > 1 && !bpm->stampWarning) {
    bpm->stampWarning = 1;
    fprintf(stderr, "Warning: the timestamps of %s went back by %.1f s; samples that can't be dated are ignored\n",
            bpm->PV, tLast - t);
  }
  while (accept && bpm->nSamples > 0 && (tLast = bpm->t[bpm->nSamples - 1]) > t) {
    if (fabs(tLast - tLocal) <= fabs(t - tLocal))
      accept = 0;
    else
      bpm->nSamples--;
  }
  return accept;
}

/**
 * @brief Removes samples taken before tStart from all BPM buffers.
 */
void discardSamplesBefore(BPM_DATA *bpm, long nBPMs, double tStart) {
  long j, k;
  for (j = 0; j < nBPMs; j++) {
    for (k = 0; k < bpm[j].nSamples; k++)
      if (bpm[j].t[k] >= tStart)
        break;
    if (k == 0)
      continue;
    bpm[j].nSamples -= k;
    if (bpm[j].nSamples) {
      memmove(bpm[j].t, bpm[j].t + k, sizeof(*bpm[j].t) * bpm[j].nSamples);
      memmove(bpm[j].S, bpm[j].S + k, sizeof(*bpm[j].S) * bpm[j].nSamples);
    }
  }
}

/**
 * @brief Reads all connected channels in a list and stores the values.
 *
 * For sum signals (everyReading=0), readings whose timestamp is unchanged since
 * the last reading are not stored, so that each IOC update is used once.  For
 * other PVs (everyReading=1), every reading is stored with the local time and
 * multiplied by the channel's scale factor, so that statistics are weighted by
 * time even for PVs that update only on change.  Readings in INVALID alarm are
 * never stored, nor those that orderSamples() refuses because of their timestamps.
 *
 * @return Number of channels for which a new sample was stored.
 */
long readSignals(BPM_DATA *bpm, long nBPMs, double pendIOTime, long *caErrors, short everyReading) {
  long j, nNew = 0;
  double tLocal, t;
  short *requested;

  requested = tmalloc(sizeof(*requested) * nBPMs);
  for (j = 0; j < nBPMs; j++) {
    bpm[j].readingValid = 0;
    requested[j] = 0;
    if (ca_state(bpm[j].channelID) != cs_conn)
      continue;
    /* A reading that does not arrive stays invalid, instead of repeating the last one. */
    bpm[j].reading.severity = INVALID_ALARM;
    if (ca_array_get(DBR_TIME_DOUBLE, 1, bpm[j].channelID, &bpm[j].reading) != ECA_NORMAL) {
      (*caErrors)++;
      continue;
    }
    requested[j] = 1;
  }
  if (waitForReplies(pendIOTime) != ECA_NORMAL) {
    if (!sigint)
      fprintf(stderr, "Warning: problem reading %s\n", everyReading ? "other input PVs" : "sum signals");
    (*caErrors)++;
    free(requested);
    return 0;
  }
  tLocal = relativeTimeNow();
  for (j = 0; j < nBPMs; j++) {
    if (!requested[j] || bpm[j].reading.severity == INVALID_ALARM ||
        !isfinite(bpm[j].reading.value) || (everyReading && !isfinite(bpm[j].reading.value * bpm[j].scale)))
      continue;
    bpm[j].readingValid = 1;
    if (everyReading) {
      addSample(bpm + j, tLocal, bpm[j].reading.value * bpm[j].scale);
      nNew++;
      continue;
    }
    if (useLocalTimeStamps)
      t = tLocal;
    else {
      if (bpm[j].reading.stamp.secPastEpoch == 0 ||
          (bpm[j].reading.stamp.secPastEpoch == bpm[j].lastStamp.secPastEpoch &&
           bpm[j].reading.stamp.nsec == bpm[j].lastStamp.nsec))
        continue;
      bpm[j].lastStamp = bpm[j].reading.stamp;
      t = stampToRelativeTime(&bpm[j].reading.stamp);
    }
    if (!orderSamples(bpm + j, t, tLocal))
      continue;
    addSample(bpm + j, t, bpm[j].reading.value);
    bpm[j].newSum += bpm[j].reading.value;
    bpm[j].newTime = t;
    bpm[j].newSamples++;
    nNew++;
  }
  free(requested);
  return nNew;
}

/**
 * @brief Finds a fall of the sum signals that is common to the BPMs and too fast for a decay.
 *
 * The steps that computeLifetime() corrects are small: it fits the same slope before and
 * after a step, which is wrong if a part of the beam is lost.  This function compares the
 * mean of the new samples of each BPM with the mean at the last check.  The median of
 * these ratios over the BPMs must not fall by more than LOSS_FRACTION and more than ten
 * times as fast as usual.  With samples from less than half of the BPMs it waits, so a
 * single BPM has no effect, and slow BPMs are not missed.
 *
 * @param loss  State of the search.  It returns the times of the last loss.
 * @param tNow  Local time.
 * @return 1 if a new loss was found, 0 otherwise.  A loss that continues is the same loss.
 */
long findBeamLoss(BEAM_LOSS *loss, BPM_DATA *bpm, long nBPMs, double tNow) {
  static double *ratio = NULL, *sampleTime = NULL;
  static long maxBPMs = 0;
  long j, nValid = 0, nNew = 0, nRatios = 0;
  double interval = tNow - loss->checked, lastSampleTime = loss->sampleTime;
  double left, limit = 0.5, mean;

  if (interval < 0)
    loss->checked = tNow; /* the clock went back */
  for (j = 0; j < nBPMs; j++) {
    nValid += bpm[j].readingValid;
    nNew += bpm[j].newSamples > 0;
  }
  if (interval < LOSS_CHECK_INTERVAL || nNew == 0 || nNew < (nValid + 1) / 2)
    return 0;
  if (nBPMs > maxBPMs) {
    ratio = trealloc(ratio, sizeof(*ratio) * nBPMs);
    sampleTime = trealloc(sampleTime, sizeof(*sampleTime) * nBPMs);
    maxBPMs = nBPMs;
  }
  for (j = nNew = 0; j < nBPMs; j++) {
    if (!bpm[j].newSamples)
      continue;
    mean = bpm[j].newSum / bpm[j].newSamples;
    if (bpm[j].level > 0 && isfinite(mean / bpm[j].level))
      ratio[nRatios++] = mean / bpm[j].level;
    sampleTime[nNew++] = bpm[j].newTime;
    bpm[j].level = mean;
    bpm[j].newSum = bpm[j].newSamples = 0;
  }
  loss->checked = tNow;
  compute_median(&loss->sampleTime, sampleTime, nNew);
  if (nRatios < (nNew + 1) / 2)
    return 0;
  compute_median(&left, ratio, nRatios);

  if (loss->checks >= 3) {
    compute_median(&limit, loss->rate, MIN(loss->checks, LOSS_HISTORY));
    limit = MIN(0.5, MAX(LOSS_FRACTION, 10 * limit * interval));
  }
  loss->rate[loss->checks++ % LOSS_HISTORY] = fabs(1 - left) / interval;

  if (loss->lost)
    return 0;
  if (1 - left <= limit) {
    loss->falling = 0;
    return 0;
  }
  if (loss->falling) {
    loss->left *= left;
    loss->end = loss->sampleTime;
  } else {
    loss->left = left;
    loss->start = lastSampleTime;
    loss->end = loss->sampleTime;
  }
  if (loss->left < LOST_FRACTION) {
    loss->lost = 1;
    fprintf(stderr, "Warning: the beam was lost; no lifetime updates until the next injection\n");
  } else if (!loss->falling)
    fprintf(stderr, "Warning: the sum signals fell by %.0f%% in %.1f s; fits use only later data\n",
            100 * (1 - left), interval);
  if (loss->falling)
    return 0;
  loss->falling = 1;
  return 1;
}

/**
 * @brief Returns nonzero if string ends with suffix.
 */
long endsWith(char *string, char *suffix) {
  size_t ls, lx;
  if (!string || !suffix)
    return 0;
  ls = strlen(string);
  lx = strlen(suffix);
  return ls >= lx && strcmp(string + ls - lx, suffix) == 0;
}

/**
 * @brief Computes the mean, standard deviation, minimum, and maximum of each channel's samples in [tStart, tEnd).
 *
 * The standard deviation is the sample standard deviation (0 for a single sample).
 * Channels with no samples in the interval get NaN for all statistics.
 */
void computeChannelStatistics(BPM_DATA *pv, long nPVs, double tStart, double tEnd) {
  long j, k, n;
  double sum, sum2, v;
  for (j = 0; j < nPVs; j++) {
    pv[j].mean = pv[j].stDev = pv[j].min = pv[j].max = NAN;
    sum = sum2 = 0;
    for (k = n = 0; k < pv[j].nSamples; k++) {
      if (pv[j].t[k] < tStart || pv[j].t[k] >= tEnd)
        continue;
      v = pv[j].S[k];
      if (n == 0 || v < pv[j].min)
        pv[j].min = v;
      if (n == 0 || v > pv[j].max)
        pv[j].max = v;
      sum += v;
      n++;
    }
    if (n == 0)
      continue;
    pv[j].mean = sum / n;
    /* Second pass about the mean for accuracy */
    for (k = 0; k < pv[j].nSamples; k++)
      if (pv[j].t[k] >= tStart && pv[j].t[k] < tEnd)
        sum2 += sqr(pv[j].S[k] - pv[j].mean);
    pv[j].stDev = n > 1 ? sqrt(sum2 / (n - 1)) : 0;
  }
}

/**
 * @brief Accumulates sums for a least-squares fit with a common slope and per-segment offsets.
 */
typedef struct
{
  double n, sx, sy, sxx, sxy, syy;
} SEGMENT_SUMS;

/**
 * @brief Fits y = a_j + b*x, where segment j covers points boundary[j-1] <= i < boundary[j].
 *
 * The slope b is common to all segments; each segment has its own offset a_j.
 * With no boundaries this is an ordinary straight-line fit.
 *
 * @param x,y        Data, n points, sorted by x.
 * @param boundary   Sorted indices of the first point of each new segment.
 * @param nb         Number of boundaries.
 * @param slope      Returns the common slope.
 * @param rss        Returns the residual sum of squares.
 * @param offset     If not NULL, returns the nb+1 segment offsets, i.e., the fitted
 *                   value of each segment's line at x = x[0].
 * @return 1 on success, 0 if the slope is undetermined.
 */
long pooledSegmentFit(double *x, double *y, long n, long *boundary, long nb, double *slope, double *rss, double *offset) {
  long i, j, iStart, iEnd;
  double x0, sumSxy = 0, sumSxx = 0, sumSyy = 0, mx, my, Sxx, Sxy, Syy;
  static SEGMENT_SUMS *seg = NULL;
  static long maxSeg = 0;

  if (nb + 1 > maxSeg) {
    seg = trealloc(seg, sizeof(*seg) * (nb + 1));
    maxSeg = nb + 1;
  }
  x0 = n ? x[0] : 0;
  for (j = 0; j <= nb; j++) {
    iStart = j == 0 ? 0 : boundary[j - 1];
    iEnd = j == nb ? n : boundary[j];
    memset(seg + j, 0, sizeof(*seg));
    for (i = iStart; i < iEnd; i++) {
      double xi = x[i] - x0;
      seg[j].n += 1;
      seg[j].sx += xi;
      seg[j].sy += y[i];
      seg[j].sxx += xi * xi;
      seg[j].sxy += xi * y[i];
      seg[j].syy += y[i] * y[i];
    }
    if (seg[j].n < 1)
      continue;
    mx = seg[j].sx / seg[j].n;
    my = seg[j].sy / seg[j].n;
    Sxx = seg[j].sxx - seg[j].n * mx * mx;
    Sxy = seg[j].sxy - seg[j].n * mx * my;
    Syy = seg[j].syy - seg[j].n * my * my;
    sumSxx += Sxx;
    sumSxy += Sxy;
    sumSyy += Syy;
  }
  if (!isfinite(sumSxx) || sumSxx <= 0)
    return 0;
  *slope = sumSxy / sumSxx;
  *rss = sumSyy - *slope * sumSxy;
  if (!isfinite(*slope) || !isfinite(*rss))
    return 0;
  if (offset) {
    for (j = 0; j <= nb; j++)
      offset[j] = seg[j].n > 0 ? seg[j].sy / seg[j].n - *slope * (seg[j].sx / seg[j].n) : 0;
  }
  return 1;
}

/**
 * @brief Finds steps in a signal that otherwise varies linearly, by binary segmentation.
 *
 * Steps are added one at a time, each at the location that most reduces the
 * residual of a common-slope, per-segment-offset fit.  A step is accepted only
 * if its size is at least threshold and its residual reduction is at least
 * STEP_SIGNIFICANCE^2 times the noise variance.
 *
 * The noise is estimated from the median absolute deviation of the differences
 * between successive points, which is insensitive to the trend and to a few
 * steps.  (Estimating it from the fit residual instead fails when there are
 * several steps: the steps not yet found inflate the residual, so real steps
 * appear insignificant and the search stops early.)
 *
 * @param x,y        Data, n points, sorted by x.
 * @param threshold  Minimum step size, in the units of y.
 * @param minSegment Minimum number of points between boundaries and from the ends.
 * @param maxSteps   Maximum number of steps to find.
 * @param boundary   Returns sorted indices of the first point after each step.
 * @param rejectedIndex If not NULL, returns the boundary index of the best candidate step
 *                   that failed the acceptance criteria, or -1 if there was none.
 * @param rejectedSize If not NULL, returns the size of that candidate.
 * @param rejectedSignificance If not NULL, returns its significance in sigma.
 * @return Number of steps found.
 */
#define STEP_SIGNIFICANCE 5.0
long findSteps(double *x, double *y, long n, double threshold, long minSegment, long maxSteps, long *boundary,
               long *rejectedIndex, double *rejectedSize, double *rejectedSignificance) {
  long nb = 0, c, i, k, best, bestPos;
  double slope, rss, rssNow, bestRSS, sigma2, *offset, *diff, medianDiff;
  long *trial;

  if (rejectedIndex)
    *rejectedIndex = -1;
  if (n < 2 * minSegment + 2 || !pooledSegmentFit(x, y, n, boundary, 0, &slope, &rssNow, NULL))
    return 0;
  /* Robust noise estimate: sigma = 1.4826*MAD(diff)/sqrt(2) */
  diff = tmalloc(sizeof(*diff) * (n - 1));
  for (i = 0; i < n - 1; i++)
    diff[i] = y[i + 1] - y[i];
  compute_median(&medianDiff, diff, n - 1);
  for (i = 0; i < n - 1; i++)
    diff[i] = fabs(diff[i] - medianDiff);
  compute_median(&sigma2, diff, n - 1);
  free(diff);
  sigma2 = sqr(1.4826 * sigma2) / 2;
  if (sigma2 <= 0)
    sigma2 = rssNow / (n - 2);
  trial = tmalloc(sizeof(*trial) * (maxSteps + 1));
  offset = tmalloc(sizeof(*offset) * (maxSteps + 2));
  while (nb < maxSteps) {
    best = -1;
    bestPos = 0;
    bestRSS = rssNow;
    for (c = minSegment; c <= n - minSegment; c++) {
      /* Insert c into a copy of the sorted boundary list, enforcing minimum segment length */
      for (k = 0; k < nb && boundary[k] < c; k++)
        ;
      if ((k > 0 && c - boundary[k - 1] < minSegment) || (k < nb && boundary[k] - c < minSegment))
        continue;
      for (i = 0; i < k; i++)
        trial[i] = boundary[i];
      trial[k] = c;
      for (i = k; i < nb; i++)
        trial[i + 1] = boundary[i];
      if (pooledSegmentFit(x, y, n, trial, nb + 1, &slope, &rss, NULL) && rss < bestRSS) {
        bestRSS = rss;
        best = c;
        bestPos = k;
      }
    }
    if (best < 0)
      break;
    for (i = 0; i < bestPos; i++)
      trial[i] = boundary[i];
    trial[bestPos] = best;
    for (i = bestPos; i < nb; i++)
      trial[i + 1] = boundary[i];
    pooledSegmentFit(x, y, n, trial, nb + 1, &slope, &rss, offset);
    if (fabs(offset[bestPos + 1] - offset[bestPos]) < threshold ||
        rssNow - rss < STEP_SIGNIFICANCE * STEP_SIGNIFICANCE * sigma2) {
      if (rejectedIndex) {
        *rejectedIndex = best;
        if (rejectedSize)
          *rejectedSize = offset[bestPos + 1] - offset[bestPos];
        if (rejectedSignificance)
          *rejectedSignificance = sigma2 > 0 ? sqrt((rssNow - rss) / sigma2) : 0;
      }
      break;
    }
    memcpy(boundary, trial, sizeof(*boundary) * (nb + 1));
    nb++;
    rssNow = rss;
  }
  free(trial);
  free(offset);
  return nb;
}

/**
 * @brief Fits each BPM's sum signal vs time over [tStart, tEnd) and computes the median lifetime.
 *
 * Each BPM's samples are normalized to their mean.  The normalized samples of
 * all BPMs are binned in time (bins of binWidth) and the median of each bin
 * forms a common-mode signal.  If stepThreshold > 0, steps common to all BPMs
 * are found in it with findSteps().  The common-mode signal, its fit, and the
 * best rejected step candidate are returned in result for diagnostics.  Each BPM is then fitted with a common
 * slope and a separate offset on each side of every step, excluding samples
 * within binWidth of a step.  The lifetime from each BPM is -1/slope (slope of
 * the normalized signal), and the result is the median over BPMs.
 *
 * @return 1 if a lifetime was computed, 0 if too few BPMs had valid fits.
 */
#define MAX_STEPS 20
long computeLifetime(LIFETIME_RESULT *result, BPM_DATA *bpm, long nBPMs, double tStart, double tEnd, double freshSince,
                     long minimumSamples, long minimumBPMs, double minimumSum, double unitsFactor,
                     double stepThreshold, double binWidth) {
  static double *lifetime = NULL, *meanS = NULL, *x = NULL, *y = NULL;
  static long *k0 = NULL, *k1 = NULL, maxBPMs = 0, maxFitSamples = 0;
  long j, k, n, nUsed = 0, nValid = 0, totalSamples = 0, nSteps = 0, iStep;
  long boundary[MAX_STEPS], nb;
  double slope, rss, stepTime[MAX_STEPS], tMin = DBL_MAX, tMax = -DBL_MAX;

  if (nBPMs > maxBPMs) {
    lifetime = trealloc(lifetime, sizeof(*lifetime) * nBPMs);
    meanS = trealloc(meanS, sizeof(*meanS) * nBPMs);
    k0 = trealloc(k0, sizeof(*k0) * nBPMs);
    k1 = trealloc(k1, sizeof(*k1) * nBPMs);
    maxBPMs = nBPMs;
  }

  /* Find the samples in range and the mean sum for each BPM */
  for (j = 0; j < nBPMs; j++) {
    for (k0[j] = 0; k0[j] < bpm[j].nSamples && bpm[j].t[k0[j]] < tStart; k0[j]++)
      ;
    for (k1[j] = k0[j]; k1[j] < bpm[j].nSamples && bpm[j].t[k1[j]] < tEnd; k1[j]++)
      ;
    meanS[j] = 0;
    if ((n = k1[j] - k0[j]) < minimumSamples)
      continue;
    /* Keep the full fit window, but never republish an unchanged sample set.
       Check the last in-window timestamp, not a reading past the guard. */
    if (!bpm[j].readingValid || bpm[j].t[k1[j] - 1] < freshSince)
      continue;
    /* The mean of a long window can still be high when the signal is gone. */
    if (bpm[j].S[k1[j] - 1] <= minimumSum)
      continue;
    for (k = k0[j]; k < k1[j]; k++)
      meanS[j] += bpm[j].S[k];
    meanS[j] /= n;
    if (!isfinite(meanS[j]) || meanS[j] <= minimumSum) {
      meanS[j] = 0;
      continue;
    }
    nValid++;
    if (bpm[j].t[k0[j]] < tMin)
      tMin = bpm[j].t[k0[j]];
    if (bpm[j].t[k1[j] - 1] > tMax)
      tMax = bpm[j].t[k1[j] - 1];
  }
  if (nValid < minimumBPMs)
    return 0;

  /* Statistics over BPMs of the mean sum signal of each BPM in the fit window */
  {
    double sum = 0, sum2 = 0;
    result->sumMin = DBL_MAX;
    result->sumMax = -DBL_MAX;
    for (j = 0; j < nBPMs; j++) {
      if (meanS[j] <= 0)
        continue;
      sum += meanS[j];
      if (meanS[j] < result->sumMin)
        result->sumMin = meanS[j];
      if (meanS[j] > result->sumMax)
        result->sumMax = meanS[j];
    }
    result->sumMean = sum / nValid;
    for (j = 0; j < nBPMs; j++)
      if (meanS[j] > 0)
        sum2 += sqr(meanS[j] - result->sumMean);
    result->sumStDev = nValid > 1 ? sqrt(sum2 / (nValid - 1)) : 0;
  }

  /* Form the common-mode signal: binned median of the normalized signals of all BPMs */
  result->rejectedFound = 0;
  result->rejectedStep = result->rejectedSignificance = result->rejectedTime = 0;
  result->commonModeRms = result->commonModeLifetime = 0;
  result->nBins = 0;
  {
    static long *binCount = NULL, *binStart = NULL, *binFill = NULL, *binIndex = NULL, maxBins = 0, maxValues = 0;
    static double *binValue = NULL, *xBin = NULL, *yBin = NULL, *fitBin = NULL;
    static int32_t *countBin = NULL, *segmentBin = NULL;
    long nBins, b, nGood, rejected = -1, seg;
    double cmOffset[MAX_STEPS + 1], cmSlope, cmRSS;

    nBins = (long)((tMax - tMin) / binWidth) + 1;
    if (nBins > maxBins) {
      binCount = trealloc(binCount, sizeof(*binCount) * nBins);
      binStart = trealloc(binStart, sizeof(*binStart) * (nBins + 1));
      binFill = trealloc(binFill, sizeof(*binFill) * nBins);
      binIndex = trealloc(binIndex, sizeof(*binIndex) * nBins);
      xBin = trealloc(xBin, sizeof(*xBin) * nBins);
      yBin = trealloc(yBin, sizeof(*yBin) * nBins);
      fitBin = trealloc(fitBin, sizeof(*fitBin) * nBins);
      countBin = trealloc(countBin, sizeof(*countBin) * nBins);
      segmentBin = trealloc(segmentBin, sizeof(*segmentBin) * nBins);
      maxBins = nBins;
    }
    for (b = 0; b < nBins; b++)
      binCount[b] = binFill[b] = 0;
    for (j = 0; j < nBPMs; j++)
      if (meanS[j] > 0)
        for (k = k0[j]; k < k1[j]; k++)
          binCount[(long)((bpm[j].t[k] - tMin) / binWidth)]++;
    for (b = binStart[0] = 0; b < nBins; b++)
      binStart[b + 1] = binStart[b] + binCount[b];
    if (binStart[nBins] + 1 > maxValues) {
      binValue = trealloc(binValue, sizeof(*binValue) * (binStart[nBins] + 1));
      maxValues = binStart[nBins] + 1;
    }
    /* Each BPM contributes one mean per bin. Otherwise a faster BPM
       can supply the whole quorum and dominate the common-mode median. */
    for (j = 0; j < nBPMs; j++) {
      if (meanS[j] <= 0)
        continue;
      for (k = k0[j]; k < k1[j];) {
        long first = k;
        double sum = 0;
        b = (long)((bpm[j].t[k] - tMin) / binWidth);
        do {
          sum += bpm[j].S[k++] / meanS[j] - 1;
        } while (k < k1[j] && (long)((bpm[j].t[k] - tMin) / binWidth) == b);
        if (isfinite(sum))
          binValue[binStart[b] + binFill[b]++] = sum / (k - first);
      }
    }
    /* Require at least half the distinct valid BPMs, rounding up. */
    for (b = nGood = 0; b < nBins; b++) {
      if (binFill[b] < (nValid + 1) / 2)
        continue;
      compute_median(&yBin[nGood], binValue + binStart[b], binFill[b]);
      xBin[nGood] = tMin + (b + 0.5) * binWidth;
      countBin[nGood] = binCount[b];
      binIndex[nGood] = b;
      nGood++;
    }

    /* Find steps.  With step correction disabled, still find the best candidate for diagnostics. */
    nb = findSteps(xBin, yBin, nGood, stepThreshold > 0 ? stepThreshold : DBL_MAX, 2,
                   stepThreshold > 0 ? MAX_STEPS : 1, boundary, &rejected,
                   &result->rejectedStep, &result->rejectedSignificance);
    /* Step time is the edge between the last bin before and the first bin after the step */
    for (nSteps = 0; nSteps < nb; nSteps++)
      stepTime[nSteps] = tMin + binIndex[boundary[nSteps]] * binWidth;
    if (rejected >= 0) {
      result->rejectedFound = 1;
      result->rejectedTime = tMin + binIndex[rejected] * binWidth;
    }

    /* Fit the common-mode signal for diagnostics */
    if (nGood >= 2 && pooledSegmentFit(xBin, yBin, nGood, boundary, nb, &cmSlope, &cmRSS, cmOffset)) {
      for (b = seg = 0; b < nGood; b++) {
        while (seg < nb && b >= boundary[seg])
          seg++;
        fitBin[b] = cmOffset[seg] + cmSlope * (xBin[b] - xBin[0]);
        segmentBin[b] = seg;
      }
      result->commonModeRms = sqrt(cmRSS > 0 ? cmRSS / nGood : 0);
      result->commonModeLifetime = cmSlope != 0 ? -1 / cmSlope / unitsFactor : 0;
      result->nBins = nGood;
    }
    result->binTime = xBin;
    result->commonMode = yBin;
    result->commonModeFit = fitBin;
    result->binSamples = countBin;
    result->binSegment = segmentBin;
  }

  /* Fit each BPM with a common slope and separate offsets between steps */
  for (j = 0; j < nBPMs; j++) {
    if (meanS[j] <= 0)
      continue;
    n = k1[j] - k0[j];
    if (n > maxFitSamples) {
      x = trealloc(x, sizeof(*x) * n);
      y = trealloc(y, sizeof(*y) * n);
      maxFitSamples = n;
    }
    nb = 0;
    iStep = 0;
    for (k = k0[j], n = 0; k < k1[j]; k++) {
      double t = bpm[j].t[k];
      /* Skip samples within one bin of a step, since the step time is known only to within a bin */
      while (iStep < nSteps && t >= stepTime[iStep] + binWidth) {
        boundary[nb++] = n;
        iStep++;
      }
      if (iStep < nSteps && t >= stepTime[iStep] - binWidth)
        continue;
      x[n] = t;
      y[n] = bpm[j].S[k] / meanS[j];
      n++;
    }
    /* Drop boundaries that do not separate any samples */
    {
      long i, m = 0;
      for (i = 0; i < nb; i++)
        if (boundary[i] > 0 && boundary[i] < n && (m == 0 || boundary[i] > boundary[m - 1]))
          boundary[m++] = boundary[i];
      nb = m;
    }
    if (n < minimumSamples || x[n - 1] < freshSince ||
        !pooledSegmentFit(x, y, n, boundary, nb, &slope, &rss, NULL) || slope == 0)
      continue;
    lifetime[nUsed] = -1 / slope / unitsFactor;
    if (!isfinite(lifetime[nUsed]))
      continue;
    nUsed++;
    totalSamples += n;
  }
  if (nUsed < minimumBPMs)
    return 0;
  compute_median(&result->lifetime, lifetime, nUsed);
  compute_percentile(&result->lowerQuartile, lifetime, nUsed, 25.0);
  compute_percentile(&result->upperQuartile, lifetime, nUsed, 75.0);
  if (!isfinite(result->lifetime) || !isfinite(result->lowerQuartile) || !isfinite(result->upperQuartile))
    return 0;
  result->bpmsUsed = nUsed;
  result->meanSamples = totalSamples / nUsed;
  result->fitInterval = tMax - tMin;
  result->steps = nSteps;
  result->fitStart = tMin;
  result->fitEnd = tMax;
  return 1;
}

/**
 * @brief Creates the SDDS log file and writes its header.
 */
void setupOutputFile(SDDS_DATASET *SDDSout, char *outputFile, char *unitsName,
                     double *startTime, double *startHour, double *startDay, EXTRA_PVS *extra,
                     char *sumUnits, BPM_DATA *other, long nOther) {
  static char *statDescription[N_STATS] = {"Mean", "Standard deviation", "Minimum", "Maximum"};
  double startJulianDay, startMonth, startYear;
  char *timeStamp = NULL, name[1024], description[1024];
  long i, k;

  getTimeBreakdown(startTime, startDay, startHour, &startJulianDay, &startMonth, &startYear, &timeStamp);
  if (!SDDS_InitializeOutput(SDDSout, SDDS_BINARY, 1, NULL, "sumSignalLifetime output", outputFile) ||
      !DefineLoggingTimeParameters(SDDSout) ||
      !DefineLoggingTimeDetail(SDDSout, TIMEDETAIL_COLUMNS | TIMEDETAIL_EXTRAS) ||
      SDDS_DefineColumn(SDDSout, "Lifetime", NULL, unitsName, "Median of per-BPM lifetimes", NULL, SDDS_DOUBLE, 0) < 0 ||
      SDDS_DefineColumn(SDDSout, "LifetimeLowerQuartile", NULL, unitsName, "25th percentile of per-BPM lifetimes", NULL, SDDS_DOUBLE, 0) < 0 ||
      SDDS_DefineColumn(SDDSout, "LifetimeUpperQuartile", NULL, unitsName, "75th percentile of per-BPM lifetimes", NULL, SDDS_DOUBLE, 0) < 0 ||
      SDDS_DefineColumn(SDDSout, "BPMsUsed", NULL, NULL, "Number of BPMs with valid fits", NULL, SDDS_LONG, 0) < 0 ||
      SDDS_DefineColumn(SDDSout, "SamplesPerBPM", NULL, NULL, "Mean number of samples per BPM fit", NULL, SDDS_LONG, 0) < 0 ||
      SDDS_DefineColumn(SDDSout, "Steps", NULL, NULL, "Number of common-mode sum-signal steps allowed for in fit", NULL, SDDS_LONG, 0) < 0 ||
      SDDS_DefineColumn(SDDSout, "CommonModeRms", NULL, NULL, "Rms residual of fit to common-mode signal (fraction of sum)", NULL, SDDS_DOUBLE, 0) < 0 ||
      SDDS_DefineColumn(SDDSout, "RejectedStep", NULL, NULL, "Size of largest rejected common-mode step candidate (fraction of sum)", NULL, SDDS_DOUBLE, 0) < 0 ||
      SDDS_DefineColumn(SDDSout, "RejectedStepSignificance", NULL, NULL, "Significance of rejected step candidate (sigma)", NULL, SDDS_DOUBLE, 0) < 0 ||
      SDDS_DefineColumn(SDDSout, "RejectedStepTime", NULL, "s", "Time of rejected step candidate after start of fit data", NULL, SDDS_DOUBLE, 0) < 0 ||
      SDDS_DefineColumn(SDDSout, "FitInterval", NULL, "s", "Time span of fitted data", NULL, SDDS_DOUBLE, 0) < 0 ||
      SDDS_DefineColumn(SDDSout, "Injection", NULL, NULL, "1 if update triggered by injection, 0 if periodic", NULL, SDDS_SHORT, 0) < 0 ||
      SDDS_DefineColumn(SDDSout, "InjectionCount", NULL, NULL, "Value of trigger-count PV", NULL, SDDS_DOUBLE, 0) < 0 ||
      SDDS_DefineColumn(SDDSout, "InjectionPeriod", NULL, "s", "Injection period request", NULL, SDDS_DOUBLE, 0) < 0)
    SDDS_PrintErrors(stderr, SDDS_VERBOSE_PrintErrors | SDDS_EXIT_PrintErrors);
  /* Statistics over BPMs of the per-BPM mean sum signal */
  for (k = 0; k < N_STATS; k++) {
    snprintf(name, sizeof(name), "SumSignal%s", statName[k]);
    snprintf(description, sizeof(description), "%s over BPMs of per-BPM mean sum signal in fit window", statDescription[k]);
    if (SDDS_DefineColumn(SDDSout, name, NULL, sumUnits, description, NULL, SDDS_DOUBLE, 0) < 0)
      SDDS_PrintErrors(stderr, SDDS_VERBOSE_PrintErrors | SDDS_EXIT_PrintErrors);
  }
  /* Statistics over the fit window of each other PV in the input file */
  for (i = 0; i < nOther; i++)
    for (k = 0; k < N_STATS; k++) {
      snprintf(name, sizeof(name), "%s%s", other[i].name, statName[k]);
      if (SDDS_GetColumnIndex(SDDSout, name) >= 0) {
        fprintf(stderr, "Error: column %s for input PV %s duplicates another output column\n", name, other[i].PV);
        exit(1);
      }
      snprintf(description, sizeof(description), "%s of %s in fit window", statDescription[k], other[i].PV);
      if (SDDS_DefineColumn(SDDSout, name, NULL, other[i].units, description, NULL, SDDS_DOUBLE, 0) < 0)
        SDDS_PrintErrors(stderr, SDDS_VERBOSE_PrintErrors | SDDS_EXIT_PrintErrors);
    }
  for (i = 0; i < extra->n; i++) {
    if (SDDS_GetColumnIndex(SDDSout, extra->name[i]) >= 0) {
      fprintf(stderr, "Error: extra PV readback name %s duplicates another output column\n", extra->name[i]);
      exit(1);
    }
    if (SDDS_DefineColumn(SDDSout, extra->name[i], NULL, extra->units[i], extra->PV[i], NULL, SDDS_DOUBLE, 0) < 0)
      SDDS_PrintErrors(stderr, SDDS_VERBOSE_PrintErrors | SDDS_EXIT_PrintErrors);
  }
  if (!SDDS_WriteLayout(SDDSout) ||
      !SDDS_StartTable(SDDSout, 10) ||
      !SDDS_SetParameters(SDDSout, SDDS_SET_BY_NAME | SDDS_PASS_BY_VALUE,
                          "TimeStamp", timeStamp, "PageTimeStamp", timeStamp,
                          "StartTime", *startTime, "StartYear", (short)startYear,
                          "YearStartTime", computeYearStartTime(*startTime),
                          "StartJulianDay", (short)startJulianDay, "StartMonth", (short)startMonth,
                          "StartDayOfMonth", (short)*startDay, "StartHour", (float)*startHour,
                          NULL))
    SDDS_PrintErrors(stderr, SDDS_VERBOSE_PrintErrors | SDDS_EXIT_PrintErrors);
  SDDS_EnableFSync(SDDSout);
}

/**
 * @brief Writes one row of results to the log file and flushes it.
 */
void writeOutputRow(SDDS_DATASET *SDDSout, long row, double updateTime, double startTime,
                    double startHour, double startDay, LIFETIME_RESULT *result, short injection,
                    double injectionCount, double injectionPeriod, long caErrors, EXTRA_PVS *extra,
                    BPM_DATA *other, long nOther) {
  double elapsed = updateTime - startTime;
  char name[1024];
  long i;
  if (!SDDS_SetRowValues(SDDSout, SDDS_BY_NAME | SDDS_PASS_BY_VALUE, row,
                         "Step", (int32_t)row, "CAerrors", (int32_t)caErrors, "Time", updateTime,
                         "TimeOfDay", (float)(startHour + elapsed / 3600.0),
                         "DayOfMonth", (float)(startDay + elapsed / 86400.0),
                         "Lifetime", result->lifetime,
                         "LifetimeLowerQuartile", result->lowerQuartile,
                         "LifetimeUpperQuartile", result->upperQuartile,
                         "BPMsUsed", (int32_t)result->bpmsUsed, "SamplesPerBPM", (int32_t)result->meanSamples,
                         "Steps", (int32_t)result->steps,
                         "CommonModeRms", result->commonModeRms,
                         "RejectedStep", result->rejectedStep,
                         "RejectedStepSignificance", result->rejectedSignificance,
                         "RejectedStepTime", result->rejectedFound ? result->rejectedTime - result->fitStart : 0.0,
                         "FitInterval", result->fitInterval, "Injection", injection,
                         "InjectionCount", injectionCount, "InjectionPeriod", injectionPeriod,
                         "SumSignalMean", result->sumMean, "SumSignalStDev", result->sumStDev,
                         "SumSignalMin", result->sumMin, "SumSignalMax", result->sumMax,
                         NULL))
    SDDS_PrintErrors(stderr, SDDS_VERBOSE_PrintErrors | SDDS_EXIT_PrintErrors);
  for (i = 0; i < nOther; i++) {
    double value[N_STATS];
    long k;
    value[0] = other[i].mean;
    value[1] = other[i].stDev;
    value[2] = other[i].min;
    value[3] = other[i].max;
    for (k = 0; k < N_STATS; k++) {
      snprintf(name, sizeof(name), "%s%s", other[i].name, statName[k]);
      if (!SDDS_SetRowValues(SDDSout, SDDS_BY_NAME | SDDS_PASS_BY_VALUE, row, name, value[k], NULL))
        SDDS_PrintErrors(stderr, SDDS_VERBOSE_PrintErrors | SDDS_EXIT_PrintErrors);
    }
  }
  for (i = 0; i < extra->n; i++)
    if (!SDDS_SetRowValues(SDDSout, SDDS_BY_NAME | SDDS_PASS_BY_VALUE, row, extra->name[i], extra->value[i], NULL))
      SDDS_PrintErrors(stderr, SDDS_VERBOSE_PrintErrors | SDDS_EXIT_PrintErrors);
  if (!SDDS_UpdatePage(SDDSout, FLUSH_TABLE))
    SDDS_PrintErrors(stderr, SDDS_VERBOSE_PrintErrors | SDDS_EXIT_PrintErrors);
}

/**
 * @brief Creates the diagnostic file, which has one page per update.
 */
void setupDiagnosticFile(SDDS_DATASET *SDDSdiag, char *diagnosticFile, char *unitsName) {
  if (!SDDS_InitializeOutput(SDDSdiag, SDDS_BINARY, 1, NULL, "sumSignalLifetime diagnostics", diagnosticFile) ||
      SDDS_DefineParameter(SDDSdiag, "Step", NULL, NULL, "Update number (matches Step in output file)", NULL, SDDS_LONG, NULL) < 0 ||
      SDDS_DefineParameter(SDDSdiag, "Time", NULL, "s", "Time of update since start of epoch", NULL, SDDS_DOUBLE, NULL) < 0 ||
      SDDS_DefineParameter(SDDSdiag, "Injection", NULL, NULL, "1 if update triggered by injection, 0 if periodic", NULL, SDDS_SHORT, NULL) < 0 ||
      SDDS_DefineParameter(SDDSdiag, "InjectionCount", NULL, NULL, "Value of trigger-count PV", NULL, SDDS_DOUBLE, NULL) < 0 ||
      SDDS_DefineParameter(SDDSdiag, "Lifetime", NULL, unitsName, "Median of per-BPM lifetimes", NULL, SDDS_DOUBLE, NULL) < 0 ||
      SDDS_DefineParameter(SDDSdiag, "LifetimeLowerQuartile", NULL, unitsName, "25th percentile of per-BPM lifetimes", NULL, SDDS_DOUBLE, NULL) < 0 ||
      SDDS_DefineParameter(SDDSdiag, "LifetimeUpperQuartile", NULL, unitsName, "75th percentile of per-BPM lifetimes", NULL, SDDS_DOUBLE, NULL) < 0 ||
      SDDS_DefineParameter(SDDSdiag, "CommonModeLifetime", NULL, unitsName, "Lifetime from slope of common-mode signal", NULL, SDDS_DOUBLE, NULL) < 0 ||
      SDDS_DefineParameter(SDDSdiag, "CommonModeRms", NULL, NULL, "Rms residual of fit to common-mode signal", NULL, SDDS_DOUBLE, NULL) < 0 ||
      SDDS_DefineParameter(SDDSdiag, "Steps", NULL, NULL, "Number of common-mode steps allowed for in fit", NULL, SDDS_LONG, NULL) < 0 ||
      SDDS_DefineParameter(SDDSdiag, "RejectedStep", NULL, NULL, "Size of largest rejected step candidate", NULL, SDDS_DOUBLE, NULL) < 0 ||
      SDDS_DefineParameter(SDDSdiag, "RejectedStepSignificance", NULL, NULL, "Significance of rejected step candidate (sigma)", NULL, SDDS_DOUBLE, NULL) < 0 ||
      SDDS_DefineParameter(SDDSdiag, "RejectedStepTime", NULL, "s", "Time of rejected step candidate after FitStartTime", NULL, SDDS_DOUBLE, NULL) < 0 ||
      SDDS_DefineParameter(SDDSdiag, "FitStartTime", NULL, "s", "Time of first sample used, since start of epoch", NULL, SDDS_DOUBLE, NULL) < 0 ||
      SDDS_DefineParameter(SDDSdiag, "FitEndTime", NULL, "s", "Time of last sample used, since start of epoch", NULL, SDDS_DOUBLE, NULL) < 0 ||
      SDDS_DefineColumn(SDDSdiag, "Time", NULL, "s", "Bin center time since start of epoch", NULL, SDDS_DOUBLE, 0) < 0 ||
      SDDS_DefineColumn(SDDSdiag, "TimeOffset", NULL, "s", "Bin center time after FitStartTime", NULL, SDDS_DOUBLE, 0) < 0 ||
      SDDS_DefineColumn(SDDSdiag, "CommonMode", NULL, NULL, "Median of normalized sum signals minus 1", NULL, SDDS_DOUBLE, 0) < 0 ||
      SDDS_DefineColumn(SDDSdiag, "CommonModeFit", NULL, NULL, "Common-slope, per-segment-offset fit to CommonMode", NULL, SDDS_DOUBLE, 0) < 0 ||
      SDDS_DefineColumn(SDDSdiag, "Residual", NULL, NULL, "CommonMode minus CommonModeFit", NULL, SDDS_DOUBLE, 0) < 0 ||
      SDDS_DefineColumn(SDDSdiag, "Samples", NULL, NULL, "Number of samples in bin", NULL, SDDS_LONG, 0) < 0 ||
      SDDS_DefineColumn(SDDSdiag, "Segment", NULL, NULL, "Segment index (increments at each step)", NULL, SDDS_LONG, 0) < 0 ||
      !SDDS_WriteLayout(SDDSdiag))
    SDDS_PrintErrors(stderr, SDDS_VERBOSE_PrintErrors | SDDS_EXIT_PrintErrors);
  SDDS_EnableFSync(SDDSdiag);
}

/**
 * @brief Writes one page of common-mode diagnostics for an update.
 */
void writeDiagnosticPage(SDDS_DATASET *SDDSdiag, long update, double updateTime, LIFETIME_RESULT *result,
                         short injection, double injectionCount) {
  static double *buffer = NULL;
  static long maxBuffer = 0;
  long i, n = result->nBins;
  double fitStart = result->fitStart + referenceTime;

  if (n > maxBuffer) {
    buffer = trealloc(buffer, sizeof(*buffer) * n);
    maxBuffer = n;
  }
  if (!SDDS_StartPage(SDDSdiag, n > 0 ? n : 1) ||
      !SDDS_SetParameters(SDDSdiag, SDDS_SET_BY_NAME | SDDS_PASS_BY_VALUE,
                          "Step", (int32_t)update, "Time", updateTime, "Injection", injection,
                          "InjectionCount", injectionCount, "Lifetime", result->lifetime,
                          "LifetimeLowerQuartile", result->lowerQuartile,
                          "LifetimeUpperQuartile", result->upperQuartile,
                          "CommonModeLifetime", result->commonModeLifetime,
                          "CommonModeRms", result->commonModeRms, "Steps", (int32_t)result->steps,
                          "RejectedStep", result->rejectedStep,
                          "RejectedStepSignificance", result->rejectedSignificance,
                          "RejectedStepTime", result->rejectedFound ? result->rejectedTime - result->fitStart : 0.0,
                          "FitStartTime", fitStart, "FitEndTime", result->fitEnd + referenceTime,
                          NULL))
    SDDS_PrintErrors(stderr, SDDS_VERBOSE_PrintErrors | SDDS_EXIT_PrintErrors);
  if (n > 0) {
    for (i = 0; i < n; i++)
      buffer[i] = result->binTime[i] + referenceTime;
    if (!SDDS_SetColumnFromDoubles(SDDSdiag, SDDS_SET_BY_NAME, buffer, n, "Time"))
      SDDS_PrintErrors(stderr, SDDS_VERBOSE_PrintErrors | SDDS_EXIT_PrintErrors);
    for (i = 0; i < n; i++)
      buffer[i] = result->binTime[i] - result->fitStart;
    if (!SDDS_SetColumnFromDoubles(SDDSdiag, SDDS_SET_BY_NAME, buffer, n, "TimeOffset") ||
        !SDDS_SetColumnFromDoubles(SDDSdiag, SDDS_SET_BY_NAME, result->commonMode, n, "CommonMode") ||
        !SDDS_SetColumnFromDoubles(SDDSdiag, SDDS_SET_BY_NAME, result->commonModeFit, n, "CommonModeFit"))
      SDDS_PrintErrors(stderr, SDDS_VERBOSE_PrintErrors | SDDS_EXIT_PrintErrors);
    for (i = 0; i < n; i++)
      buffer[i] = result->commonMode[i] - result->commonModeFit[i];
    if (!SDDS_SetColumnFromDoubles(SDDSdiag, SDDS_SET_BY_NAME, buffer, n, "Residual") ||
        !SDDS_SetColumnFromLongs(SDDSdiag, SDDS_SET_BY_NAME, result->binSamples, n, "Samples") ||
        !SDDS_SetColumnFromLongs(SDDSdiag, SDDS_SET_BY_NAME, result->binSegment, n, "Segment"))
      SDDS_PrintErrors(stderr, SDDS_VERBOSE_PrintErrors | SDDS_EXIT_PrintErrors);
  }
  if (!SDDS_WritePage(SDDSdiag))
    SDDS_PrintErrors(stderr, SDDS_VERBOSE_PrintErrors | SDDS_EXIT_PrintErrors);
}

/**
 * @brief Handles SIGINT, SIGTERM, and SIGQUIT.
 *
 * The first two signals request a clean shutdown, which the main loop performs
 * within one sample interval (or one CA timeout).  Two are tolerated because
 * some tools (e.g., timeout(1)) deliver the signal to both the process and its
 * process group.  A third signal forces immediate termination with _exit(),
 * which is async-signal-safe.  exit() must not be called here: it would run
 * ca_context_destroy() via atexit() while the main thread may hold CA locks.
 */
void sigint_interrupt_handler(int sig) {
  sigint++;
  if (sigint >= 3) {
    static const char msg[] = "sumSignalLifetime: forced exit\n";
    if (write(2, msg, sizeof(msg) - 1) < 0) {
      /* nothing more can be done */
    }
    _exit(1);
  }
  signal(sig, sigint_interrupt_handler); /* re-arm on platforms that reset handlers */
}

void rc_interrupt_handler(void) {
  if (ca_current_context() == NULL)
    return;
  /* Closing the channel is not a lost connection, and the PV name may be freed by now. */
  if (trigger.channelID)
    ca_change_connection_event(trigger.channelID, NULL);
#ifdef USE_RUNCONTROL
  if (rcParam.PV) {
    rcParam.status = runControlExit(rcParam.handle, &(rcParam.rcInfo));
    if (rcParam.status != RUNCONTROL_OK)
      fprintf(stderr, "Error during exiting run control.\n");
    rcParam.PV = NULL;
  }
#endif
  ca_context_destroy();
}

/**
 * @brief Pings the run control record if it is time to do so.
 *
 * If the record requests an abort or has timed out, this ends the main loop.
 */
void pingRunControl(void) {
#ifdef USE_RUNCONTROL
  static double lastPingTime = -DBL_MAX;
  double now = relativeTimeNow();
  if (rcParam.PV && !sigint && (now - lastPingTime >= rcParam.pingInterval || now < lastPingTime)) {
    runControlPing1();
    lastPingTime = now;
  }
#endif
}

/**
 * @brief Does the same as ca_pend_io(), and pings the run control record during the wait.
 *
 * The run control record would otherwise time out when an IOC does not answer.
 * A signal or an abort request ends the wait.
 *
 * @return ECA_NORMAL, or ECA_TIMEOUT if there are requests without a reply.
 */
int waitForReplies(double pendIOTime) {
  double start = relativeTimeNow(), elapsed;
  ca_flush_io();
  while (ca_test_io() == ECA_IOINPROGRESS) {
    elapsed = relativeTimeNow() - start;
    if (sigint || elapsed >= pendIOTime || elapsed < 0) {
      ca_pend_io(0.001); /* forget the requests that are outstanding */
      return ECA_TIMEOUT;
    }
    ca_pend_event(0.002);
    pingRunControl();
  }
  return ECA_NORMAL;
}

#ifdef USE_RUNCONTROL
/* returns value from same list of statuses as other runcontrol calls */
int runControlPing1(void) {
  rcParam.status = runControlPing(rcParam.handle, &(rcParam.rcInfo));
  switch (rcParam.status) {
  case RUNCONTROL_ABORT:
    fprintf(stderr, "Run control application aborted.\n");
    sigint = 1;
    break;
  case RUNCONTROL_TIMEOUT:
    fprintf(stderr, "Run control application timed out.\n");
    strcpy(rcParam.message, "Application timed-out");
    runControlLogMessage(rcParam.handle, rcParam.message, MAJOR_ALARM, &(rcParam.rcInfo));
    exitStatus = 1;
    sigint = 1;
    break;
  case RUNCONTROL_OK:
    break;
  case RUNCONTROL_ERROR:
    fprintf(stderr, "Communications error with runcontrol record.\n");
    return RUNCONTROL_ERROR;
  default:
    fprintf(stderr, "Unknown run control error code.\n");
    break;
  }
  return RUNCONTROL_OK;
}
#endif
