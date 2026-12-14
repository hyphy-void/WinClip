#define _CRT_SECURE_NO_WARNINGS
#include "l2hc_native.h"
#include <stdio.h>
#include <string.h>
#ifdef _WIN32
#include <wchar.h>
typedef wchar_t path_char;
#define ENTRY wmain
#define OPEN _wfopen
#define REMOVE _wremove
#define MATCH(a,b) (wcscmp(a,L##b) == 0)
#define MODE(s) L##s
#else
typedef char path_char;
#define ENTRY main
#define OPEN fopen
#define REMOVE remove
#define MATCH(a,b) (strcmp(a,b) == 0)
#define MODE(s) s
#endif

static unsigned le16(const uint8_t *p) {
    return p[0] | (p[1] << 8);
}

static uint32_t le32(const uint8_t *p) {
    return le16(p) | ((uint32_t)le16(p + 2) << 16);
}

static int skip(FILE *in, uint32_t count) {
    while (count) {
        long step = count > 0x40000000u ? 0x40000000L : (long)count;
        if (fseek(in, step, SEEK_CUR)) return 0;
        count -= step;
    }
    return 1;
}

/* Stop at the first data chunk. Never interpret trailing metadata as PCM. */
static const char *read_header(FILE *in, L2hcEncParam *p, uint32_t *bytes) {
    uint8_t h[40];
    unsigned align = 0;
    if (fread(h, 1, 12, in) != 12 || memcmp(h, "RIFF", 4) ||
        memcmp(h + 8, "WAVE", 4) || le32(h + 4) < 4)
        return "Expected a RIFF/WAVE file";
    uint32_t left = le32(h + 4) - 4;
    while (left >= 8 && fread(h, 1, 8, in) == 8) {
        uint32_t size = le32(h + 4);
        left -= 8;
        if (size > left) return "Chunk exceeds RIFF size";
        if (!memcmp(h, "data", 4)) {
            if (!align || !size || size % align) return "Missing format or invalid PCM length";
            *bytes = size;
            return NULL;
        }
        uint32_t used = 0;
        if (!memcmp(h, "fmt ", 4)) {
            used = size < sizeof h ? size : sizeof h;
            if (align || size < 16 || fread(h, 1, used, in) != used)
                return "Invalid fmt chunk";
            unsigned tag = le16(h), channels = le16(h + 2), bits = le16(h + 14);
            if (tag == 0xfffe) {
                static const uint8_t pcm_guid[] = {1,0,0,0,0,0,16,0,128,0,0,170,0,56,155,113};
                if (size < 40 || le16(h + 16) < 22 || le16(h + 16) > size - 18 ||
                    memcmp(h + 24, pcm_guid, 16) || le16(h + 18) > bits)
                    return "Expected extensible PCM";
            } else if (tag != 1) return "Only integer PCM is supported";
            if ((channels != 1 && channels != 2) || (bits != 16 && bits != 24 && bits != 32))
                return "Expected mono/stereo 16, 24 or 32 bit PCM";
            p->sample_rate = le32(h + 4);
            if (p->sample_rate != 44100 && p->sample_rate != 48000 &&
                p->sample_rate != 88200 && p->sample_rate != 96000)
                return "Expected 44100, 48000, 88200 or 96000 Hz";
            align = channels * bits / 8;
            if (align != le16(h + 12) || le32(h + 8) != p->sample_rate * align)
                return "Invalid PCM block alignment or byte rate";
            p->channels = (int16_t)channels;
            p->bps = (int16_t)bits;
            p->frame_samples = p->sample_rate > 48000 ? 960 : 480;
        }
        if ((size & 1) && size == left) return "Missing chunk padding";
        size += size & 1;
        if (!skip(in, size - used)) return "Cannot skip WAV chunk";
        left -= size;
    }
    return "Missing WAV data";
}

static const char *encode(FILE *in, FILE *out, l2hc_native_t enc,
                          const L2hcEncParam *p, uint32_t left) {
    uint8_t pcm[960 * 2 * 4], frame[L2HC_MAX_FRAME_BYTES];
    uint32_t size = p->frame_samples * p->channels * (p->bps / 8);
    while (left) {
        uint32_t n = left < size ? left : size;
        if (fread(pcm, 1, n, in) != n) return "Truncated PCM data";
        memset(pcm + n, 0, size - n);
        uint32_t len = 0;
        if (l2hc_native_encode(enc, pcm, size, frame, &len)) return "Encoding failed";
        if (fwrite(frame, 1, len, out) != len) return "Cannot write output";
        left -= n;
    }
    return NULL;
}

int ENTRY(int argc, path_char **argv) {
    L2hcEncParam p = {0};
    p.bitrate_kbps = 320;
    int help = argc == 2 && (MATCH(argv[1], "--help") || MATCH(argv[1], "-h"));
    if (argc == 5 && (MATCH(argv[1], "-b") || MATCH(argv[1], "--bitrate"))) {
        if (MATCH(argv[2], "480")) p.bitrate_kbps = 480;
        else if (MATCH(argv[2], "640")) p.bitrate_kbps = 640;
        else if (MATCH(argv[2], "960")) p.bitrate_kbps = 960;
        else if (!MATCH(argv[2], "320")) {
            fputs("Invalid bitrate. Choose 320, 480, 640 or 960 kbps.\n", stderr);
            return 2;
        }
        argv += 2;
        argc -= 2;
    }
    if (argc != 3) {
        fputs("Usage: l2hc-enc [-b 320|480|640|960] input.wav output.l2hc\n"
              "Default: 320 kbps. Raw frames, zero-padded tail. Output must be new.\n",
              help ? stdout : stderr);
        return help ? 0 : 2;
    }
    FILE *in = OPEN(argv[1], MODE("rb"));
    if (!in) { perror("Cannot open WAV"); return 1; }
    uint32_t bytes = 0;
    const char *error = read_header(in, &p, &bytes);
    l2hc_native_t enc = error ? NULL : l2hc_native_create();
    if (!error && (!enc || l2hc_native_set_param(enc, &p))) error = "Encoder setup failed";
    if (!error) {
        FILE *out = OPEN(argv[2], MODE("wbx"));
        if (!out) error = "Cannot create output (check path or existing file)";
        else {
            error = encode(in, out, enc, &p, bytes);
            if (fclose(out) && !error) error = "Cannot flush output";
            if (error) REMOVE(argv[2]);
        }
    }
    fclose(in);
    l2hc_native_destroy(enc);
    if (error) { fprintf(stderr, "%s\n", error); return 1; }
    unsigned samples = bytes / (p.channels * (p.bps / 8));
    printf("%u Hz, %d-bit, %d ch, %d kbps, %u frames, %u padded samples/channel\n",
           p.sample_rate, p.bps, p.channels, p.bitrate_kbps,
           (samples + p.frame_samples - 1) / p.frame_samples,
           (p.frame_samples - samples % p.frame_samples) % p.frame_samples);
    return 0;
}
