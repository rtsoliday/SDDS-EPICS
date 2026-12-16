/**
 * @file pvaThreadSleep.h
 * @brief nanosleep() for Windows, for the programs that wait with pvaThreadSleep().
 */

#ifndef PVA_THREAD_SLEEP_H
#define PVA_THREAD_SLEEP_H

#include <time.h>

#if defined(_WIN32)
#  include <chrono>
#  include <thread>

/**
 * @brief Waits for a time given as in POSIX: whole seconds in tv_sec, the rest in nanoseconds in tv_nsec.
 *
 * Signals do not interrupt the wait on Windows, so that rem is never set.
 *
 * @return 0
 */
static inline int nanosleep(const struct timespec *req, struct timespec *rem) {
  (void)rem;
  std::this_thread::sleep_for(std::chrono::seconds(req->tv_sec) + std::chrono::nanoseconds(req->tv_nsec));
  return (0);
}
#endif

#endif
