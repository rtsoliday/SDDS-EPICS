/**
 * @file pvaWaveformTest.cc
 * @brief Test-only checks for the PVA waveform conversions used by sddswget.
 *
 * softIocPVA cannot serve boolean or unsigned 64-bit arrays, so this program
 * builds pvData arrays directly, runs them through pvaWaveform.h, and exits
 * nonzero after printing each failed check.
 * @copyright See the Software License Agreement in LICENSE.
 */
#include "SDDS.h"
#include "pvaWaveform.h"

#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <initializer_list>
#include <string>
#include <vector>

namespace pvd = epics::pvData;

static long checks = 0, failures = 0;

/** Record one check, printing a description when it fails. */
static void check(bool passed, const std::string &description) {
  checks++;
  if (!passed) {
    failures++;
    fprintf(stderr, "FAIL: %s\n", description.c_str());
  }
}

/** Build a PVScalarArray of the given element type holding values. */
template <typename T>
static pvd::PVScalarArrayPtr makeArray(pvd::ScalarType type, std::initializer_list<T> values) {
  pvd::PVScalarArrayPtr array = pvd::getPVDataCreate()->createPVScalarArray(type);
  pvd::shared_vector<T> data(values.size());
  std::copy(values.begin(), values.end(), data.begin());
  array->putFrom<T>(pvd::freeze(data));
  return array;
}

/** Copy array into storage of type T for column type sddsType and compare with expected. */
template <typename T>
static void checkCopy(const char *label, pvd::PVScalarArrayPtr array, long sddsType, std::initializer_list<T> expected) {
  std::vector<T> output(array->getLength());
  bool copied = copyWaveformAsPVA(array, sddsType, output.data());
  check(copied && std::equal(expected.begin(), expected.end(), output.begin()) && output.size() == expected.size(),
        std::string(label) + " copied as " + SDDS_type_name[sddsType - 1]);
}

/** Compare the common column type selected for types with expected. */
static void checkCommonType(std::initializer_list<pvd::ScalarType> types, long expected) {
  std::vector<pvd::ScalarType> list(types);
  long actual = commonWaveformTypePVA(list.data(), list.size());
  std::string description = "common type of";
  for (pvd::ScalarType type : list)
    description += std::string(" ") + pvd::ScalarTypeFunc::name(type);
  description += std::string(" is ") + (actual ? SDDS_type_name[actual - 1] : "invalid") +
                 ", expected " + (expected ? SDDS_type_name[expected - 1] : "invalid");
  check(actual == expected, description);
}

int main() {
  /* Single element types keep their native storage. */
  checkCommonType({pvd::pvByte}, SDDS_CHARACTER);
  checkCommonType({pvd::pvUByte}, SDDS_CHARACTER);
  checkCommonType({pvd::pvShort}, SDDS_SHORT);
  checkCommonType({pvd::pvUShort}, SDDS_USHORT);
  checkCommonType({pvd::pvInt}, SDDS_LONG);
  checkCommonType({pvd::pvUInt}, SDDS_ULONG);
  checkCommonType({pvd::pvLong}, SDDS_LONG64);
  checkCommonType({pvd::pvULong}, SDDS_ULONG64);
  checkCommonType({pvd::pvFloat}, SDDS_FLOAT);
  checkCommonType({pvd::pvDouble}, SDDS_DOUBLE);
  checkCommonType({pvd::pvString}, SDDS_STRING);
  checkCommonType({pvd::pvBoolean}, SDDS_USHORT);

  /* Mixed signedness widens to a signed type that holds both ranges. */
  checkCommonType({pvd::pvByte, pvd::pvUByte}, SDDS_SHORT);
  checkCommonType({pvd::pvUShort, pvd::pvShort}, SDDS_LONG);
  checkCommonType({pvd::pvUShort, pvd::pvByte}, SDDS_LONG);
  checkCommonType({pvd::pvUInt, pvd::pvShort}, SDDS_LONG64);
  checkCommonType({pvd::pvUInt, pvd::pvLong}, SDDS_LONG64);
  checkCommonType({pvd::pvULong, pvd::pvLong}, SDDS_DOUBLE);
  checkCommonType({pvd::pvULong, pvd::pvByte}, SDDS_DOUBLE);
  checkCommonType({pvd::pvULong, pvd::pvUInt}, SDDS_ULONG64);
  checkCommonType({pvd::pvShort, pvd::pvInt}, SDDS_LONG);
  checkCommonType({pvd::pvBoolean, pvd::pvByte}, SDDS_CHARACTER);
  checkCommonType({pvd::pvBoolean, pvd::pvUInt}, SDDS_ULONG);

  /* Float holds 16-bit integers exactly; wider integers need double. */
  checkCommonType({pvd::pvFloat, pvd::pvShort}, SDDS_FLOAT);
  checkCommonType({pvd::pvFloat, pvd::pvUShort}, SDDS_FLOAT);
  checkCommonType({pvd::pvFloat, pvd::pvBoolean}, SDDS_FLOAT);
  checkCommonType({pvd::pvFloat, pvd::pvInt}, SDDS_DOUBLE);
  checkCommonType({pvd::pvFloat, pvd::pvULong}, SDDS_DOUBLE);
  checkCommonType({pvd::pvFloat, pvd::pvDouble}, SDDS_DOUBLE);
  checkCommonType({pvd::pvShort, pvd::pvDouble}, SDDS_DOUBLE);

  /* Strings cannot share a column with numbers. */
  checkCommonType({pvd::pvString, pvd::pvInt}, 0);
  checkCommonType({pvd::pvString, pvd::pvBoolean}, 0);

  /* Values survive conversion to the promoted types. */
  checkCopy<int32_t>("uint16 65535,0", makeArray<uint16_t>(pvd::pvUShort, {65535, 0}), SDDS_LONG, {65535, 0});
  checkCopy<int32_t>("int16 -1,-32768", makeArray<int16_t>(pvd::pvShort, {-1, -32768}), SDDS_LONG, {-1, -32768});
  checkCopy<int16_t>("uint8 200,255", makeArray<uint8_t>(pvd::pvUByte, {200, 255}), SDDS_SHORT, {200, 255});
  checkCopy<int16_t>("int8 -1,-128", makeArray<int8_t>(pvd::pvByte, {-1, -128}), SDDS_SHORT, {-1, -128});
  checkCopy<int64_t>("uint32 4294967295", makeArray<uint32_t>(pvd::pvUInt, {4294967295u}), SDDS_LONG64, {4294967295LL});
  checkCopy<uint64_t>("uint64 max", makeArray<uint64_t>(pvd::pvULong, {UINT64_MAX, 0}), SDDS_ULONG64, {UINT64_MAX, 0});
  checkCopy<int64_t>("int64 min", makeArray<int64_t>(pvd::pvLong, {INT64_MIN, -1}), SDDS_LONG64, {INT64_MIN, -1});
  checkCopy<double>("int32 16777217", makeArray<int32_t>(pvd::pvInt, {16777217}), SDDS_DOUBLE, {16777217.0});
  checkCopy<float>("int16 -32768", makeArray<int16_t>(pvd::pvShort, {-32768}), SDDS_FLOAT, {-32768.0f});

  /* pvData has no boolean-to-numeric array conversion, so every column type is checked. */
  pvd::PVScalarArrayPtr flags = makeArray<pvd::boolean>(pvd::pvBoolean, {1, 0, 1});
  checkCopy<int8_t>("boolean", flags, SDDS_CHARACTER, {1, 0, 1});
  checkCopy<uint16_t>("boolean", flags, SDDS_USHORT, {1, 0, 1});
  checkCopy<int16_t>("boolean", flags, SDDS_SHORT, {1, 0, 1});
  checkCopy<uint32_t>("boolean", flags, SDDS_ULONG, {1, 0, 1});
  checkCopy<int32_t>("boolean", flags, SDDS_LONG, {1, 0, 1});
  checkCopy<uint64_t>("boolean", flags, SDDS_ULONG64, {1, 0, 1});
  checkCopy<int64_t>("boolean", flags, SDDS_LONG64, {1, 0, 1});
  checkCopy<float>("boolean", flags, SDDS_FLOAT, {1, 0, 1});
  checkCopy<double>("boolean", flags, SDDS_DOUBLE, {1, 0, 1});

  /* String elements are duplicated for the SDDS string column. */
  pvd::PVScalarArrayPtr text = makeArray<std::string>(pvd::pvString, {"a", "", "hello world"});
  std::vector<char *> strings(3, nullptr);
  check(copyWaveformAsPVA(text, SDDS_STRING, strings.data()) && strings[0] && strings[1] && strings[2] &&
          std::string(strings[0]) == "a" && std::string(strings[1]).empty() && std::string(strings[2]) == "hello world",
        "string array copied as string");
  for (char *value : strings)
    free(value);
  check(!copyWaveformAsPVA(flags, SDDS_LONGDOUBLE, strings.data()), "long double storage is rejected");

  /* NTMultiChannel values may wrap the array in nested unions. */
  pvd::PVUnionPtr inner = pvd::getPVDataCreate()->createPVVariantUnion();
  inner->set(flags);
  pvd::PVUnionPtr outer = pvd::getPVDataCreate()->createPVVariantUnion();
  outer->set(inner);
  check(waveformArrayPVA(outer, "nested") == flags, "array found inside nested unions");
  check(waveformArrayPVA(inner, "direct") == flags, "array found inside a union");
  pvd::PVUnionPtr scalar = pvd::getPVDataCreate()->createPVVariantUnion();
  scalar->set(pvd::getPVDataCreate()->createPVScalar(pvd::pvDouble));
  check(!waveformArrayPVA(scalar, "scalar"), "scalar value is rejected");
  check(!waveformArrayPVA(pvd::PVUnionPtr(), "missing"), "missing value is rejected");

  printf("pvaWaveformTest: %ld of %ld checks passed\n", checks - failures, checks);
  return failures ? EXIT_FAILURE : EXIT_SUCCESS;
}
