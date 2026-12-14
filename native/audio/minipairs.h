#pragma once

#include "speakertopo.h"
#include "speakertoptable.h"

NTSTATUS CreateMiniportWaveRTSYSVAD(_Out_ PUNKNOWN *, _In_ REFCLSID, _In_opt_ PUNKNOWN, _In_ POOL_FLAGS,
                                    _In_ PUNKNOWN, _In_opt_ PVOID, _In_ PENDPOINT_MINIPAIR);
NTSTATUS CreateMiniportTopologySYSVAD(_Out_ PUNKNOWN *, _In_ REFCLSID, _In_opt_ PUNKNOWN,
                                      _In_ POOL_FLAGS, _In_ PUNKNOWN, _In_opt_ PVOID,
                                      _In_ PENDPOINT_MINIPAIR);

// One host input and one bridge, no offload or hardware loopback pin.
// This lets the Windows shared audio engine provide the actual render mix.
static KSDATAFORMAT_WAVEFORMATEXTENSIBLE pcm[] = {
    {{sizeof(KSDATAFORMAT_WAVEFORMATEXTENSIBLE), 0, 0, 0, STATICGUIDOF(KSDATAFORMAT_TYPE_AUDIO),
      STATICGUIDOF(KSDATAFORMAT_SUBTYPE_PCM), STATICGUIDOF(KSDATAFORMAT_SPECIFIER_WAVEFORMATEX)},
     {{WAVE_FORMAT_EXTENSIBLE, 2, 96000, 768000, 8, 32,
       sizeof(WAVEFORMATEXTENSIBLE) - sizeof(WAVEFORMATEX)},
      24,
      KSAUDIO_SPEAKER_STEREO,
      STATICGUIDOF(KSDATAFORMAT_SUBTYPE_PCM)}}};

static MODE_AND_DEFAULT_FORMAT modes[] = {
    {STATIC_AUDIO_SIGNALPROCESSINGMODE_DEFAULT, &pcm[0].DataFormat},
    {STATIC_AUDIO_SIGNALPROCESSINGMODE_RAW, &pcm[0].DataFormat}};
static PIN_DEVICE_FORMATS_AND_MODES formats[] = {
    {SystemRenderPin, pcm, ARRAYSIZE(pcm), modes, ARRAYSIZE(modes)},
    {BridgePin, nullptr, 0, nullptr, 0}};
static KSDATARANGE_AUDIO streamRange = {
    {sizeof(KSDATARANGE_AUDIO), KSDATARANGE_ATTRIBUTES, 0, 0, STATICGUIDOF(KSDATAFORMAT_TYPE_AUDIO),
     STATICGUIDOF(KSDATAFORMAT_SUBTYPE_PCM), STATICGUIDOF(KSDATAFORMAT_SPECIFIER_WAVEFORMATEX)},
    2,
    24,
    32,
    96000,
    96000};
static PKSDATARANGE streamRanges[] = {PKSDATARANGE(&streamRange),
                                      PKSDATARANGE(&PinDataRangeAttributeList)};
static PCPIN_DESCRIPTOR pins[] = {
    {1,
     1,
     0,
     nullptr,
     {0, nullptr, 0, nullptr, ARRAYSIZE(streamRanges), streamRanges, KSPIN_DATAFLOW_IN,
      KSPIN_COMMUNICATION_SINK, &KSCATEGORY_AUDIO, nullptr, 0}},
    {0,
     0,
     0,
     nullptr,
     {0, nullptr, 0, nullptr, ARRAYSIZE(SpeakerTopoPinDataRangePointersBridge),
      SpeakerTopoPinDataRangePointersBridge, KSPIN_DATAFLOW_OUT, KSPIN_COMMUNICATION_NONE,
      &KSCATEGORY_AUDIO, nullptr, 0}}};
static PCNODE_DESCRIPTOR nodes[] = {{0, nullptr, &KSNODETYPE_DAC, nullptr}};
static PCCONNECTION_DESCRIPTOR connections[] = {
    {PCFILTER_NODE, KSPIN_WAVE_RENDER3_SINK_SYSTEM, 0, 1},
    {0, 0, PCFILTER_NODE, KSPIN_WAVE_RENDER3_SOURCE}};
static PCPROPERTY_ITEM properties[] = {
    {&KSPROPSETID_Pin, KSPROPERTY_PIN_PROPOSEDATAFORMAT,
     KSPROPERTY_TYPE_SET | KSPROPERTY_TYPE_BASICSUPPORT, PropertyHandler_WaveFilter},
    {&KSPROPSETID_Pin, KSPROPERTY_PIN_PROPOSEDATAFORMAT2,
     KSPROPERTY_TYPE_GET | KSPROPERTY_TYPE_BASICSUPPORT, PropertyHandler_WaveFilter}};
DEFINE_PCAUTOMATION_TABLE_PROP(automation, properties);
static PCFILTER_DESCRIPTOR wave = {
    0, &automation, sizeof(PCPIN_DESCRIPTOR), ARRAYSIZE(pins), pins, sizeof(PCNODE_DESCRIPTOR),
    ARRAYSIZE(nodes), nodes, ARRAYSIZE(connections), connections, 0, nullptr};
static PHYSICALCONNECTIONTABLE physical[] = {
    {KSPIN_TOPO_WAVEOUT_SOURCE, KSPIN_WAVE_RENDER3_SOURCE, CONNECTIONTYPE_WAVE_OUTPUT}};
static ENDPOINT_MINIPAIR endpoint = {eSpeakerDevice,
                                     L"TopologySpeaker",
                                     nullptr,
                                     CreateMiniportTopologySYSVAD,
                                     &SpeakerTopoMiniportFilterDescriptor,
                                     0,
                                     nullptr,
                                     L"WaveSpeaker",
                                     nullptr,
                                     CreateMiniportWaveRTSYSVAD,
                                     &wave,
                                     0,
                                     nullptr,
                                     2,
                                     formats,
                                     ARRAYSIZE(formats),
                                     physical,
                                     ARRAYSIZE(physical),
                                     ENDPOINT_NO_FLAGS,
                                     nullptr,
                                     0,
                                     nullptr};
static PENDPOINT_MINIPAIR g_RenderEndpoints[] = {&endpoint};
static PENDPOINT_MINIPAIR *const g_CaptureEndpoints = nullptr;
#define g_cRenderEndpoints ARRAYSIZE(g_RenderEndpoints)
#define g_cCaptureEndpoints 0
#define g_MaxMiniports 2
