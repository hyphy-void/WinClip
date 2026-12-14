// SysVAD can optionally dump audio to a file. Never include its file writer
// in this driver, even if DoNotCreateDataFiles is changed in the registry.
#include <sysvad.h>
#include "savedata.h"

CSaveData::CSaveData() = default;
CSaveData::~CSaveData() = default;

NTSTATUS CSaveData::SetDeviceObject(PDEVICE_OBJECT) { return STATUS_SUCCESS; }
NTSTATUS CSaveData::Initialize(BOOL) { return STATUS_NOT_SUPPORTED; }
NTSTATUS CSaveData::SetDataFormat(PKSDATAFORMAT) { return STATUS_NOT_SUPPORTED; }
NTSTATUS CSaveData::SetMaxWriteSize(ULONG) { return STATUS_NOT_SUPPORTED; }
void CSaveData::Disable(BOOL) {}
void CSaveData::WaitAllWorkItems() {}
void CSaveData::WriteData(PBYTE, ULONG) {}
