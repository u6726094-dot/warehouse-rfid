// Parser and command builder for M100 / QM100 based UHF modules (YRM100 etc.)
// Frame: BB | type | cmd | len_hi len_lo | payload | checksum | 7E
// Checksum = low byte of the sum of type..last payload byte.
// Plain C++ (no Arduino) so it can be tested on a PC.
#pragma once
#include <stdint.h>
#include <stddef.h>
#include <string.h>

struct TagRead { char epc[63]; int8_t rssi; };

class Yrm100Parser {
 public:
  // Feed one byte. Returns true when a tag notice has been decoded into `out`.
  bool feed(uint8_t b, TagRead &out) {
    if (n_ == 0 && b != 0xBB) return false;
    buf_[n_++] = b;
    if (n_ < 5) return false;
    size_t len = (size_t(buf_[3]) << 8) | buf_[4];
    if (len + 7 > sizeof(buf_)) { n_ = 0; return false; }
    if (n_ < len + 7) return false;
    n_ = 0;
    uint8_t sum = 0;
    for (size_t i = 1; i < len + 5; i++) sum += buf_[i];
    if (buf_[len + 6] != 0x7E || sum != buf_[len + 5]) return false;
    // Tag notice: type 02, cmd 22, payload = RSSI, PC(2), EPC(n), CRC(2)
    if (buf_[1] != 0x02 || buf_[2] != 0x22 || len < 7) return false;
    size_t epcLen = len - 5;
    if (epcLen * 2 >= sizeof(out.epc)) return false;
    static const char *hex = "0123456789ABCDEF";
    out.rssi = int8_t(buf_[5]);
    for (size_t i = 0; i < epcLen; i++) {
      out.epc[2 * i] = hex[buf_[8 + i] >> 4];
      out.epc[2 * i + 1] = hex[buf_[8 + i] & 15];
    }
    out.epc[2 * epcLen] = 0;
    return true;
  }

 private:
  uint8_t buf_[96];
  size_t n_ = 0;
};

// Writes a command frame into `out` (needs len + 7 bytes); returns its size.
inline size_t yrmFrame(uint8_t cmd, const uint8_t *payload, size_t len, uint8_t *out) {
  out[0] = 0xBB; out[1] = 0x00; out[2] = cmd;
  out[3] = uint8_t(len >> 8); out[4] = uint8_t(len);
  if (len) memcpy(out + 5, payload, len);
  uint8_t sum = 0;
  for (size_t i = 1; i < len + 5; i++) sum += out[i];
  out[len + 5] = sum; out[len + 6] = 0x7E;
  return len + 7;
}

// Beep gap for "radar" mode: stronger signal = shorter gap.
inline int beepGapMs(float rssi) {
  const float FAR = -75, NEAR = -40;
  float k = (rssi - FAR) / (NEAR - FAR);
  k = k < 0 ? 0 : (k > 1 ? 1 : k);
  return int(800 - k * 740);
}
