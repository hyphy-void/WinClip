/* Build on Linux against the unmodified upstream library. Input filenames
 * specify the format so the reference never uses the Windows WAV reader. */
#include "l2hc_native.h"
#include <stdio.h>
#include <string.h>

int main(int argc, char **argv) {
    unsigned rate, bits, channels, kbps;
    if (argc != 2 || sscanf(argv[1], "%u-%u-%u-%u", &rate, &bits, &channels, &kbps) != 4)
        return 1;
    unsigned samples = rate > 48000 ? 960 : 480;
    L2hcEncParam p = {rate, bits, channels, samples, kbps};
    FILE *f = fopen(argv[1], "rb");
    l2hc_native_t enc = l2hc_native_create();
    if (!f || !enc || l2hc_native_set_param(enc, &p)) return 1;
    uint8_t pcm[7680], out[4096];
    size_t size = samples * channels * (bits / 8), n;
    if (!size || size > sizeof pcm) return 1;
    while ((n = fread(pcm, 1, size, f)) != 0) {
        memset(pcm + n, 0, size - n);
        uint32_t bytes = 0;
        if (l2hc_native_encode(enc, pcm, size, out, &bytes) ||
            fwrite(out, 1, bytes, stdout) != bytes) return 1;
    }
    l2hc_native_destroy(enc);
    return ferror(f) || fclose(f) || fflush(stdout);
}
