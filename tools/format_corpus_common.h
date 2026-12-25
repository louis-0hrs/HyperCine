// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.

// Shared helpers for the issue #36 format-corpus tools. Header-only so the
// export tool and its unit test use the same hashing and normalization code.

#pragma once

#ifndef HYPERCINE_FORMAT_CORPUS_COMMON_H
#define HYPERCINE_FORMAT_CORPUS_COMMON_H

#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <Windows.h>
#include <bcrypt.h>
#endif

#include <array>
#include <cstdint>
#include <cstring>
#include <iomanip>
#include <sstream>
#include <string>
#include <vector>

namespace hypercine_format {

#ifdef _WIN32
inline std::string Sha256Hex(const uint8_t* data, size_t size) {
    BCRYPT_ALG_HANDLE alg = nullptr;
    BCRYPT_HASH_HANDLE hash = nullptr;
    DWORD object_size = 0;
    DWORD got = 0;
    if (BCryptOpenAlgorithmProvider(&alg, BCRYPT_SHA256_ALGORITHM, nullptr, 0) < 0) return {};
    if (BCryptGetProperty(alg, BCRYPT_OBJECT_LENGTH, reinterpret_cast<PUCHAR>(&object_size),
                          sizeof(object_size), &got, 0) < 0) {
        BCryptCloseAlgorithmProvider(alg, 0);
        return {};
    }
    std::vector<uint8_t> object(object_size);
    std::array<uint8_t, 32> digest{};
    const bool ok = BCryptCreateHash(alg, &hash, object.data(), object_size, nullptr, 0, 0) >= 0 &&
                    BCryptHashData(hash, const_cast<PUCHAR>(data), static_cast<ULONG>(size), 0) >= 0 &&
                    BCryptFinishHash(hash, digest.data(), static_cast<ULONG>(digest.size()), 0) >= 0;
    if (hash) BCryptDestroyHash(hash);
    BCryptCloseAlgorithmProvider(alg, 0);
    if (!ok) return {};
    std::ostringstream out;
    out << std::hex << std::setfill('0');
    for (uint8_t byte : digest) out << std::setw(2) << static_cast<unsigned>(byte);
    return out.str();
}
#else
namespace detail {

inline uint32_t Sha256RotR(uint32_t x, uint32_t n) {
    return (x >> n) | (x << (32u - n));
}

constexpr uint32_t kSha256K[64] = {
    0x428a2f98u, 0x71374491u, 0xb5c0fbcfu, 0xe9b5dba5u, 0x3956c25bu, 0x59f111f1u, 0x923f82a4u, 0xab1c5ed5u,
    0xd807aa98u, 0x12835b01u, 0x243185beu, 0x550c7dc3u, 0x72be5d74u, 0x80deb1feu, 0x9bdc06a7u, 0xc19bf174u,
    0xe49b69c1u, 0xefbe4786u, 0x0fc19dc6u, 0x240ca1ccu, 0x2de92c6fu, 0x4a7484aau, 0x5cb0a9dcu, 0x76f988dau,
    0x983e5152u, 0xa831c66du, 0xb00327c8u, 0xbf597fc7u, 0xc6e00bf3u, 0xd5a79147u, 0x06ca6351u, 0x14292967u,
    0x27b70a85u, 0x2e1b2138u, 0x4d2c6dfcu, 0x53380d13u, 0x650a7354u, 0x766a0abbu, 0x81c2c92eu, 0x92722c85u,
    0xa2bfe8a1u, 0xa81a664bu, 0xc24b8b70u, 0xc76c51a3u, 0xd192e819u, 0xd6990624u, 0xf40e3585u, 0x106aa070u,
    0x19a4c116u, 0x1e376c08u, 0x2748774cu, 0x34b0bcb5u, 0x391c0cb3u, 0x4ed8aa4au, 0x5b9cca4fu, 0x682e6ff3u,
    0x748f82eeu, 0x78a5636fu, 0x84c87814u, 0x8cc70208u, 0x90befffau, 0xa4506cebu, 0xbef9a3f7u, 0xc67178f2u
};

inline void Sha256Transform(uint32_t state[8], const uint8_t block[64]) {
    uint32_t w[64];
    for (int i = 0; i < 16; ++i) {
        w[i] = (static_cast<uint32_t>(block[i * 4]) << 24) |
               (static_cast<uint32_t>(block[i * 4 + 1]) << 16) |
               (static_cast<uint32_t>(block[i * 4 + 2]) << 8) |
               static_cast<uint32_t>(block[i * 4 + 3]);
    }
    for (int i = 16; i < 64; ++i) {
        const uint32_t s0 = Sha256RotR(w[i - 15], 7) ^ Sha256RotR(w[i - 15], 18) ^ (w[i - 15] >> 3);
        const uint32_t s1 = Sha256RotR(w[i - 2], 17) ^ Sha256RotR(w[i - 2], 19) ^ (w[i - 2] >> 10);
        w[i] = w[i - 16] + s0 + w[i - 7] + s1;
    }
    uint32_t a = state[0], b = state[1], c = state[2], d = state[3];
    uint32_t e = state[4], f = state[5], g = state[6], h = state[7];
    for (int i = 0; i < 64; ++i) {
        const uint32_t s1 = Sha256RotR(e, 6) ^ Sha256RotR(e, 11) ^ Sha256RotR(e, 25);
        const uint32_t ch = (e & f) ^ ((~e) & g);
        const uint32_t temp1 = h + s1 + ch + kSha256K[i] + w[i];
        const uint32_t s0 = Sha256RotR(a, 2) ^ Sha256RotR(a, 13) ^ Sha256RotR(a, 22);
        const uint32_t maj = (a & b) ^ (a & c) ^ (b & c);
        const uint32_t temp2 = s0 + maj;
        h = g; g = f; f = e; e = d + temp1;
        d = c; c = b; b = a; a = temp1 + temp2;
    }
    state[0] += a; state[1] += b; state[2] += c; state[3] += d;
    state[4] += e; state[5] += f; state[6] += g; state[7] += h;
}

}  // namespace detail

// Portable FIPS 180-4 SHA-256 for non-Windows hosts. Mirrors the reference
// implementation in src/core/phase2c_encoder.cpp so every helper emits the
// same lowercase hex digest without an external crypto dependency.
inline std::string Sha256Hex(const uint8_t* data, size_t size) {
    if (data == nullptr && size != 0) return {};
    uint32_t state[8] = {
        0x6a09e667u, 0xbb67ae85u, 0x3c6ef372u, 0xa54ff53au,
        0x510e527fu, 0x9b05688cu, 0x1f83d9abu, 0x5be0cd19u
    };
    size_t offset = 0;
    while (offset + 64 <= size) {
        detail::Sha256Transform(state, data + offset);
        offset += 64;
    }
    uint8_t tail[128] = {};
    const size_t rem = size - offset;
    if (rem > 0) std::memcpy(tail, data + offset, rem);
    tail[rem] = 0x80u;
    const size_t pad_blocks = (rem >= 56) ? 2u : 1u;
    const uint64_t bit_len = static_cast<uint64_t>(size) * 8ull;
    for (int i = 0; i < 8; ++i) {
        tail[pad_blocks * 64 - 1 - i] = static_cast<uint8_t>((bit_len >> (i * 8)) & 0xFFu);
    }
    detail::Sha256Transform(state, tail);
    if (pad_blocks == 2u) detail::Sha256Transform(state, tail + 64);

    static const char kHex[] = "0123456789abcdef";
    std::string out(64, '0');
    for (int i = 0; i < 8; ++i) {
        for (int b = 0; b < 4; ++b) {
            const uint8_t v = static_cast<uint8_t>((state[i] >> ((3 - b) * 8)) & 0xFFu);
            out[static_cast<size_t>(i * 8 + b * 2)] = kHex[v >> 4];
            out[static_cast<size_t>(i * 8 + b * 2 + 1)] = kHex[v & 0x0Fu];
        }
    }
    return out;
}
#endif

inline std::string Sha256Hex(const std::vector<uint8_t>& bytes) {
    return Sha256Hex(bytes.data(), bytes.size());
}

inline uint64_t Fnv1a64(const uint8_t* data, size_t size) {
    uint64_t hash = 0xCBF29CE484222325ull;
    for (size_t i = 0; i < size; ++i) {
        hash ^= data[i];
        hash *= 0x100000001B3ull;
    }
    return hash;
}

inline std::string FnvText(uint64_t hash) {
    std::ostringstream out;
    out << std::hex << std::setw(16) << std::setfill('0') << hash;
    return out.str();
}

// The pristine encoder stamps a fresh GUID and wall-clock DATE/TIME/TIMC
// metadata into every packet (docs/UPSTREAM.md quirks 8 and 11). Their value
// bytes are zeroed here so the normalized packet hashes reproduce across runs.
struct MaskRange {
    std::string tag;
    size_t offset = 0;
    size_t length = 0;
};

inline std::vector<MaskRange> MaskVolatileMetadata(std::vector<uint8_t>* sample) {
    static const char* kVolatileTags[] = {"GUID", "DATE", "TIME", "TIMC"};
    std::vector<MaskRange> ranges;
    if (!sample) return ranges;
    const size_t size = sample->size();
    for (const char* tag : kVolatileTags) {
        for (size_t i = 0; i + 8 <= size; ++i) {
            if (std::memcmp(sample->data() + i, tag, 4) != 0) continue;
            uint32_t type_size = 0;
            std::memcpy(&type_size, sample->data() + i + 4, sizeof(type_size));
            const uint32_t payload = type_size & 0x00FFFFFFu;
            if (payload == 0 || payload > 64 || i + 8 + payload > size) continue;
            std::memset(sample->data() + i + 8, 0, payload);
            ranges.push_back({tag, i + 8, payload});
            i += 7 + payload;
        }
    }
    return ranges;
}

inline std::string EscapeJson(const std::string& value) {
    std::ostringstream out;
    for (unsigned char c : value) {
        if (c == '"' || c == '\\') out << '\\' << static_cast<char>(c);
        else if (c < 0x20) out << '?';
        else out << static_cast<char>(c);
    }
    return out.str();
}

// Manifest stage label for a --tier argument. ParseTier accepts only f1 and f2;
// tests/reference_formats/manifest.schema.json must list the same two values.
inline std::string StageLabel(const std::string& tier) {
    return tier == "f2" ? "F2" : "F1";
}

}  // namespace hypercine_format

#endif  // HYPERCINE_FORMAT_CORPUS_COMMON_H
