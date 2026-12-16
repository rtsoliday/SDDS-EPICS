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
 * Blanks around the number are ignored, because SDDS_GetColumnInString() pads
 * numbers with them. The output may alias the input. Return 1 on success, 0 for
 * non-decimal input or a fraction when truncation is disabled, and -1 for overflow.
 */
static inline int decimalInteger(char *out, const char *text, int truncateFraction) {
  const char *cursor = text + strspn(text, " \t"), *first = NULL, *end;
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
  if (cursor[strspn(cursor, " \t")])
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

/** @brief Return 1 for digits with an optional sign, such as 16777217.
 *
 * Such text asks for exactly that integer. A number with a decimal point or an
 * exponent, such as 3.520550e+08, asks for the nearest value that a PV can hold.
 */
static inline int isIntegerNotation(const char *text) {
  size_t digits;
  text += strspn(text, " \t");
  text += *text == '+' || *text == '-';
  digits = strspn(text, "0123456789");
  return digits > 0 && !text[digits + strspn(text + digits, " \t")];
}

/** @brief Name another field of the record to which a PV name belongs.
 * Return NULL if there is no memory. The caller frees the name.
 */
static inline char *caSiblingName(const char *pv, const char *field) {
  size_t length = strcspn(pv, ".");
  char *name = (char *)malloc(length + strlen(field) + 1);
  if (name) {
    memcpy(name, pv, length);
    strcpy(name + length, field);
  }
  return name;
}

/** @brief Name the field that holds the element type of an array PV.
 *
 * Return NULL if no such field is known. These are the value of a record and the
 * arguments of an aSub record. The caller frees the name.
 */
static inline char *caElementTypeName(const char *pv) {
  const char *field = strchr(pv, '.');
  char typeField[8];
  if (!field || !strcmp(field, ".VAL"))
    return caSiblingName(pv, ".FTVL");
  if (field[1] >= 'A' && field[1] <= 'U' && !field[2])
    snprintf(typeField, sizeof(typeField), ".FT%c", field[1]);
  else if (!strncmp(field, ".VAL", 4) && field[4] >= 'A' && field[4] <= 'U' && !field[5])
    snprintf(typeField, sizeof(typeField), ".FTV%c", field[4]);
  else
    return NULL;
  return caSiblingName(pv, typeField);
}

/** @brief Read fields as text using temporary CA channels.
 *
 * All requests are sent together, so missing fields cost one timeout and not one
 * each. A NULL name is left out. Text that could not be read is empty.
 * Closing a channel also cancels its outstanding get before the caller releases
 * the buffer.
 */
static inline void caReadTexts(long count, char **name, char (*text)[MAX_STRING_SIZE], double timeout) {
  chid *channel = (chid *)calloc(count > 0 ? count : 1, sizeof(*channel));
  long i;
  for (i = 0; i < count; i++)
    text[i][0] = 0;
  if (!channel)
    return;
  for (i = 0; i < count; i++)
    if (name[i] && ca_search(name[i], &channel[i]) != ECA_NORMAL)
      channel[i] = NULL;
  ca_pend_io(timeout);
  for (i = 0; i < count; i++)
    if (channel[i] && ca_state(channel[i]) == cs_conn)
      ca_get(DBR_STRING, channel[i], text[i]);
  ca_pend_io(timeout);
  for (i = 0; i < count; i++)
    if (channel[i])
      ca_clear_channel(channel[i]);
  free(channel);
}

/** @brief Read another field of the record to which a PV name belongs.
 * Return 0 and empty text if it cannot be read.
 */
static inline int caRecordText(const char *pv, const char *field, char *text, double timeout) {
  char *name = caSiblingName(pv, field);
  char value[1][MAX_STRING_SIZE];
  caReadTexts(1, &name, value, timeout);
  strcpy(text, value[0]);
  free(name);
  return text[0] != 0;
}

/** @brief Replace a rounded double by the original digits of an INT64 record.
 *
 * Other numbers are left unchanged, also if the record type cannot be read:
 * most numbers that are this large are doubles, such as limits of 1e20.
 * Return 0 only for an INT64 record whose digits cannot be read.
 */
static inline int caSnapshotNumber(const char *pv, char *text, double timeout) {
  const char *field = strchr(pv, '.');
  char value[MAX_STRING_SIZE];
  if (!caRecordText(pv, ".RTYP", value, timeout) ||
      (strcmp(value, "int64in") && strcmp(value, "int64out")))
    return 1;
  if (!caRecordText(pv, field ? field : ".VAL", value, timeout))
    return 0;
  /* Such a record also has double fields, whose text may not be an integer. */
  decimalInteger(text, value, 0);
  return 1;
}
#endif
