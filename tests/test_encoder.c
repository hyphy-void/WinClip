#include "l2hc_native.h"
#include <string.h>
#undef NDEBUG
#include <assert.h>

_Static_assert(sizeof(L2hcEncParam) == 12, "L2hcEncParam ABI");
_Static_assert(sizeof(void *) != 8 || sizeof(L2hcEncIo) == 32, "x64 IO ABI");

static void test_reference(void) {
    /* FNV-1a for an impulse and the following silent frame, generated with
       unmodified upstream d702e2d and MinGW GCC 16.2 -O2. */
    const uint32_t expected[] = {0xdc4978aa, 0xfb91fe39};
    uint8_t pcm[480 * 2 * 2] = {0};
    uint8_t out[L2HC_MAX_FRAME_BYTES];
    pcm[1] = 64;
    pcm[3] = 192;
    l2hc_native_t enc = l2hc_native_create();
    assert(enc);
    for (int i = 0; i < 2; ++i) {
        uint32_t n = 0, hash = 2166136261u;
        assert(l2hc_native_encode(enc, pcm, sizeof pcm, out, &n) == 0);
        assert(n == 400);
        for (uint32_t j = 0; j < n; ++j) hash = (hash ^ out[j]) * 16777619u;
        assert(hash == expected[i]);
        memset(pcm, 0, sizeof pcm);
    }
    l2hc_native_destroy(enc);
}

int main(void) {
    test_reference();
    const struct {
        L2hcEncParam param;
        uint32_t bytes;
    } cases[] = {
        {{48000, 16, 1, 240, 480}, 300},
        {{48000, 24, 2, 480, 640}, 800},
        {{96000, 32, 2, 960, 960}, 1200},
        {{88200, 24, 2, 960, 960}, 1320},
        {{44100, 16, 2, 480, 320}, 440},
    };
    uint8_t pcm[960 * 2 * 4] = {0};
    uint8_t out[L2HC_MAX_FRAME_BYTES + 8];
    l2hc_native_t enc = l2hc_native_create();
    assert(enc);
    for (size_t i = 0; i < sizeof cases / sizeof cases[0]; ++i) {
        const L2hcEncParam *p = &cases[i].param;
        uint32_t input = p->frame_samples * p->channels * (p->bps / 8);
        uint32_t n = 0;
        memset(out, 0xa5, sizeof out);
        assert(l2hc_native_set_param(enc, p) == 0);
        assert(l2hc_native_encode(enc, pcm, input - 1, out, &n) != 0);
        assert(l2hc_native_encode(enc, pcm, input, out, &n) == 0);
        assert(n == cases[i].bytes);
        for (size_t j = n; j < sizeof out; ++j) assert(out[j] == 0xa5);
    }
    L2hcEncParam invalid = {96000, 24, 2, 961, 960};
    assert(l2hc_native_set_param(enc, &invalid) != 0);
    invalid.frame_samples = 960;
    invalid.channels = 3;
    assert(l2hc_native_set_param(enc, &invalid) != 0);
    assert(l2hc_native_encode(enc, pcm, sizeof pcm, out, NULL) != 0);
    l2hc_native_destroy(enc);
    return 0;
}
