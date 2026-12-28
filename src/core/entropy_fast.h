// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#pragma once
#include <cstdint>
#include <cstddef>
#include <stdexcept>
#include <memory>
#include <vector>

namespace hypercine { namespace standalone { namespace detail {
// MSB-first VLC. At entry/exit pending_ is in [0,31]; appending <=32
// unsigned bits needs at most 63 bits. No shift by 64 or signed shift occurs.
// Completed words are emitted in wire order, independently of host endianness.
class EntropyBits {
    std::size_t capacity_;
    uint64_t cache_=0;
    unsigned pending_=0;
public:
    std::vector<uint8_t> bytes;
    EntropyBits(std::size_t capacity,std::size_t reserve) : capacity_(capacity) {
        bytes.reserve(reserve<capacity ? reserve:capacity);
    }
    void Put(uint32_t code,unsigned size) {
        if(size<1 || size>32 || (size<32 && (code>>size)))
            throw std::invalid_argument("invalid VLC codeword");
        const auto count=pending_+size;
        // Check before changing the cache; account for the partial final byte.
        if((count+7)/8>capacity_-bytes.size())
            throw std::length_error("entropy capacity exceeded");
        cache_=(cache_<<size)|code;
        pending_=count;
        if(pending_>=32) {
            pending_-=32;
            const auto word=static_cast<uint32_t>(cache_>>pending_);
            bytes.push_back(static_cast<uint8_t>(word>>24));
            bytes.push_back(static_cast<uint8_t>(word>>16));
            bytes.push_back(static_cast<uint8_t>(word>>8));
            bytes.push_back(static_cast<uint8_t>(word));
        }
    }
    void Finish() {if(pending_)Put(0,32-pending_);}
    // Same MSB-first words as Put, without the per-symbol validity and
    // capacity arithmetic. The caller must pass table codes of 1..32 bits
    // and a buffer sized to the proven 4*(N+1) bound. One compare remains
    // on each emitted word so a broken bound cannot write past the buffer.
    void BeginUnchecked(std::size_t bound) {
        raw_.reset(new std::uint8_t[bound]);
        raw_bound_ = bound;
        filled_ = 0;
        cache_ = 0;
        pending_ = 0;
    }
    void PutUnchecked(uint32_t code, unsigned size) {
        cache_ = (cache_ << size) | code;
        pending_ += size;
        if (pending_ >= 32) {
            pending_ -= 32;
            if (filled_ + 4 > raw_bound_) throw std::length_error("entropy capacity exceeded");
            const auto word = static_cast<uint32_t>(cache_ >> pending_);
            raw_[filled_] = static_cast<uint8_t>(word >> 24);
            raw_[filled_ + 1] = static_cast<uint8_t>(word >> 16);
            raw_[filled_ + 2] = static_cast<uint8_t>(word >> 8);
            raw_[filled_ + 3] = static_cast<uint8_t>(word);
            filled_ += 4;
        }
    }
    void FinishUnchecked() {
        if (pending_) PutUnchecked(0, 32 - pending_);
        bytes.assign(raw_.get(), raw_.get() + filled_);
        raw_.reset();
    }
    // The unchecked pack loop keeps the bit cache in its own locals. These
    // two calls only hand it the buffer and take the finished prefix back.
    std::uint8_t* UncheckedData() const { return raw_.get(); }
    void CommitUnchecked(std::size_t filled) {
        if (filled > raw_bound_) throw std::length_error("entropy capacity exceeded");
        bytes.assign(raw_.get(), raw_.get() + filled);
        raw_.reset();
        cache_ = 0;
        pending_ = 0;
        filled_ = 0;
    }
private:
    std::size_t filled_ = 0;
    std::size_t raw_bound_ = 0;
    std::unique_ptr<std::uint8_t[]> raw_;
};
}}}
