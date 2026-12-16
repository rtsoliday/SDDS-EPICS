/**
 * @file caReadBatch.h
 * @brief Bounded scalar readbacks for SDDS-EPICS clients.
 * @author SDDS-EPICS contributors
 * @license See the repository LICENSE for distribution terms.
 */
#ifndef SDDS_CA_READ_BATCH_H
#define SDDS_CA_READ_BATCH_H

#include <string.h>
#include <cadef.h>
#ifndef EPICS313
#  include <epicsEvent.h>
#  include <epicsMutex.h>
#endif

typedef struct {
  size_t remaining;
  int expired;
#ifndef EPICS313
  epicsMutexId mutex;
  epicsEventId done;
#endif
} CA_READ_BATCH;

typedef struct {
  chid *channel;  /* dedicated channel slot, cleared on timeout */
  chtype type;
  void *value;    /* NULL when only the reply matters */
  int status;
  int answered;
  CA_READ_BATCH *pending;
} CA_SCALAR_READ;

/** @brief Finish a single request or record a synchronous submission error. */
static inline void finishScalarRead(CA_SCALAR_READ *read, int status, const void *data, int answered) {
  CA_READ_BATCH *batch = read->pending;
#ifndef EPICS313
  epicsMutexMustLock(batch->mutex);
#endif
  if (!batch->expired) {
    read->status = status;
    read->answered = answered;
    if (status == ECA_NORMAL && read->value && data)
      memcpy(read->value, data, dbr_size_n(read->type, 1));
    read->pending = NULL;
    batch->remaining--;
  }
#ifndef EPICS313
  if (!batch->remaining)
    epicsEventSignal(batch->done);
  epicsMutexUnlock(batch->mutex);
#endif
}

/** @brief Copy a scalar before CA releases its callback buffer. */
static void scalarReadCallback(struct event_handler_args args) {
  CA_SCALAR_READ *read = (CA_SCALAR_READ *)args.usr;
  int status = args.status;
  if (status == ECA_NORMAL && (args.type != read->type || args.count != 1 || !args.dbr))
    status = ECA_GETFAIL;
  finishScalarRead(read, status, args.dbr, status != ECA_DISCONN && status != ECA_TIMEOUT);
}

/**
 * @brief Read scalars in parallel under one deadline. Empty slots are skipped.
 *
 * Use private channels only. Clearing an unanswered channel cancels its get
 * and waits for any running callback. The caller reconnects that slot on the
 * next cycle. Never hold the callback mutex while clearing a channel.
 */
static inline void readScalarBatch(CA_SCALAR_READ *reads, size_t count, double timeout) {
  CA_READ_BATCH batch;
  size_t i;
  batch.remaining = 0;
  batch.expired = 0;
  for (i = 0; i < count; i++) {
    reads[i].status = ECA_DISCONN;
    reads[i].answered = 0;
    reads[i].pending = NULL;
    if (reads[i].channel && *reads[i].channel)
      batch.remaining++;
  }
  if (!batch.remaining)
    return;
#ifndef EPICS313
  batch.mutex = epicsMutexMustCreate();
  batch.done = epicsEventMustCreate(epicsEventEmpty);
#endif
  for (i = 0; i < count; i++) {
    CA_SCALAR_READ *read = &reads[i];
    int status;
    if (!read->channel || !*read->channel)
      continue;
    read->pending = &batch;
    status = ca_get_callback(read->type, *read->channel, scalarReadCallback, read);
    if (status != ECA_NORMAL)
      finishScalarRead(read, status, NULL, 0);
  }
  ca_flush_io();
#ifdef EPICS313
  {
    double deadline = getTimeInSecs() + timeout;
    while (batch.remaining && (timeout == 0 || getTimeInSecs() < deadline))
      ca_pend_event(0.001);
  }
#else
  if (timeout == 0)
    epicsEventWait(batch.done);
  else
    epicsEventWaitWithTimeout(batch.done, timeout);
  epicsMutexMustLock(batch.mutex);
#endif
  /* Freeze all results before cancelling the first unanswered request. */
  batch.expired = 1;
#ifndef EPICS313
  epicsMutexUnlock(batch.mutex);
#endif
  if (batch.remaining) {
    for (i = 0; i < count; i++) {
      CA_SCALAR_READ *read = &reads[i];
      if (!read->pending)
        continue;
      if (*read->channel) {
        ca_clear_channel(*read->channel);
        *read->channel = NULL;
      }
      read->pending = NULL;
      read->status = ECA_TIMEOUT;
      read->answered = 0;
    }
  }
#ifndef EPICS313
  epicsEventDestroy(batch.done);
  epicsMutexDestroy(batch.mutex);
#endif
}
#endif
