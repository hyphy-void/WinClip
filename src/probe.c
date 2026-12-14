/* AVDTP capabilities only. Never interpret SetConfiguration as an offer. */
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include "probe.h"

static unsigned le(const uint8_t *p) { return p[0] | (p[1] << 8); }

static void values(const char *label, unsigned mask, const int *v, unsigned count) {
    printf("  %s [0x%X]:", label, mask);
    int found = 0;
    for (unsigned i = 0; i < count; ++i) {
        if ((mask & (1u << i)) && v[i]) { printf(" %d", v[i]); found = 1; }
    }
    puts(found ? "" : " unknown");
}

static int codec(const uint8_t *v, size_t n) {
    printf("  Media codec:");
    for (size_t i = 0; i < n; ++i) printf(" %02X", v[i]);
    puts("");
    if (n < 2 || v[0] != 0) return 0;
    if (v[1] != 255) {
        printf("  Audio type 0x%02X %s\n", v[1],
               v[1] == 0 ? "SBC" : v[1] == 2 ? "AAC" : "");
        if (v[1] == 0 && n == 6) {
            static const int hz[] = {48000,44100,32000,16000};
            values("Hz", v[2] >> 4, hz, 4);
            printf("  SBC bitpool: %u..%u\n",v[4],v[5]);
        } else if (v[1] == 2 && n == 8) {
            static const int hz[] = {96000,88200,64000,48000,44100,32000,
                                     24000,22050,16000,12000,11025,8000};
            values("Hz", (v[3] << 4) | (v[4] >> 4), hz, 12);
            unsigned bps = ((v[5] & 127) << 16) | (v[6] << 8) | v[7];
            printf("  AAC bitrate field: %u bps, VBR: %s\n",bps,v[5] & 128 ? "yes":"no");
        }
        return 0;
    }
    if (n < 8) return 0;
    unsigned vendor = le(v + 2) | ((unsigned)le(v + 4) << 16);
    unsigned id = le(v + 6);
    printf("  Vendor ID 0x%08X, Codec ID 0x%04X\n", vendor, id);
    if (vendor != 0x027d) return 0;
    if (id == 0x4c37 && n >= 12) {
        static const int rates[] = {32000,44100,48000,88200,96000};
        static const int kbps[] = {0,0,0,0,96,144,192,256,320,528,640,960};
        puts("  L2HC 2.0 (inferred from Codec ID, FreeClip 2 layout)");
        printf("  Bit depth code 0x%02X (%s)\n", v[8], v[8] == 2 ? "24 bit" : "unknown");
        values("Hz", v[9], rates, 5);
        values("kbps", v[10]*256u + v[11], kbps, 12);
        return 1;
    }
    if ((id == 0x4c35 || id == 0x3500) && n >= 12) {
        static const int rates[] = {0,0,44100,48000,88200,96000};
        static const int kbps[] = {0,0,320,0,640,960};
        static const int bits[] = {0,0,0,16,24,32};
        puts("  L2HC (version unknown; tentative Linux specification mapping)");
        values("bits", v[8], bits, 6);
        values("Hz", v[9], rates, 6);
        values("kbps (partial)", v[10], kbps, 6);
        return 1;
    }
    puts("  Huawei, unverified codec layout");
    return 0;
}

int capabilities(const uint8_t *p, size_t n) {
    const uint8_t *media = NULL;
    size_t len = 0;
    while (n) {
        if (n < 2 || p[1] > n - 2) return -1;
        if (*p == 7) {
            if (media || p[1] < 2) return -1;
            media = p + 2;
            len = p[1];
        }
        size_t size = 2 + p[1];
        p += size;
        n -= size;
    }
    return media ? codec(media, len) : -1;
}

static void avdtp(Probe *s, int rx, unsigned cid, const uint8_t *p, size_t n) {
    if (n < 2 || (p[0] & 12)) return; /* single signalling packet */
    unsigned t = p[0] >> 4, cmd = p[1];
    if (cmd != 1 && cmd != 2 && cmd != 12) return;
    if (!rx && !(p[0] & 3) && ((cmd == 1 && n == 2) ||
        (cmd != 1 && n == 3 && !(p[2] & 3) && p[2]))) {
        s->requests[t] = cmd;
        s->seids[t] = cmd == 1 ? 0 : p[2] >> 2;
        s->out_cid[t] = cid;
        return;
    }
    if (!rx || (p[0] & 3) != 2 || s->requests[t] != cmd) return;
    s->requests[t] = 0;
    p += 2;
    n -= 2;
    if (cmd == 1) {
        if (!n || n % 2) return;
        s->sink_mask = 0;
        s->local = cid;
        s->remote = s->out_cid[t];
        printf("AVDTP Discover, audio sink SEIDs:");
        for (; n; p += 2, n -= 2) {
            if ((p[1] & 0xf8) == 8 && (p[0] >> 2)) {
                unsigned seid = p[0] >> 2;
                s->sink_mask |= UINT64_C(1) << seid;
                printf(" %u", seid);
            }
        }
        puts("");
        return;
    }
    unsigned seid = s->seids[t];
    if (s->local && (cid != s->local || s->remote != s->out_cid[t] ||
        !(s->sink_mask & (UINT64_C(1) << seid)))) return;
    printf("AVDTP %s, SEID %u (%s)\n", cmd == 2 ? "GetCapabilities" :
           "GetAllCapabilities", seid, s->local ? "audio sink" : "role unverified");
    int match = capabilities(p,n);
    if (match >= 0) s->offers++;
    if (match > 0) s->matches++;
}

/* Observe only service discovery and echo headers. Do not send responses. */
static void handshake(Probe *s, int rx, unsigned cid, const uint8_t *p, size_t n) {
    if (cid == 1 && n >= 7 && le(p + 2) == n - 4 &&
        (p[0] == 8 || p[0] == 9) && (p[4] == 0x3f || p[4] == 0xf3)) {
        printf("  %s L2CAP Echo %s, Huawei-like header %02X %02X %02X\n",
               rx ? "RX" : "TX",p[0] == 8 ? "request" : "response",p[4],p[5],p[6]);
    }
    if (cid < 64 || n < 5 || p[3]*256u + p[4] != n - 5) return;
    if (rx && n >= 10 && p[0] == 6 && p[5] == 0x35 && p[6] == 3 &&
        p[7] == 0x19 && p[8] == 0xfe && p[9] == 0x35) {
        s->sdp = 65536u + le(p + 1);
        puts("  RX SDP ServiceSearchAttributeRequest UUID 0xFE35");
    } else if (!rx && p[0] == 7 && n >= 10 && s->sdp == 65536u + le(p + 1)) {
        s->sdp = 0;
        printf("  TX SDP 0xFE35 attribute list bytes: %u%s\n",
               p[5]*256u + p[6],p[5] == 0 && p[6] == 2 && p[7] == 0x35 && !p[8] ?
               " (empty sequence)" : "");
    }
}

void packet(Probe *s, unsigned type, const uint8_t *p, size_t n) {
    if (type == 2 && n >= 5) {
        unsigned handle = le(p + 3) & 4095;
        if (p[0] == 3 && n >= 13 && p[2] == 0 && p[11] == 1 &&
            !memcmp(p + 5, s->address, 6)) {
            s->handle = handle;
            s->active = 1;
            s->local = s->remote = s->sdp = 0;
            memset(s->requests, 0, sizeof s->requests);
            memset(s->frag, 0, sizeof s->frag);
            puts("Target BR/EDR link connected.");
        } else if ((p[0] == 5 || p[0] == 3) && !p[2] && s->handle == handle)
            s->active = 0;
        return;
    }
    if (!s->active || (type != 3 && type != 4) || n < 4 ||
        (le(p) & 4095) != s->handle) return;
    int rx = type == 3;
    Fragment *f = &s->frag[rx];
    if ((p[1] & 0x30) != 0x10) f->used = 0;
    if (le(p + 2) != n - 4 || n - 4 > sizeof f->data - f->used) {
        f->used = 0;
        return;
    }
    if ((p[1] & 0x30) == 0x10 && !f->used) return;
    memcpy(f->data + f->used, p + 4, n - 4);
    f->used += n - 4;
    if (f->used < 4 || f->used < 4u + le(f->data)) return;
    unsigned cid = le(f->data + 2);
    if (f->used == 4u + le(f->data)) {
        handshake(s,rx,cid,f->data + 4,f->used - 4);
        if (cid >= 64) avdtp(s,rx,cid,f->data + 4,f->used - 4);
    }
    f->used = 0;
}
