// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// RCA #159 S3 test-only synthetic control probe.
//
// Emits JSONL in the vocabulary of tools/hypercine_decoder_thread_probe.cpp so
// ci/build_rca159_evidence.py can consume it. It needs no private packet:
//
//   rca159_synthetic_probe --encode <packet_out>
//       Encode the deterministic 1920x1080 BGRA gradient once and write the
//       synthetic packet so every measurement process decodes identical bytes.
//
//   rca159_synthetic_probe <calls> <cpu_max> <packet.cfhd>
//       Decode the same synthetic packet <calls> times in this process. Each
//       call receives a fresh copy of the packet bytes, so an in-place
//       bitstream mutation cannot make later calls differ from earlier ones.
//
// Every decode call records affinity_cpus, decoder_threads/worker_threads and
// cpu_max so the arm can be interpreted without knowing how it was launched.
// Only digests and counts are printed; no packet bytes and no paths.
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <chrono>
#include <string>
#include <vector>

#include <sched.h>

#include "CFHDDecoder.h"
#include "CFHDEncoder.h"
#include "CFHDMetadata.h"
#include "CFHDMetadataTags.h"

namespace {

constexpr int kWidth = 1920;
constexpr int kHeight = 1080;
constexpr size_t kMaxPacketBytes = 16u << 20;
constexpr size_t kReadChunkBytes = 64u << 10;

struct Sha256 {
    uint32_t h[8];
    uint64_t len;
    uint8_t buf[64];
    size_t buflen;

    Sha256() { reset(); }

    void reset() {
        static const uint32_t iv[8] = {0x6a09e667, 0xbb67ae85, 0x3c6ef372,
                                       0xa54ff53a, 0x510e527f, 0x9b05688c,
                                       0x1f83d9ab, 0x5be0cd19};
        std::memcpy(h, iv, sizeof(h));
        len = 0;
        buflen = 0;
    }

    static uint32_t rot(uint32_t x, int n) { return (x >> n) | (x << (32 - n)); }

    void block(const uint8_t* p) {
        static const uint32_t k[64] = {
            0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b,
            0x59f111f1, 0x923f82a4, 0xab1c5ed5, 0xd807aa98, 0x12835b01,
            0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7,
            0xc19bf174, 0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc,
            0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da, 0x983e5152,
            0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147,
            0x06ca6351, 0x14292967, 0x27b70a85, 0x2e1b2138, 0x4d2c6dfc,
            0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
            0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819,
            0xd6990624, 0xf40e3585, 0x106aa070, 0x19a4c116, 0x1e376c08,
            0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f,
            0x682e6ff3, 0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208,
            0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2};

        uint32_t w[64];
        for (int i = 0; i < 16; ++i) {
            w[i] = (uint32_t)p[i * 4] << 24 | (uint32_t)p[i * 4 + 1] << 16 |
                   (uint32_t)p[i * 4 + 2] << 8 | p[i * 4 + 3];
        }
        for (int i = 16; i < 64; ++i) {
            uint32_t s0 = rot(w[i - 15], 7) ^ rot(w[i - 15], 18) ^ (w[i - 15] >> 3);
            uint32_t s1 = rot(w[i - 2], 17) ^ rot(w[i - 2], 19) ^ (w[i - 2] >> 10);
            w[i] = w[i - 16] + s0 + w[i - 7] + s1;
        }

        uint32_t a = h[0], b = h[1], c = h[2], d = h[3];
        uint32_t e = h[4], f = h[5], g = h[6], hh = h[7];
        for (int i = 0; i < 64; ++i) {
            uint32_t s1 = rot(e, 6) ^ rot(e, 11) ^ rot(e, 25);
            uint32_t ch = (e & f) ^ ((~e) & g);
            uint32_t t1 = hh + s1 + ch + k[i] + w[i];
            uint32_t s0 = rot(a, 2) ^ rot(a, 13) ^ rot(a, 22);
            uint32_t maj = (a & b) ^ (a & c) ^ (b & c);
            uint32_t t2 = s0 + maj;
            hh = g; g = f; f = e; e = d + t1;
            d = c; c = b; b = a; a = t1 + t2;
        }
        h[0] += a; h[1] += b; h[2] += c; h[3] += d;
        h[4] += e; h[5] += f; h[6] += g; h[7] += hh;
    }

    void update(const void* data, size_t n) {
        const uint8_t* p = static_cast<const uint8_t*>(data);
        len += n;
        while (n) {
            size_t take = 64 - buflen;
            if (take > n) take = n;
            std::memcpy(buf + buflen, p, take);
            buflen += take;
            p += take;
            n -= take;
            if (buflen == 64) { block(buf); buflen = 0; }
        }
    }

    std::string hex() {
        uint64_t bits = len * 8;
        uint8_t pad = 0x80;
        update(&pad, 1);
        uint8_t zero = 0;
        while (buflen != 56) update(&zero, 1);
        uint8_t lb[8];
        for (int i = 0; i < 8; ++i) lb[i] = (uint8_t)(bits >> (56 - 8 * i));
        update(lb, 8);
        char out[65];
        for (int i = 0; i < 8; ++i) std::snprintf(out + i * 8, 9, "%08x", h[i]);
        return std::string(out, 64);
    }
};

std::string sha(const void* data, size_t n) {
    Sha256 s;
    s.update(data, n);
    return s.hex();
}

int process_threads() {
    FILE* f = std::fopen("/proc/self/status", "r");
    if (!f) return -1;
    char line[256];
    int n = -1;
    while (std::fgets(line, sizeof(line), f)) {
        if (std::strncmp(line, "Threads:", 8) == 0) std::sscanf(line + 8, "%d", &n);
    }
    std::fclose(f);
    return n;
}

int affinity_cpus() {
    cpu_set_t set;
    CPU_ZERO(&set);
    if (sched_getaffinity(0, sizeof(set), &set) != 0) return -1;
    return CPU_COUNT(&set);
}

void fill_gradient(std::vector<uint8_t>& img) {
    for (int y = 0; y < kHeight; ++y) {
        for (int x = 0; x < kWidth; ++x) {
            size_t i = (size_t(y) * kWidth + x) * 4;
            img[i + 0] = (uint8_t)((x * 255) / kWidth);
            img[i + 1] = (uint8_t)((y * 255) / kHeight);
            img[i + 2] = (uint8_t)((((x / 2) + (y / 2)) * 255) / (kWidth + kHeight));
            img[i + 3] = 255;
        }
    }
}

// One fixed-size read buffer; refuses a synthetic packet above the bound.
bool read_packet(const char* path, std::vector<uint8_t>& packet) {
    FILE* f = std::fopen(path, "rb");
    if (!f) return false;
    uint8_t buffer[kReadChunkBytes];
    packet.clear();
    while (true) {
        const size_t got = std::fread(buffer, 1, sizeof(buffer), f);
        if (got) {
            if (packet.size() + got > kMaxPacketBytes) {
                std::fclose(f);
                return false;
            }
            packet.insert(packet.end(), buffer, buffer + got);
        }
        if (got < sizeof(buffer)) {
            const bool done = std::ferror(f) == 0;
            std::fclose(f);
            return done && !packet.empty();
        }
    }
}

bool write_packet(const char* path, const std::vector<uint8_t>& packet) {
    FILE* f = std::fopen(path, "wb");
    if (!f) return false;
    const bool ok = std::fwrite(packet.data(), 1, packet.size(), f) == packet.size();
    std::fclose(f);
    return ok;
}

int encode_packet(const char* packet_path) {
    std::vector<uint8_t> image((size_t)kWidth * kHeight * 4);
    fill_gradient(image);
    CFHD_EncoderRef enc = nullptr;
    if (CFHD_OpenEncoder(&enc, nullptr) != CFHD_ERROR_OKAY || !enc) {
        std::fprintf(stderr, "open encoder failed\n");
        return 2;
    }
    if (CFHD_PrepareToEncode(enc, kWidth, kHeight, CFHD_PIXEL_FORMAT_BGRA,
                             CFHD_ENCODED_FORMAT_RGB_444,
                             CFHD_ENCODING_FLAGS_NONE,
                             CFHD_ENCODING_QUALITY_FILMSCAN3) != CFHD_ERROR_OKAY) {
        std::fprintf(stderr, "prepare encode failed\n");
        CFHD_CloseEncoder(enc);
        return 2;
    }
    if (CFHD_EncodeSample(enc, image.data(), kWidth * 4) != CFHD_ERROR_OKAY) {
        std::fprintf(stderr, "encode failed\n");
        CFHD_CloseEncoder(enc);
        return 2;
    }
    void* data = nullptr;
    size_t size = 0;
    if (CFHD_GetSampleData(enc, &data, &size) != CFHD_ERROR_OKAY || !data || !size ||
        size > kMaxPacketBytes) {
        std::fprintf(stderr, "get sample failed\n");
        CFHD_CloseEncoder(enc);
        return 2;
    }
    std::vector<uint8_t> packet((uint8_t*)data, (uint8_t*)data + size);
    CFHD_CloseEncoder(enc);
    if (!write_packet(packet_path, packet)) {
        std::fprintf(stderr, "write packet failed\n");
        return 2;
    }
    std::printf(
        "{\"packet_bytes\":%zu,\"packet_sha256\":\"%s\",\"affinity_cpus\":%d,"
        "\"cpu_max\":0}\n",
        packet.size(), sha(packet.data(), packet.size()).c_str(), affinity_cpus());
    return 0;
}

int decode_packet(int calls, int cpu_max, const char* packet_path) {
    std::vector<uint8_t> packet;
    if (!read_packet(packet_path, packet)) {
        std::fprintf(stderr, "packet read failed\n");
        return 2;
    }
    const std::string packet_sha = sha(packet.data(), packet.size());
    std::printf(
        "{\"packet_bytes\":%zu,\"packet_sha256\":\"%s\",\"affinity_cpus\":%d,"
        "\"cpu_max\":%d}\n",
        packet.size(), packet_sha.c_str(), affinity_cpus(), cpu_max);

    for (int i = 0; i < calls; ++i) {
        const auto t0 = std::chrono::steady_clock::now();

        // Fresh copy per call: the decoder may mutate the bitstream in place.
        std::vector<uint8_t> work(packet);

        CFHD_DecoderRef dec = nullptr;
        CFHD_Error err = CFHD_OpenDecoder(&dec, nullptr);
        if (err != CFHD_ERROR_OKAY || !dec) {
            std::printf("{\"call\":%d,\"status\":\"open_failed\",\"code\":%d}\n",
                        i, int(err));
            continue;
        }

        int w = 0, h = 0;
        CFHD_PixelFormat fmt = CFHD_PIXEL_FORMAT_UNKNOWN;
        err = CFHD_PrepareToDecode(dec, 0, 0, CFHD_PIXEL_FORMAT_BGRA,
                                   CFHD_DECODED_RESOLUTION_FULL,
                                   CFHD_DECODING_FLAGS_NONE, work.data(),
                                   work.size(), &w, &h, &fmt);
        if (err != CFHD_ERROR_OKAY) {
            std::printf("{\"call\":%d,\"status\":\"prepare_failed\",\"code\":%d}\n",
                        i, int(err));
            CFHD_CloseDecoder(dec);
            continue;
        }

        int32_t pitch = 0;
        CFHD_GetImagePitch(w, fmt, &pitch);
        if (pitch <= 0) pitch = w * 4;

        std::vector<uint8_t> out((size_t)pitch * h + 64, 0xCD);

        CFHD_MetadataRef meta = nullptr;
        if (CFHD_OpenMetadata(&meta) == CFHD_ERROR_OKAY && meta) {
            CFHD_InitSampleMetadata(meta, METADATATYPE_ORIGINAL, work.data(),
                                    (uint32_t)work.size());
            unsigned int path = PROCESSING_ALL_ON;
            CFHD_SetActiveMetadata(dec, meta, TAG_PROCESS_PATH, METADATATYPE_UINT32,
                                   &path, sizeof(path));
            if (cpu_max > 0) {
                uint32_t limit = (uint32_t)cpu_max;
                CFHD_SetActiveMetadata(dec, meta, TAG_CPU_MAX, METADATATYPE_HIDDEN,
                                       &limit, sizeof(limit));
            }
        }

        err = CFHD_DecodeSample(dec, work.data(), work.size(), out.data(), pitch);
        if (meta) CFHD_CloseMetadata(meta);

        const int threads = process_threads();
        CFHD_CloseDecoder(dec);

        const auto t1 = std::chrono::steady_clock::now();
        const double ms = std::chrono::duration<double, std::milli>(t1 - t0).count();

        std::printf(
            "{\"call\":%d,\"status\":\"%s\",\"code\":%d,\"width\":%d,\"height\":%d,"
            "\"pitch\":%d,\"frame_sha256\":\"%s\",\"elapsed_ms\":%.3f,"
            "\"decoder_threads\":%d,\"worker_threads\":%d,\"affinity_cpus\":%d,"
            "\"cpu_max\":%d,\"oversubscribed\":%s}\n",
            i, err == CFHD_ERROR_OKAY ? "ok" : "decode_failed", int(err), w, h, pitch,
            sha(out.data(), out.size()).c_str(), ms, threads, threads - 1, affinity_cpus(),
            cpu_max, (threads - 1) > affinity_cpus() ? "true" : "false");
        std::fflush(stdout);
    }
    return 0;
}

}  // namespace

int main(int argc, char** argv) {
    if (argc == 3 && std::strcmp(argv[1], "--encode") == 0) {
        return encode_packet(argv[2]);
    }
    if (argc == 4) {
        const int calls = std::atoi(argv[1]);
        const int cpu_max = std::atoi(argv[2]);
        if (calls <= 0 || calls > 1000) {
            std::fprintf(stderr, "invalid call count\n");
            return 2;
        }
        return decode_packet(calls, cpu_max, argv[3]);
    }
    std::fprintf(stderr,
                 "usage: rca159_synthetic_probe --encode <packet_out>\n"
                 "       rca159_synthetic_probe <calls> <cpu_max> <packet.cfhd>\n");
    return 2;
}
