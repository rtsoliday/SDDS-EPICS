/**
 * @file epicsNumeric.h
 * @brief Numeric conversions shared by the CA and PVAccess clients.
 * See the repository LICENSE for distribution terms.
 */
#ifndef SDDS_EPICS_NUMERIC_H
#define SDDS_EPICS_NUMERIC_H

#include <cadef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/** @brief Preserve the familiar snapshot format when it already round-trips. */
static inline void formatSnapshotReal(char *text, size_t size, double value, int single) {
  snprintf(text, size, single ? "%.6le" : "%.15le", value);
  if (single ? (float)strtod(text, NULL) != (float)value : strtod(text, NULL) != value)
    snprintf(text, size, single ? "%.8le" : "%.16le", value);
}

/** @brief Expand a decimal number without first rounding it to double.
 *
 * The output may alias the input. Return 1 on success, 0 for non-decimal
 * input or a fraction when truncation is disabled, and -1 for overflow.
 */
static inline int decimalInteger(char *out, const char *text, int truncateFraction) {
  const char *cursor = text, *first = NULL, *end;
  int negative = *cursor == '-', dot = 0, digit = 0;
  long exponent = 0, places = 0, significant = 0, last = 0, written = 0;
  char result[MAX_STRING_SIZE];

  if (*cursor == '+' || *cursor == '-')
    cursor++;
  for (; *cursor; cursor++) {
    if (*cursor == '.' && !dot) {
      dot = 1;
      continue;
    }
    if (*cursor < '0' || *cursor > '9')
      break;
    digit = 1;
    if (!first && *cursor != '0')
      first = cursor;
    if (dot && !first)
      places--;
    if (first) {
      if (!dot)
        places++;
      significant++;
      if (*cursor != '0')
        last = significant;
    }
  }
  if (!digit)
    return 0;
  end = cursor;
  if (*cursor == 'e' || *cursor == 'E') {
    char *after;
    cursor++;
    if (*cursor != '+' && *cursor != '-' && (*cursor < '0' || *cursor > '9'))
      return 0;
    exponent = strtol(cursor, &after, 10);
    if (after == cursor)
      return 0;
    cursor = after;
  }
  if (*cursor)
    return 0;
  if (!first) {
    strcpy(out, "0");
    return 1;
  }
  if (exponent > MAX_STRING_SIZE - 2 - negative - places)
    return -1;
  if (exponent <= -places) {
    if (!truncateFraction)
      return 0;
    strcpy(out, "0");
    return 1;
  }
  places += exponent;
  if (!truncateFraction && last > places)
    return 0;
  if (negative)
    result[written++] = '-';
  while (places-- > 0) {
    if (first < end && *first == '.')
      first++;
    result[written++] = first < end ? *first++ : '0';
  }
  result[written] = 0;
  memcpy(out, result, written + 1);
  return 1;
}

/** @brief Read one record field using a temporary CA channel.
 *
 * Closing the channel also cancels any outstanding get before the caller
 * releases its buffer. Only probe companion fields of the record value.
 */
static inline int caRecordText(const char *pv, const char *field, char *text, double timeout) {
  size_t length = strlen(pv);
  char *name;
  chid channel;
  int ok = 0;

  if (length >= 4 && !strcmp(pv + length - 4, ".VAL"))
    length -= 4;
  if (memchr(pv, '.', length))
    return 0;
  name = (char *)malloc(length + strlen(field) + 1);
  if (!name)
    return 0;
  memcpy(name, pv, length);
  strcpy(name + length, field);
  text[0] = 0;
  if (ca_search(name, &channel) == ECA_NORMAL) {
    ok = ca_pend_io(timeout) == ECA_NORMAL &&
      ca_get(DBR_STRING, channel, text) == ECA_NORMAL &&
      ca_pend_io(timeout) == ECA_NORMAL && text[0];
    ca_clear_channel(channel);
  }
  free(name);
  return ok;
}

/** @brief Keep the original digits of an INT64 record in a scalar snapshot.
 * An ordinary floating point record keeps its round-trip double format.
 */
static inline int caSnapshotNumber(const char *pv, char *text, double timeout) {
  char type[MAX_STRING_SIZE];
  if (!caRecordText(pv, ".RTYP", type, timeout))
    return 0;
  if (strcmp(type, "int64in") && strcmp(type, "int64out"))
    return 1;
  return caRecordText(pv, ".VAL", text, timeout);
}
#endif
