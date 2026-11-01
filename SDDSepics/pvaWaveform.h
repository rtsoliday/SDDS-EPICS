/**
 * @file pvaWaveform.h
 * @brief Conversion of PVAccess scalar arrays into SDDS waveform columns.
 *
 * sddswget and the test-only program pvaWaveformTest share these helpers, so
 * type promotion and element conversion can be checked for pvData array types
 * that softIocPVA cannot serve (booleans and unsigned 64-bit integers).
 * @copyright See the Software License Agreement in LICENSE.
 */
#ifndef PVA_WAVEFORM_H
#define PVA_WAVEFORM_H

#include "SDDS.h"

#include <algorithm>
#include <cstdint>
#include <cstdio>
#include <string>

#include "pv/pvData.h"

/** Resolve an NTMultiChannel value, accepting direct arrays and nested unions. */
static inline epics::pvData::PVScalarArrayPtr waveformArrayPVA(epics::pvData::PVUnionPtr value, const char *name) {
  epics::pvData::PVFieldPtr field = value ? value->get() : epics::pvData::PVFieldPtr();
  while (field && field->getField()->getType() == epics::pvData::union_)
    field = std::tr1::static_pointer_cast<epics::pvData::PVUnion>(field)->get();
  if (!field || field->getField()->getType() != epics::pvData::scalarArray) {
    fprintf(stderr, "error (sddswget): %s did not return a scalar array\n", name);
    return epics::pvData::PVScalarArrayPtr();
  }
  return std::tr1::static_pointer_cast<epics::pvData::PVScalarArray>(field);
}

/**
 * Choose one SDDS column type that holds every waveform's values.
 *
 * Integer arrays keep exact values: mixing signed and unsigned arrays widens to
 * a signed type that covers both ranges. Floating-point arrays select float only
 * when every integer array fits its 24-bit mantissa. Combinations with no exact
 * common type (unsigned 64-bit with signed, 64-bit integers with floating point)
 * are stored as double. Booleans fit every numeric type.
 *
 * @return The SDDS type, or 0 for a string/numeric mixture or an unsupported type.
 */
static inline long commonWaveformTypePVA(const epics::pvData::ScalarType *types, long count) {
  bool string = false, numeric = false, floating = false, doublePrecision = false;
  int signedBits = 0, unsignedBits = 0;
  for (long i = 0; i < count; i++) {
    numeric |= types[i] != epics::pvData::pvString;
    switch (types[i]) {
    case epics::pvData::pvBoolean:
      break;
    case epics::pvData::pvByte:
      signedBits = (std::max)(signedBits, 8);
      break;
    case epics::pvData::pvUByte:
      unsignedBits = (std::max)(unsignedBits, 8);
      break;
    case epics::pvData::pvShort:
      signedBits = (std::max)(signedBits, 16);
      break;
    case epics::pvData::pvUShort:
      unsignedBits = (std::max)(unsignedBits, 16);
      break;
    case epics::pvData::pvInt:
      signedBits = (std::max)(signedBits, 32);
      break;
    case epics::pvData::pvUInt:
      unsignedBits = (std::max)(unsignedBits, 32);
      break;
    case epics::pvData::pvLong:
      signedBits = (std::max)(signedBits, 64);
      break;
    case epics::pvData::pvULong:
      unsignedBits = (std::max)(unsignedBits, 64);
      break;
    case epics::pvData::pvFloat:
      floating = true;
      break;
    case epics::pvData::pvDouble:
      floating = doublePrecision = true;
      break;
    case epics::pvData::pvString:
      string = true;
      break;
    default:
      return 0;
    }
  }
  if (string)
    return numeric ? 0 : SDDS_STRING;
  if (floating)
    return doublePrecision || (std::max)(signedBits, unsignedBits) > 16 ? SDDS_DOUBLE : SDDS_FLOAT;
  /* A signed column needs the next width above the widest unsigned input. */
  bool isSigned = signedBits > 0;
  int bits = isSigned ? (std::max)(signedBits, unsignedBits ? 2 * unsignedBits : 0) : unsignedBits;
  switch (bits) {
  case 0:
    return SDDS_USHORT; /* booleans only */
  case 8:
    return SDDS_CHARACTER;
  case 16:
    return isSigned ? SDDS_SHORT : SDDS_USHORT;
  case 32:
    return isSigned ? SDDS_LONG : SDDS_ULONG;
  case 64:
    return isSigned ? SDDS_LONG64 : SDDS_ULONG64;
  default:
    return SDDS_DOUBLE;
  }
}

/** Convert a PVA array directly to the common SDDS column's storage type. */
template <typename T>
static inline void copyWaveformPVA(epics::pvData::PVScalarArrayPtr array, void *destination) {
  if (array->getScalarArray()->getElementType() == epics::pvData::pvBoolean) {
    /* pvData refuses boolean-to-numeric array conversion, so read booleans natively. */
    epics::pvData::shared_vector<const epics::pvData::boolean> flags;
    array->getAs<epics::pvData::boolean>(flags);
    std::transform(flags.begin(), flags.end(), static_cast<T *>(destination),
                   [](epics::pvData::boolean flag) { return static_cast<T>(flag != 0); });
    return;
  }
  epics::pvData::shared_vector<const T> values;
  array->getAs<T>(values);
  std::copy(values.begin(), values.end(), static_cast<T *>(destination));
}

/**
 * Store a PVA array in memory laid out for an SDDS column of type sddsType.
 *
 * String elements are duplicated with SDDS_CopyString and must be freed by the caller.
 *
 * @return false if sddsType is not a supported column type.
 */
static inline bool copyWaveformAsPVA(epics::pvData::PVScalarArrayPtr array, long sddsType, void *destination) {
  switch (sddsType) {
  case SDDS_CHARACTER:
    copyWaveformPVA<int8_t>(array, destination);
    return true;
  case SDDS_USHORT:
    copyWaveformPVA<uint16_t>(array, destination);
    return true;
  case SDDS_SHORT:
    copyWaveformPVA<int16_t>(array, destination);
    return true;
  case SDDS_ULONG:
    copyWaveformPVA<uint32_t>(array, destination);
    return true;
  case SDDS_LONG:
    copyWaveformPVA<int32_t>(array, destination);
    return true;
  case SDDS_ULONG64:
    copyWaveformPVA<uint64_t>(array, destination);
    return true;
  case SDDS_LONG64:
    copyWaveformPVA<int64_t>(array, destination);
    return true;
  case SDDS_FLOAT:
    copyWaveformPVA<float>(array, destination);
    return true;
  case SDDS_DOUBLE:
    copyWaveformPVA<double>(array, destination);
    return true;
  case SDDS_STRING: {
    epics::pvData::shared_vector<const std::string> values;
    array->getAs<std::string>(values);
    for (size_t row = 0; row < values.size(); row++)
      SDDS_CopyString(static_cast<char **>(destination) + row, values[row].c_str());
    return true;
  }
  default:
    return false;
  }
}

#endif
