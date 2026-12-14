// KMDF function driver for a selected BTHENUM Audio Sink PDO.
// One exclusive client, two independent AVDTP channels. No raw HCI access.
#include "requests.h"
#include <initguid.h>
#include <bthguid.h>

DEFINE_GUID(GUID_L2HC,0xf71e4674,0x837e,0x440c,0x86,0x78,0x77,0x71,0xab,0x17,0x87,0xb3);
WDF_DECLARE_CONTEXT_TYPE_WITH_NAME(DEVICE, Context)
typedef struct { BOOLEAN cleaned; } CLIENT;
WDF_DECLARE_CONTEXT_TYPE_WITH_NAME(CLIENT, Client)

DRIVER_INITIALIZE DriverEntry;
EVT_WDF_DRIVER_DEVICE_ADD AddDevice;
EVT_WDF_DEVICE_PREPARE_HARDWARE Prepare;
EVT_WDF_DEVICE_RELEASE_HARDWARE Release;
EVT_WDF_DEVICE_D0_EXIT ExitD0;
EVT_WDF_DEVICE_D0_ENTRY EnterD0;
EVT_WDF_FILE_CLEANUP Cleanup;
EVT_WDF_IO_QUEUE_IO_DEVICE_CONTROL Control;

// Called at PASSIVE_LEVEL. The target owns the BRB until synchronous completion.
static NTSTATUS Submit(DEVICE *d, PBRB b)
{
    WDF_MEMORY_DESCRIPTOR mem;
    WDF_REQUEST_SEND_OPTIONS opts;
    WDF_MEMORY_DESCRIPTOR_INIT_BUFFER(&mem, b, b->BrbHeader.Length);
    WDF_REQUEST_SEND_OPTIONS_INIT(&opts, WDF_REQUEST_SEND_OPTION_TIMEOUT);
    WDF_REQUEST_SEND_OPTIONS_SET_TIMEOUT(&opts, WDF_REL_TIMEOUT_IN_SEC(10));
    return WdfIoTargetSendInternalIoctlOthersSynchronously(
        d->lower, NULL, IOCTL_INTERNAL_BTH_SUBMIT_BRB, &mem, NULL, NULL, &opts, NULL);
}

static void Shutdown(DEVICE *d, CLIENT *client)
{
    KeEnterCriticalRegion();
    ExAcquirePushLockExclusive(&d->lock);
    if (client) client->cleaned = TRUE;
    CloseLinks(d, client == NULL);
    ExReleasePushLockExclusive(&d->lock);
    KeLeaveCriticalRegion();
}

void Cleanup(WDFFILEOBJECT f)
{
    Shutdown(Context(WdfFileObjectGetDevice(f)), Client(f));
}

NTSTATUS EnterD0(WDFDEVICE dev, WDF_POWER_DEVICE_STATE previous)
{
    UNREFERENCED_PARAMETER(previous);
    DEVICE *d = Context(dev);
    KeEnterCriticalRegion();
    ExAcquirePushLockExclusive(&d->lock);
    d->active = TRUE;
    ExReleasePushLockExclusive(&d->lock);
    KeLeaveCriticalRegion();
    return STATUS_SUCCESS;
}

NTSTATUS ExitD0(WDFDEVICE dev, WDF_POWER_DEVICE_STATE next)
{
    UNREFERENCED_PARAMETER(next);
    Shutdown(Context(dev), NULL);
    return STATUS_SUCCESS;
}

NTSTATUS Prepare(WDFDEVICE dev, WDFCMRESLIST raw, WDFCMRESLIST translated)
{
    DEVICE *d = Context(dev);
    BTH_DEVICE_INFO remote = {0};
    WDF_MEMORY_DESCRIPTOR desc;
    NTSTATUS status;
    UNREFERENCED_PARAMETER(raw);
    UNREFERENCED_PARAMETER(translated);
    d->lower = WdfDeviceGetIoTarget(dev);
    WDF_MEMORY_DESCRIPTOR_INIT_BUFFER(&desc, &remote, sizeof(remote));
    status = WdfIoTargetSendInternalIoctlSynchronously(d->lower, NULL,
        IOCTL_INTERNAL_BTHENUM_GET_DEVINFO, NULL, &desc, NULL, NULL);
    if (!NT_SUCCESS(status)) return status;
    if (!remote.address) return STATUS_DEVICE_NOT_CONNECTED;
    d->address = remote.address;
    return WdfFdoQueryForInterface(dev, &GUID_BTHDDI_PROFILE_DRIVER_INTERFACE,
        &d->api.Interface, sizeof(d->api), BTHDDI_PROFILE_DRIVER_INTERFACE_VERSION_FOR_QI, NULL);
}

NTSTATUS Release(WDFDEVICE dev, WDFCMRESLIST translated)
{
    DEVICE *d = Context(dev);
    UNREFERENCED_PARAMETER(translated);
    if (d->api.Interface.InterfaceDereference)
        d->api.Interface.InterfaceDereference(d->api.Interface.Context);
    RtlZeroMemory(&d->api, sizeof(d->api));
    return STATUS_SUCCESS;
}

void Control(WDFQUEUE q, WDFREQUEST req, size_t cap, size_t n, ULONG op)
{
    DEVICE *d = Context(WdfIoQueueGetDevice(q));
    WDFFILEOBJECT file = WdfRequestGetFileObject(req);
    BOOLEAN exclusive = op == OPEN || op == CLOSE;
    UCHAR *in = NULL, *out = NULL;
    ULONG_PTR used = 0;
    NTSTATUS status = STATUS_SUCCESS;
    if (n) status = WdfRequestRetrieveInputBuffer(req, n, (PVOID*)&in, NULL);
    if (NT_SUCCESS(status) && cap)
        status = WdfRequestRetrieveOutputBuffer(req, cap, (PVOID*)&out, NULL);
    if (NT_SUCCESS(status)) {
        KeEnterCriticalRegion();
        if (exclusive) ExAcquirePushLockExclusive(&d->lock);
        else ExAcquirePushLockShared(&d->lock);
        // A request presented before IRP_MJ_CLEANUP can still be waiting
        // for this lock. It must never reopen a channel after cleanup.
        if (!file || Client(file)->cleaned) status = STATUS_FILE_CLOSED;
        else status = Execute(d, op, in, n, out, cap, &used);
        if (exclusive) ExReleasePushLockExclusive(&d->lock);
        else ExReleasePushLockShared(&d->lock);
        KeLeaveCriticalRegion();
    }
    WdfRequestCompleteWithInformation(req, status, used);
}

NTSTATUS AddDevice(WDFDRIVER driver, PWDFDEVICE_INIT init)
{
    WDFDEVICE dev;
    WDF_OBJECT_ATTRIBUTES attrs;
    WDF_PNPPOWER_EVENT_CALLBACKS pnp;
    WDF_FILEOBJECT_CONFIG files;
    WDF_IO_QUEUE_CONFIG queue;
    NTSTATUS status;
    UNREFERENCED_PARAMETER(driver);
    WdfDeviceInitSetDeviceType(init, FILE_DEVICE_UNKNOWN);
    WdfDeviceInitSetExclusive(init, TRUE);
    WDF_FILEOBJECT_CONFIG_INIT(&files, WDF_NO_EVENT_CALLBACK, WDF_NO_EVENT_CALLBACK, Cleanup);
    WDF_OBJECT_ATTRIBUTES_INIT_CONTEXT_TYPE(&attrs, CLIENT);
    WdfDeviceInitSetFileObjectConfig(init, &files, &attrs);
    WDF_PNPPOWER_EVENT_CALLBACKS_INIT(&pnp);
    pnp.EvtDevicePrepareHardware = Prepare;
    pnp.EvtDeviceReleaseHardware = Release;
    pnp.EvtDeviceD0Entry = EnterD0;
    pnp.EvtDeviceD0Exit = ExitD0;
    WdfDeviceInitSetPnpPowerEventCallbacks(init, &pnp);
    WDF_OBJECT_ATTRIBUTES_INIT_CONTEXT_TYPE(&attrs, DEVICE);
    attrs.ExecutionLevel = WdfExecutionLevelPassive;
    status = WdfDeviceCreate(&init, &attrs, &dev);
    if (!NT_SUCCESS(status)) return status;
    ExInitializePushLock(&Context(dev)->lock);
    status = WdfDeviceCreateDeviceInterface(dev, &GUID_L2HC, NULL);
    if (!NT_SUCCESS(status)) return status;
    WDF_IO_QUEUE_CONFIG_INIT_DEFAULT_QUEUE(&queue, WdfIoQueueDispatchParallel);
    queue.Settings.Parallel.NumberOfPresentedRequests = 4;
    queue.EvtIoDeviceControl = Control;
    return WdfIoQueueCreate(dev, &queue, WDF_NO_OBJECT_ATTRIBUTES, WDF_NO_HANDLE);
}

NTSTATUS DriverEntry(PDRIVER_OBJECT driver, PUNICODE_STRING path)
{
    WDF_DRIVER_CONFIG config;
    WDF_DRIVER_CONFIG_INIT(&config, AddDevice);
    return WdfDriverCreate(driver, path, WDF_NO_OBJECT_ATTRIBUTES, &config, WDF_NO_HANDLE);
}
