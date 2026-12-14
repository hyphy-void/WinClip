/*
 * Native Huawei L2HC (Low-Latency High-Definition Codec) Audio Encoder
 * Clean-room implementation in C/C++ without emulation or Android Bionic dependencies.
 *
 * SPDX-License-Identifier: MIT
 */

#ifndef L2HC_NATIVE_H
#define L2HC_NATIVE_H

#include <stdint.h>
#include <stddef.h>

#ifdef __cplusplus
extern "C" {
#endif

#pragma pack(push, 1)
typedef struct {
    uint32_t sample_rate;  /* 44100, 48000, 88200, 96000 */
    int16_t  bps;          /* 16, 24, 32 */
    int16_t  channels;     /* 1 (mono), 2 (stereo) */
    int16_t  frame_samples;/* 480 (10ms @ 48kHz), 960 (10ms @ 96kHz) */
    int16_t  bitrate_kbps; /* 320, 480, 640, 960 */
} L2hcEncParam;
#pragma pack(pop)

typedef struct {
    const uint8_t *in_buffer;
    uint32_t       in_bytes;
    uint32_t       reserved;
    uint8_t       *out_buffer;
    uint32_t       out_bytes;
} L2hcEncIo;

/* Standard L2HC C ABI exports (matches libl2hc.so) */
int AudioL2hcEncGetSize(uint32_t *size);
int AudioL2hcEncInit(void **encoder, void *buffer, uint32_t size);
int AudioL2hcEncSetParam(void *encoder, const L2hcEncParam *param);
int AudioL2hcEncApply(void *encoder, L2hcEncIo *io);

/* High-level direct API */
typedef void* l2hc_native_t;

l2hc_native_t l2hc_native_create(void);
int l2hc_native_set_param(l2hc_native_t enc, const L2hcEncParam *param);
/* V2 Bluetooth stereo, 96 kHz, 24 bit, 960 samples per channel. */
int l2hc_native_set_v2_96k(l2hc_native_t enc, const L2hcEncParam *param);
/* One interleaved little-endian PCM frame. out_bytes is output only.
 * Allocate at least L2HC_MAX_FRAME_BYTES bytes for out_frame. */
#define L2HC_MAX_FRAME_BYTES 1320
int l2hc_native_encode(l2hc_native_t enc, const uint8_t *in_pcm, uint32_t in_bytes,
                      uint8_t *out_frame, uint32_t *out_bytes);
void l2hc_native_destroy(l2hc_native_t enc);

#ifdef __cplusplus
}
#endif

#endif /* L2HC_NATIVE_H */
