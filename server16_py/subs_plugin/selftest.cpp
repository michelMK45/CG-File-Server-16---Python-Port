// selftest.cpp - checks that subs_stub.h builds exactly the bytes dinput8 L9.120 writes for L9-39.
// Expected bytes: L9.120's installer (function 0xD4B0) replayed by hand for ring page 0x7FF000001000,
// return address 0x144B8909E (exe base 0x140000000) and Anzahl=5, with Erzwingen=0 and 1.
// Built and run by build.bat; exit code 0 = identical.
#include <cstdio>
#include <cstring>

#include "subs_stub.h"

namespace {

int FromHex(const char* hex, uint8_t* out) {
    int n = 0;
    for (; hex[0] && hex[1]; hex += 2) {
        unsigned v = 0;
        std::sscanf(hex, "%2x", &v);
        out[n++] = static_cast<uint8_t>(v);
    }
    return n;
}

int Check(const char* name, const uint8_t* got, size_t got_size, const char* expected_hex) {
    uint8_t expected[256];
    const int size = FromHex(expected_hex, expected);
    if (static_cast<size_t>(size) != got_size || std::memcmp(got, expected, got_size) != 0) {
        std::printf("FAIL %s: %zu bytes, expected %d\n  got      ", name, got_size, size);
        for (size_t i = 0; i < got_size; ++i) std::printf("%02x", got[i]);
        std::printf("\n  expected %s\n", expected_hex);
        return 1;
    }
    std::printf("ok   %s (%zu bytes)\n", name, got_size);
    return 0;
}

}  // namespace

int main() {
    const uint64_t ring = 0x7FF000001000ull;
    const uint64_t ret = 0x140000000ull + subs::kReturnRva;
    int failures = 0;
    uint8_t stub[subs::kStubMaxSize];

    size_t n = subs::BuildStub(stub, ring, ret, 5, false);
    failures += Check("stub Force=0 (L9 Erzwingen=0)", stub, n,
        "418b470c49ba00100000f07f000041bb01000000f0450fc11a4183e31f41c1e3044f8d5c1a40418903418b47d841894304"
        "8b8424f00000004189430c418b470c83f8037f05b805000000418943084189470c8986e0010000ff25000000009e90b84401000000");
    n = subs::BuildStub(stub, ring, ret, 5, true);
    failures += Check("stub Force=1 (L9 Erzwingen=1)", stub, n,
        "418b470c49ba00100000f07f000041bb01000000f0450fc11a4183e31f41c1e3044f8d5c1a40418903418b47d841894304"
        "8b8424f00000004189430c418b470cb805000000418943084189470c8986e0010000ff25000000009e90b84401000000");

    // L9: E9 <stub - (exe+0x4B89099)> 90 90 90 90 90
    uint8_t hook[subs::kHookSize];
    subs::BuildHook(hook, 0x140000000ull + subs::kHookRva, 0x150000000ull);
    failures += Check("hook jmp", hook, sizeof(hook), "e9676f470b9090909090");

    // Original bytes = the qwords/words L9 compares before patching.
    failures += Check("original bytes", subs::kOriginal, sizeof(subs::kOriginal),
        "48c786c0fdffff0000000041" "8b470c8986e0010000" "418b470c899e0402");

    std::printf(failures ? "SELFTEST FAILED\n" : "SELFTEST OK\n");
    return failures ? 1 : 0;
}
