#pragma once
#include <stdint.h>
#include <stddef.h>
typedef struct { size_t used; uint8_t data[4096]; } Fragment;
typedef struct {
    uint8_t address[6];
    unsigned active, handle, offers, matches, local, remote, sdp;
    uint64_t sink_mask;
    unsigned requests[16], seids[16], out_cid[16];
    Fragment frag[2];
} Probe;
void packet(Probe *, unsigned, const uint8_t *, size_t);
int capabilities(const uint8_t *, size_t);
