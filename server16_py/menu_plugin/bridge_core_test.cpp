// bridge_core_test.cpp - host-side tests for bridge_core.h (pure logic, no Windows/FIFA dependencies).
// Built and run by build.bat test; main returns the number of failed checks.

#include <cstdio>
#include <string>
#include <vector>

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

static int CountLines(const std::string& s) {
    int n = 1;
    for (char c : s) n += (c == '\n');
    return n;
}

static void TestEcho() {
    CHECK(bridge::Answer("ECHO|hola") == "ECHO|hola");
    CHECK(bridge::Answer("ECHO|hola \xC3\xB1 \xE2\x82\xAC") == "ECHO|hola \xC3\xB1 \xE2\x82\xAC");
    CHECK(bridge::Answer("ECHO|a|b\nc") == "ECHO|a|b\nc");
    CHECK(bridge::Answer("ECHO|") == "ECHO|");
    CHECK(bridge::Answer("ECHO") == "ERR|ECHO");
}

static void TestList() {
    CHECK(bridge::Answer("LIST|0|3|") == "LIST|5000|0|Estadio 0001\nEstadio 0002\nEstadio 0003");
    CHECK(bridge::Answer("LIST|4999|10|") == "LIST|5000|4999|Estadio 5000");
    CHECK(bridge::Answer("LIST|9999|5|") == "LIST|5000|5000|");
    CHECK(bridge::Answer("LIST|0|500|").rfind("LIST|5000|0|Estadio 0001\n", 0) == 0);
    CHECK(CountLines(bridge::Answer("LIST|0|500|")) == 50);
    CHECK(bridge::Answer("LIST|0|5|0007") == "LIST|1|0|Estadio 0007");
    CHECK(bridge::Answer("LIST|0|5|zzz") == "LIST|0|0|");
    CHECK(bridge::Answer("LIST|0|0|") == "LIST|5000|0|");
    CHECK(bridge::Answer("LIST|-3|2|") == "LIST|5000|0|Estadio 0001\nEstadio 0002");
    CHECK(bridge::Answer("LIST|0|-1|") == "LIST|5000|0|");
    CHECK(bridge::Answer("LIST|2|2|") == "LIST|5000|2|Estadio 0003\nEstadio 0004");
    // Filter: case-insensitive ASCII substring.
    CHECK(bridge::Answer("LIST|0|1|ESTADIO 0100") == "LIST|1|0|Estadio 0100");
    CHECK(bridge::Answer("LIST|0|1|estadio 0100") == "LIST|1|0|Estadio 0100");
    CHECK(bridge::Answer("LIST|0|2|Estadio 000") ==
          "LIST|9|0|Estadio 0001\nEstadio 0002");
    CHECK(bridge::Answer("LIST|8|5|Estadio 000") == "LIST|9|8|Estadio 0009");
    // Filter may itself contain '|'; it simply matches nothing.
    CHECK(bridge::Answer("LIST|0|5|a|b") == "LIST|0|0|");
    // Huge numbers saturate instead of overflowing.
    CHECK(bridge::Answer("LIST|99999999999999999999999|5|") == "LIST|5000|5000|");
}

static void TestErrors() {
    CHECK(bridge::Answer("LIST|x|5|") == "ERR|LIST");
    CHECK(bridge::Answer("LIST|0|y|") == "ERR|LIST");
    CHECK(bridge::Answer("LIST||5|") == "ERR|LIST");
    CHECK(bridge::Answer("LIST|-|5|") == "ERR|LIST");
    CHECK(bridge::Answer("LIST|0|5") == "ERR|LIST");
    CHECK(bridge::Answer("LIST|0") == "ERR|LIST");
    CHECK(bridge::Answer("LIST") == "ERR|LIST");
    CHECK(bridge::Answer("") == "ERR|empty");
    CHECK(bridge::Answer("|x") == "ERR|empty");
    CHECK(bridge::Answer("FOO") == "ERR|FOO");
    CHECK(bridge::Answer("FOO|1|2") == "ERR|FOO");
    CHECK(bridge::Answer("ping") == "ERR|ping");
}

static void TestTruncation() {
    const std::vector<std::string> rows = {"aaaa", "bbbb", "cccc"};
    // Header "LIST|10|0|" is 10 bytes; rows are joined by '\n'.
    CHECK(bridge::detail::FormatList(10, 0, rows, 1000) == "LIST|10|0|aaaa\nbbbb\ncccc");
    CHECK(bridge::detail::FormatList(10, 0, rows, 24) == "LIST|10|0|aaaa\nbbbb\ncccc");
    // One byte short for the third row: it is dropped whole, never cut.
    CHECK(bridge::detail::FormatList(10, 0, rows, 23) == "LIST|10|0|aaaa\nbbbb");
    CHECK(bridge::detail::FormatList(10, 0, rows, 19) == "LIST|10|0|aaaa\nbbbb");
    CHECK(bridge::detail::FormatList(10, 0, rows, 18) == "LIST|10|0|aaaa");
    CHECK(bridge::detail::FormatList(10, 0, rows, 14) == "LIST|10|0|aaaa");
    CHECK(bridge::detail::FormatList(10, 0, rows, 13) == "LIST|10|0|");
    // Even if the limit is smaller than the header, the header is kept.
    CHECK(bridge::detail::FormatList(10, 0, rows, 5) == "LIST|10|0|");
    // Multi-byte UTF-8 rows count in bytes.
    const std::vector<std::string> utf = {"\xE2\x82\xAC\xE2\x82\xAC", "x"};  // 6 bytes, 1 byte
    CHECK(bridge::detail::FormatList(2, 0, utf, 16) == "LIST|2|0|\xE2\x82\xAC\xE2\x82\xAC");
    CHECK(bridge::detail::FormatList(2, 0, utf, 17) == "LIST|2|0|\xE2\x82\xAC\xE2\x82\xAC\nx");
    // The real limit is a named constant and real answers respect it.
    static_assert(bridge::kMaxAnswerBytes == 16384, "protocol limit");
    CHECK(bridge::Answer("LIST|0|50|").size() <= bridge::kMaxAnswerBytes);
}

int main() {
    TestPing();
    TestEcho();
    TestList();
    TestErrors();
    TestTruncation();
    std::printf("%d checks, %d failed\n", g_checks, g_failures);
    return g_failures;
}
