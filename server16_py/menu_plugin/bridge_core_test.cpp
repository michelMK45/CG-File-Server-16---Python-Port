// bridge_core_test.cpp - host-side tests for bridge_core.h (pure logic, no Windows/FIFA dependencies).
// Built and run by build.bat test; main returns the number of failed checks.

#include <cstdio>
#include <string>

#include "bridge_core.h"

namespace {

int g_checks = 0;
int g_failures = 0;

}  // namespace

#define CHECK(expr)                                                         \
    do {                                                                    \
        ++g_checks;                                                         \
        if (!(expr)) {                                                      \
            ++g_failures;                                                   \
            std::printf("%s:%d: CHECK failed: %s\n", __FILE__, __LINE__, #expr); \
        }                                                                   \
    } while (0)

static void TestPing() {
    CHECK(bridge::Answer("PING") == "PONG|spike-1");
}

int main() {
    TestPing();
    std::printf("%d checks, %d failed\n", g_checks, g_failures);
    return g_failures;
}
