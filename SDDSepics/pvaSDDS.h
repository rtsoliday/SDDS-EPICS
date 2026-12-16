/**
 * @file pvaSDDS.h
 * @brief Functions for managing and interacting with Process Variable Array (PVA) structures.
 *
 * @details
 * This file includes a set of functions to allocate, reallocate, free, connect, monitor, and 
 * extract values for Process Variable Arrays (PVA) using EPICS PVAccess and PVData libraries. 
 * It provides utilities for managing PVAs in scenarios where EPICS Channel Access (CA) and 
 * PVAccess (PVA) protocols are used to interact with control system process variables.
 * 
 * @copyright
 *   - (c) 2002 The University of Chicago, as Operator of Argonne National Laboratory.
 *   - (c) 2002 The Regents of the University of California, as Operator of Los Alamos National Laboratory.
 *
 * @license
 * This file is distributed under the terms of the Software License Agreement
 * found in the file LICENSE included with this distribution.
 *
 * @authors
 * R. Soliday,
 */

#ifndef SDDS_EPICS_PVASDDS_H
#define SDDS_EPICS_PVASDDS_H

#include <cstdint>
#include <cstdio>
#include <map>
#include <string>
#include <vector>

#include <epicsEvent.h>
#include <epicsGuard.h>
#include <epicsMutex.h>
#include <epicsTime.h>

#include "pv/pvaClient.h"
#include "pv/pvaClientMultiChannel.h"
#include "pv/pvEnumerated.h"
//#include "../modules/pvAccess/src/ca/caChannel.h"

/* Example Callback Requesters

   To use these you will need to add one or more of the following:

   pva->stateChangeReqPtr = exampleStateChangeRequester::create();
   pva->getReqPtr = exampleGetRequester::create();
   pva->monitorReqPtr = exampleMonitorRequester::create();
   pva->putReqPtr = examplePutRequester::create();

*/
class exampleStateChangeRequester;
typedef std::tr1::shared_ptr<exampleStateChangeRequester> exampleStateChangeRequesterPtr;
class exampleGetRequester;
typedef std::tr1::shared_ptr<exampleGetRequester> exampleGetRequesterPtr;
class exampleMonitorRequester;
typedef std::tr1::shared_ptr<exampleMonitorRequester> exampleMonitorRequesterPtr;
class examplePutRequester;
typedef std::tr1::shared_ptr<examplePutRequester> examplePutRequesterPtr;

class epicsShareClass exampleStateChangeRequester : public epics::pvaClient::PvaClientChannelStateChangeRequester,
                                                    public std::tr1::enable_shared_from_this<exampleStateChangeRequester> {
public:
  POINTER_DEFINITIONS(exampleStateChangeRequester);
  exampleStateChangeRequester() {
  }

  static exampleStateChangeRequesterPtr create() {
    exampleStateChangeRequesterPtr client(exampleStateChangeRequesterPtr(new exampleStateChangeRequester()));
    return client;
  }

  virtual void channelStateChange(epics::pvaClient::PvaClientChannelPtr const &channel, bool isConnected) {
    if (isConnected)
      fprintf(stdout, "StateChange: %s is connected\n", channel->getChannelName().c_str());
    else
      fprintf(stdout, "StateChange: %s is not connected\n", channel->getChannelName().c_str());
  }
};

class epicsShareClass exampleGetRequester : public epics::pvaClient::PvaClientGetRequester,
                                            public std::tr1::enable_shared_from_this<exampleGetRequester> {
public:
  POINTER_DEFINITIONS(exampleGetRequester);
  exampleGetRequester() {
  }

  static exampleGetRequesterPtr create() {
    exampleGetRequesterPtr client(exampleGetRequesterPtr(new exampleGetRequester()));
    return client;
  }

  virtual void channelGetConnect(const epics::pvData::Status &status,
                                 epics::pvaClient::PvaClientGetPtr const &clientGet) {
    fprintf(stdout, "ChannelGetConnected: status=%s %s\n",
            epics::pvData::Status::StatusTypeName[status.getType()],
            clientGet->getPvaClientChannel()->getChannelName().c_str());
  }
  virtual void getDone(const epics::pvData::Status &status,
                       epics::pvaClient::PvaClientGetPtr const &clientGet) {
    fprintf(stdout, "GetDone: status=%s %s\n",
            epics::pvData::Status::StatusTypeName[status.getType()],
            clientGet->getPvaClientChannel()->getChannelName().c_str());
  }
};

class epicsShareClass exampleMonitorRequester : public epics::pvaClient::PvaClientMonitorRequester,
                                                public std::tr1::enable_shared_from_this<exampleMonitorRequester> {
public:
  POINTER_DEFINITIONS(exampleMonitorRequester);
  exampleMonitorRequester() {
  }

  static exampleMonitorRequesterPtr create() {
    exampleMonitorRequesterPtr client(exampleMonitorRequesterPtr(new exampleMonitorRequester()));
    return client;
  }

  virtual void monitorConnect(const epics::pvData::Status &status,
                              epics::pvaClient::PvaClientMonitorPtr const &monitor,
                              epics::pvData::StructureConstPtr const &structure) {
    fprintf(stdout, "MonitorConnected: status=%s %s\n",
            epics::pvData::Status::StatusTypeName[status.getType()],
            monitor->getPvaClientChannel()->getChannelName().c_str());
  }
  virtual void event(epics::pvaClient::PvaClientMonitorPtr const &monitor) {
    fprintf(stdout, "Event: %s\n", monitor->getPvaClientChannel()->getChannelName().c_str());
  }
  virtual void unlisten() {
    fprintf(stdout, "Unlisten: \n");
  }
};

class epicsShareClass examplePutRequester : public epics::pvaClient::PvaClientPutRequester,
                                            public std::tr1::enable_shared_from_this<examplePutRequester> {
public:
  POINTER_DEFINITIONS(examplePutRequester);
  examplePutRequester() {
  }

  static examplePutRequesterPtr create() {
    examplePutRequesterPtr client(examplePutRequesterPtr(new examplePutRequester()));
    return client;
  }

  virtual void channelPutConnect(const epics::pvData::Status &status,
                                 epics::pvaClient::PvaClientPutPtr const &clientPut) {
    fprintf(stdout, "ChannelPutConnected: status=%s %s\n",
            epics::pvData::Status::StatusTypeName[status.getType()],
            clientPut->getPvaClientChannel()->getChannelName().c_str());
  }
  virtual void getDone(const epics::pvData::Status &status,
                       epics::pvaClient::PvaClientPutPtr const &clientPut) {
    fprintf(stdout, "GetDone: status=%s %s\n",
            epics::pvData::Status::StatusTypeName[status.getType()],
            clientPut->getPvaClientChannel()->getChannelName().c_str());
  }
  virtual void putDone(const epics::pvData::Status &status,
                       epics::pvaClient::PvaClientPutPtr const &clientPut) {
    fprintf(stdout, "PutDone: status=%s %s\n",
            epics::pvData::Status::StatusTypeName[status.getType()],
            clientPut->getPvaClientChannel()->getChannelName().c_str());
  }
};

/*
  Answers to the requests of one PVAccess get or put

  If a connection ends, pvAccess drops the requests that are under way, and it does not report
  that. The wait functions of pvaClient have no time limit, so they could wait forever.
  pvaClient passes each answer to this object too, and wait() also returns when no answer can
  come any more. The get or put must be replaced then, because it still waits for its answer.
  It must also be replaced if wasInterrupted() is true: pvAccess has connected it again, and
  pvaClient has replaced its data, so a put would no longer have its new value.

  The "ca" provider must not be used with this. Channel Access reports dropped requests by
  itself, and it still uses the object of a get that was given up.
*/
class PVAAnswers : public epics::pvaClient::PvaClientGetRequester,
                   public epics::pvaClient::PvaClientPutRequester {
public:
  explicit PVAAnswers(const epics::pvaClient::PvaClientChannelPtr &channel) : channel(channel), connecting(false), answered(false), interrupted(false) {
  }

  //The first request of a get or put connects it. pvAccess repeats this one after each interruption.
  template <class Request>
  void issueConnect(Request &request) {
    connecting = true;
    request.issueConnect();
  }
  //Does nothing after an interruption, and wait() returns false then
  template <class Request>
  void issue(Request &request, void (Request::*function)()) {
    {
      epicsGuard<epicsMutex> guard(mutex);
      connecting = false;
      answered = false;
      if (interrupted)
        return;
    }
    (request.*function)();
  }

  //Returns false if there is no answer, and none can come, or if limit seconds have passed since start. 0 is no limit.
  bool wait(epicsUInt64 start, double limit) {
    while (true) {
      bool possible = channel->getChannel()->isConnected() &&
                      (limit <= 0 || (epicsMonotonicGet() - start) * 1e-9 < limit);
      {
        epicsGuard<epicsMutex> guard(mutex);
        if (answered || interrupted || !possible)
          return answered;
      }
      event.wait(0.05);
    }
  }
  epics::pvData::Status getStatus() {
    epicsGuard<epicsMutex> guard(mutex);
    return status;
  }
  //The values of the last answer to a get
  epics::pvData::PVStructurePtr getStructure() {
    epicsGuard<epicsMutex> guard(mutex);
    return structure;
  }
  bool wasInterrupted() {
    epicsGuard<epicsMutex> guard(mutex);
    return interrupted;
  }

  virtual void channelGetConnect(const epics::pvData::Status &status, epics::pvaClient::PvaClientGetPtr const &clientGet) {
    connectDone(status);
  }
  virtual void channelPutConnect(const epics::pvData::Status &status, epics::pvaClient::PvaClientPutPtr const &clientPut) {
    connectDone(status);
  }
  virtual void getDone(const epics::pvData::Status &status, epics::pvaClient::PvaClientGetPtr const &clientGet) {
    epics::pvData::PVStructurePtr newStructure;
    if (status.isSuccess()) {
      //Later, the data could be gone: pvaClient replaces them after an interruption
      try {
        newStructure = clientGet->getData()->getPVStructure();
      } catch (std::exception &) {
      }
    }
    requestDone(status, newStructure);
  }
  virtual void getDone(const epics::pvData::Status &status, epics::pvaClient::PvaClientPutPtr const &clientPut) {
    requestDone(status, epics::pvData::PVStructurePtr());
  }
  virtual void putDone(const epics::pvData::Status &status, epics::pvaClient::PvaClientPutPtr const &clientPut) {
    requestDone(status, epics::pvData::PVStructurePtr());
  }

private:
  void connectDone(const epics::pvData::Status &newStatus) {
    {
      epicsGuard<epicsMutex> guard(mutex);
      if (connecting && !answered) {
        answered = true;
        status = newStatus;
      } else {
        interrupted = true;
      }
    }
    event.signal();
  }
  void requestDone(const epics::pvData::Status &newStatus, const epics::pvData::PVStructurePtr &newStructure) {
    {
      epicsGuard<epicsMutex> guard(mutex);
      if (connecting || interrupted)
        return;
      answered = true;
      status = newStatus;
      structure = newStructure;
    }
    event.signal();
  }

  epics::pvaClient::PvaClientChannelPtr channel;
  epicsMutex mutex;
  epicsEvent event;
  bool connecting, answered, interrupted;
  epics::pvData::Status status;
  epics::pvData::PVStructurePtr structure;
};
typedef std::tr1::shared_ptr<PVAAnswers> PVAAnswersPtr;

/*
  The time limit in seconds for PVs that are connected already. This is longer than a short limit of
  the user, which is mostly meant for PVs that can't be found, and only matters for slow servers.
*/
inline double GetAnswerTimeLimit(double pendIOTime) {
  return pendIOTime > 5 ? pendIOTime : 5;
}

typedef struct
{
  double *values;
  char **stringValues;
} PVA_DATA;

typedef struct
{
  long numGetElements;
  long numPutElements;
  long numMonitorElements;
  long numGetReadings;
  long numGetReadingsAllocated;
  long numMonitorReadings;
  uint64_t monitorGeneration;
  bool numeric;
  bool nonnumeric;
  bool pvEnumeratedStructure;
  epics::pvData::Type fieldType;
  epics::pvData::ScalarType scalarType;
  PVA_DATA *getData;
  PVA_DATA *putData;
  PVA_DATA *monitorData;
  double mean, median, sigma, min, max, spread, stDev, rms, MAD;
  bool haveGetPtr, havePutPtr, haveMonitorPtr;
  bool putPrepared;
  bool putFailed; //The PV refused the last value, or did not answer. After PutPossiblePVAValues, also if the value could not be sent.
  char *units;
  int alarmSeverity;
  int L1Ptr;
  int L2Ptr;
  bool skip;
} PVA_DATA_ALL_READINGS;

typedef struct
{
  epics::pvaClient::PvaClientPtr pvaClientPtr;
  std::vector<epics::pvaClient::PvaClientMultiChannelPtr> pvaClientMultiChannelPtr;
  epics::pvaClient::PvaClientChannelArray pvaClientChannelArray;
  std::map<std::string, epics::pvaClient::PvaClientChannelPtr> nelmChannels; //NELM fields of empty arrays, by name
  std::vector<long> pvaClientGetOwner;
  std::vector<std::string> pvaClientGetRequest;
  int numMultiChannels;
  std::vector<epics::pvaClient::PvaClientGetPtr> pvaClientGetPtr;
  std::vector<epics::pvaClient::PvaClientPutPtr> pvaClientPutPtr;
  std::vector<epics::pvaClient::PvaClientMonitorPtr> pvaClientMonitorPtr;
  std::vector<PVAAnswersPtr> pvaGetAnswers; //only for the "pva" provider
  std::vector<PVAAnswersPtr> pvaPutAnswers; //only for the "pva" provider
  std::vector<epics::pvData::PVStructurePtr> pvaReadStructure; //values of the last successful reading

  epics::pvData::shared_vector<const std::string> pvaChannelNames;
  epics::pvData::shared_vector<const std::string> pvaChannelNamesTop;
  epics::pvData::shared_vector<const std::string> pvaChannelNamesSub;
  epics::pvData::shared_vector<epics::pvData::boolean> isConnected;         //numInternalPVs
  epics::pvData::shared_vector<epics::pvData::boolean> isInternalConnected; //numInternalPVs
  epics::pvData::shared_vector<const std::string> pvaProvider;
  epics::pvaClient::PvaClientChannelStateChangeRequesterPtr stateChangeReqPtr;
  epics::pvaClient::PvaClientGetRequesterPtr getReqPtr;
  epics::pvaClient::PvaClientMonitorRequesterPtr monitorReqPtr;
  epics::pvaClient::PvaClientPutRequesterPtr putReqPtr;
  bool useStateChangeCallbacks;
  bool useGetCallbacks;
  bool useMonitorCallbacks;
  bool usePutCallbacks;
  bool includeAlarmSeverity;
  long numPVs, prevNumPVs, numInternalPVs, prevNumInternalPVs, numNotConnected;
  PVA_DATA_ALL_READINGS *pvaData;
  bool limitGetReadings;
  double pendIOTime; //Time limit in seconds for answers, set by ConnectPVA. Readings wait for 5 s at least.
} PVA_OVERALL;

void allocPVA(PVA_OVERALL *pva, long PVs);
void allocPVA(PVA_OVERALL *pva, long PVs, long repeats);
void reallocPVA(PVA_OVERALL *pva, long PVs);
void reallocPVA(PVA_OVERALL *pva, long PVs, long repeats);
void freePVA(PVA_OVERALL *pva);
void freePVAGetReadings(PVA_OVERALL *pva);
void freePVAMonitorReadings(PVA_OVERALL *pva);
void ConnectPVA(PVA_OVERALL *pva, double pendIOTime);
long GetPVAValues(PVA_OVERALL *pva);
long GetPVAValues(PVA_OVERALL **pva, long count);
long PrepPut(PVA_OVERALL *pva, long index, double value);
long PrepPut(PVA_OVERALL *pva, long index, int64_t value);
long PrepPut(PVA_OVERALL *pva, long index, char *value);
long PrepPut(PVA_OVERALL *pva, long index, double *value, long length);
long PrepPut(PVA_OVERALL *pva, long index, int64_t *value, long length);
long PrepPut(PVA_OVERALL *pva, long index, char **value, long length);
long PutPVAValues(PVA_OVERALL *pva);
long PutPossiblePVAValues(PVA_OVERALL *pva);
long MonitorPVAValues(PVA_OVERALL *pva);
long PollMonitoredPVA(PVA_OVERALL *pva);
long PollMonitoredPVA(PVA_OVERALL **pva, long count);
long WaitEventMonitoredPVA(PVA_OVERALL *pva, long index, double secondsToWait);
long count_chars(char *string, char c);
long ExtractPVAUnits(PVA_OVERALL *pva);
void PausePVAMonitoring(PVA_OVERALL **pva, long count);
void PausePVAMonitoring(PVA_OVERALL *pva);
void ResumePVAMonitoring(PVA_OVERALL **pva, long count);
void ResumePVAMonitoring(PVA_OVERALL *pva);

std::string GetProviderName(PVA_OVERALL *pva, long index);
std::string GetRemoteAddress(PVA_OVERALL *pva, long index);
bool HaveReadAccess(PVA_OVERALL *pva, long index);
bool HaveWriteAccess(PVA_OVERALL *pva, long index);
std::string GetAlarmSeverity(PVA_OVERALL *pva, long index);
std::string GetStructureID(PVA_OVERALL *pva, long index);
std::string GetFieldType(PVA_OVERALL *pva, long index);
bool IsEnumFieldType(PVA_OVERALL *pva, long index);
uint32_t GetElementCount(PVA_OVERALL *pva, long index);
uint32_t GetPresentElementCount(PVA_OVERALL *pva, long index);
bool GetSnapshotNumber(PVA_OVERALL *pva, long index, char *text, size_t size);
std::string GetNativeDataType(PVA_OVERALL *pva, long index);
std::string GetUnits(PVA_OVERALL *pva, long index);
uint32_t GetEnumChoices(PVA_OVERALL *pva, long index, char ***choices);

//Internal Functions
long ExtractPVAValues(PVA_OVERALL *pva);
long ExtractNTScalarValue(PVA_OVERALL *pva, long index, epics::pvData::PVStructurePtr pvStructurePtr, bool monitorMode);
long ExtractNTScalarArrayValue(PVA_OVERALL *pva, long index, epics::pvData::PVStructurePtr pvStructurePtr, bool monitorMode);
long ExtractNTEnumValue(PVA_OVERALL *pva, long index, epics::pvData::PVStructurePtr pvStructurePtr, bool monitorMode);
long ExtractScalarValue(PVA_OVERALL *pva, long index, epics::pvData::PVFieldPtr PVFieldPtr, bool monitorMode);
long ExtractScalarArrayValue(PVA_OVERALL *pva, long index, epics::pvData::PVFieldPtr PVFieldPtr, bool monitorMode);
long ExtractStructureValue(PVA_OVERALL *pva, long index, epics::pvData::PVFieldPtr PVFieldPtr, bool monitorMode);

long PutNTScalarValue(PVA_OVERALL *pva, long index);
long PutNTScalarArrayValue(PVA_OVERALL *pva, long index);
long PutNTEnumValue(PVA_OVERALL *pva, long index);
long PutScalarValue(PVA_OVERALL *pva, long index, epics::pvData::PVFieldPtr PVFieldPtr);
long PutScalarArrayValue(PVA_OVERALL *pva, long index, epics::pvData::PVFieldPtr PVFieldPtr);
long PutStructureValue(PVA_OVERALL *pva, long index, epics::pvData::PVFieldPtr PVFieldPtr);

#endif
