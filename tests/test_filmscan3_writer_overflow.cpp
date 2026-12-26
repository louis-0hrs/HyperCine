// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Binds the real FilmScan3 Writer to the 64-MiB chunk boundary. No codec,
// admission, geometry or memory-model change; the constants are test-side
// literals checked against the model header.
#include "../src/core/filmscan3_memory.h"
#include "../src/core/filmscan3_writer.h"

#include <algorithm>
#include <cstdint>
#include <cstdio>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace {
using hypercine::standalone::detail::kFilmScan3WriterChunkByteLimit;
using hypercine::standalone::detail::kFilmScan3WriterChunkWordLimit;
using hypercine::standalone::detail::Writer;

constexpr std::size_t kChunkKey = 0x2200;
constexpr std::size_t kBlockBytes = 65536;
constexpr std::size_t kWordLimit = 0xffffff;
constexpr std::size_t kOverflowWords = 0x1000000;
constexpr std::size_t kChunkLimitBytes = 64u * 1024u * 1024u;

int checks = 0;
int failures = 0;

void Check(bool ok, const char* what) {
    ++checks;
    if (!ok) {
        ++failures;
        std::printf("FAIL %s\n", what);
    }
}

bool TagEquals(const std::vector<uint8_t>& bytes, const uint8_t (&tag)[4]) {
    if (bytes.size() < 4) return false;
    for (std::size_t i = 0; i < 4; ++i)
        if (bytes[i] != tag[i]) return false;
    return true;
}

bool PayloadIntact(const std::vector<uint8_t>& bytes, std::size_t content) {
    if (bytes.size() != content + 4) return false;
    if (content == 0) return true;
    return bytes[4] == 0x5a && bytes.back() == 0x5a;
}

struct RowResult {
    bool threw = false;
    std::string error;
    bool end_unchanged = false;
    std::vector<uint8_t> bytes;
};

RowResult RunRow(std::size_t words, std::size_t capacity) {
    RowResult result;
    Writer writer(capacity);
    const std::size_t content = words * 4;
    std::vector<uint8_t> block(kBlockBytes, 0x5a);
    try {
        const auto at = writer.Begin(static_cast<unsigned>(kChunkKey));
        std::size_t remaining = content;
        while (remaining) {
            const auto take = std::min(remaining, kBlockBytes);
            writer.Append(std::vector<uint8_t>(block.begin(), block.begin() + take));
            remaining -= take;
        }
        const auto before_end = writer.bytes;
        try {
            writer.End(at, static_cast<unsigned>(kChunkKey));
        } catch (...) {
            result.end_unchanged = writer.bytes == before_end;
            throw;
        }
    } catch (const std::length_error& e) {
        result.threw = true;
        result.error = e.what();
    } catch (const std::exception& e) {
        result.threw = true;
        result.error = std::string("unexpected: ") + e.what();
    }
    result.bytes = std::move(writer.bytes);
    return result;
}

}  // namespace

int main() {
    Check(kFilmScan3WriterChunkWordLimit == 0xffffffu,
          "writer word limit literal 0xffffff");
    Check(kFilmScan3WriterChunkByteLimit == 67108860u,
          "writer byte limit literal 67108860");
    Check(kFilmScan3WriterChunkByteLimit == kFilmScan3WriterChunkWordLimit * 4u,
          "writer byte limit is four bytes per word");
    Check(kChunkLimitBytes == 64ull * 1024ull * 1024ull,
          "64 MiB chunk literal");
    Check((kWordLimit + 1) * 4 == kChunkLimitBytes,
          "max chunk with four-byte tag is exactly 64 MiB");
    Check(kOverflowWords * 4 == 67108864u,
          "overflow content is 67108864 bytes");
    Check(kWordLimit * 4 == 67108860u,
          "max content is 67108860 bytes");

    // 0xfffffe words: 1023 * 65536 + 65528 content bytes, End succeeds.
    // 0xffffff words: 1023 * 65536 + 65532 content bytes (the chunk tag
    //   occupies another 4 bytes, making the whole chunk exactly 64 MiB).
    Check(0xfffffeu * 4u == 1023u * kBlockBytes + 65528u,
          "0xfffffe content block count");
    Check(kWordLimit * 4u == 1023u * kBlockBytes + 65532u,
          "0xffffff content block count");
    Check(kOverflowWords * 4u == 1024u * kBlockBytes,
          "0x1000000 content block count");

    struct Row {
        const char* name;
        std::size_t words;
        bool ok;
        const char* error;
        uint8_t tag[4];
    };
    const Row rows[] = {
        {"zero", 0, true, "", {0xDE, 0x00, 0x00, 0x00}},
        {"0xfffffe", 0xfffffeu, true, "", {0xDD, 0x01, 0xFF, 0xFE}},
        {"0xffffff", kWordLimit, true, "", {0xDD, 0x01, 0xFF, 0xFF}},
        {"0x1000000", kOverflowWords, false, "CFHD chunk overflow",
         {0x22, 0x00, 0x00, 0x00}},
    };
    for (const auto& row : rows) {
        const auto content = row.words * 4;
        const auto chunk = content + 4;
        const auto result = RunRow(row.words, chunk);
        Check(result.bytes.size() == chunk, row.name);
        Check(TagEquals(result.bytes, row.tag), row.name);
        if (row.ok) {
            Check(!result.threw, row.name);
            Check(result.error.empty(), row.name);
            Check(result.bytes.size() == content + 4, row.name);
            Check(PayloadIntact(result.bytes, content), row.name);
        } else {
            Check(result.threw, row.name);
            Check(result.error == row.error, row.name);
            Check(result.end_unchanged, row.name);
            Check(result.bytes.size() == content + 4, row.name);
        }
    }

    // Exact 64-MiB total capacity: mutation of Check's strict comparison
    // must reject the maximal chunk at the last append.
    {
        const auto content = kWordLimit * 4;
        const auto result = RunRow(kWordLimit, content + 4);
        Check(!result.threw && result.bytes.size() == kChunkLimitBytes, "exact 64 MiB capacity");
    }

    // Early-refusal safety control: a refused first nonempty Append leaves
    // only the four-byte chunk tag (or an empty buffer). Payload inspection
    // must reject those by actual size instead of reading bytes[4].
    {
        const auto refused = RunRow(0xfffffeu, 4);
        Check(refused.threw && refused.error == "CFHD capacity exceeded",
              "early refusal control: first nonempty append refused");
        Check(refused.bytes.size() == 4, "early refusal control: tag-only buffer");
        const std::vector<uint8_t> tag_only{0x22, 0x00, 0x00, 0x00};
        Check(!PayloadIntact(tag_only, 0xfffffeu * 4u),
              "early refusal control: tag-only payload rejected");
        Check(!PayloadIntact({}, 0xfffffeu * 4u),
              "early refusal control: empty payload rejected");
    }

    std::printf("FILMSCAN3-WRITER-OVERFLOW %s checks=%d failures=%d\n",
                failures == 0 ? "PASS" : "FAIL", checks, failures);
    return failures == 0 ? 0 : 1;
}
