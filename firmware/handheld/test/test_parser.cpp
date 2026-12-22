// Run:  g++ -Iinclude test/test_parser.cpp -o /tmp/t && /tmp/t
#include <assert.h>
#include <stdio.h>
#include "yrm100.h"

int main() {
  // notice: RSSI -55, PC 3000, 12-byte EPC, CRC
  uint8_t payload[] = {0xC9, 0x30, 0x00, 0xE2, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0x01, 0x12, 0x34};
  uint8_t f[64];
  size_t n = yrmFrame(0x22, payload, sizeof(payload), f);
  f[1] = 0x02; f[n - 2] += 2;  // notices have type 02
  Yrm100Parser p;
  TagRead t;
  int hits = 0;
  p.feed(0x00, t);  // line noise before the frame
  for (size_t i = 0; i < n; i++) hits += p.feed(f[i], t);
  assert(hits == 1 && t.rssi == -55 && !strcmp(t.epc, "E20000000000000000000001"));
  f[8] ^= 1;  // corrupted frame must be rejected
  for (size_t i = 0; i < n; i++) assert(!p.feed(f[i], t));
  // command frames match the module documentation
  uint8_t c[16];
  yrmFrame(0x22, nullptr, 0, c);
  const uint8_t single[] = {0xBB, 0, 0x22, 0, 0, 0x22, 0x7E};
  assert(!memcmp(c, single, 7));
  const uint8_t pw[] = {0x07, 0xD0};
  yrmFrame(0xB6, pw, 2, c);
  assert(c[7] == 0x8F);
  assert(beepGapMs(-90) == 800 && beepGapMs(-30) == 60 && beepGapMs(-50) < beepGapMs(-65));
  puts("parser tests passed");
}
