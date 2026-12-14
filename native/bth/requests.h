// Shared by the KMDF profile and host-side BRB tests.
#pragma once
#include <ntddk.h>
#include <wdf.h>
#include <bthdef.h>
#include <bthioctl.h>
#include <bthddi.h>
#define OP(n) CTL_CODE(FILE_DEVICE_UNKNOWN, 0x800+(n), METHOD_BUFFERED, FILE_READ_DATA|FILE_WRITE_DATA)
#define PEER OP(0)
#define PING OP(1)
#define OPEN OP(2)
#define SEND OP(3)
#define RECV OP(4)
#define CLOSE OP(5)
#define LIMIT 2048
#define TAG 'CH2L'

typedef struct {
    L2CAP_CHANNEL_HANDLE handle;
    USHORT mtu;
} LINK_STATE;
typedef struct {
    BTH_PROFILE_DRIVER_INTERFACE api;
    BTH_ADDR address;
    WDFIOTARGET lower;
    EX_PUSH_LOCK lock;
    LINK_STATE links[2];
    BOOLEAN active;
} DEVICE;

static NTSTATUS Submit(DEVICE *d, PBRB b);

static NTSTATUS Disconnect(DEVICE *d, LINK_STATE *link)
{
    NTSTATUS status;
    // Cleanup must still work if a new pool allocation would fail. All
    // submissions are synchronous and the caller holds the exclusive lock.
    BRB request;
    if (!link->handle) return STATUS_SUCCESS;
    d->api.BthInitializeBrb(&request, BRB_L2CA_CLOSE_CHANNEL);
    request.BrbL2caCloseChannel.BtAddress = d->address;
    request.BrbL2caCloseChannel.ChannelHandle = link->handle;
    status = Submit(d, &request);
    RtlZeroMemory(link, sizeof(*link));
    return status;
}

static void CloseLinks(DEVICE *d, BOOLEAN powerDown)
{
    if (!d->active) return;
    // Release media before signaling, even when the first close fails.
    Disconnect(d, &d->links[1]);
    Disconnect(d, &d->links[0]);
    if (powerDown) d->active = FALSE;
}

static NTSTATUS Echo(DEVICE *d, UCHAR *input, size_t len, UCHAR *output,
                     size_t capacity, ULONG_PTR *used)
{
    PBRB b;
    NTSTATUS status;
    if (!len || len > MAX_L2CAP_PING_DATA_LENGTH || capacity < MAX_L2CAP_PING_DATA_LENGTH)
        return STATUS_INVALID_BUFFER_SIZE;
    b = d->api.BthAllocateBrb(BRB_L2CA_PING, TAG);
    if (!b) return STATUS_INSUFFICIENT_RESOURCES;
    b->BrbL2caPing.BtAddress = d->address;
    b->BrbL2caPing.PingRequestLength = (UCHAR)len;
    RtlCopyMemory(b->BrbL2caPing.PingRequestData, input, len);
    status = Submit(d, b);
    if (NT_SUCCESS(status)) {
        if (b->BrbL2caPing.PingResponseLength > MAX_L2CAP_PING_DATA_LENGTH)
            status = STATUS_DATA_ERROR;
        else {
            *used = b->BrbL2caPing.PingResponseLength;
            RtlCopyMemory(output, b->BrbL2caPing.PingResponseData, *used);
        }
    }
    d->api.BthFreeBrb(b);
    return status;
}

static NTSTATUS Connect(DEVICE *d, LINK_STATE *link)
{
    PBRB b;
    struct _BRB_L2CA_OPEN_CHANNEL *o;
    NTSTATUS status;
    if (link->handle) return STATUS_DEVICE_BUSY;
    b = d->api.BthAllocateBrb(BRB_L2CA_OPEN_CHANNEL, TAG);
    if (!b) return STATUS_INSUFFICIENT_RESOURCES;
    o = &b->BrbL2caOpenChannel;
    o->BtAddress = d->address;
    o->Psm = 0x19;
    o->ChannelFlags = CF_ROLE_EITHER | CF_LINK_AUTHENTICATED | CF_LINK_ENCRYPTED;
    o->ConfigOut.Flags = CFG_MTU;
    o->ConfigOut.Mtu.Min = L2CAP_MIN_MTU;
    o->ConfigOut.Mtu.Preferred = LIMIT;
    o->ConfigOut.Mtu.Max = LIMIT;
    o->ConfigIn.Flags = CFG_MTU;
    o->ConfigIn.Mtu = o->ConfigOut.Mtu;
    o->IncomingQueueDepth = 16;
    status = Submit(d, b);
    if (NT_SUCCESS(status)) {
        link->handle = o->ChannelHandle;
        link->mtu = o->OutResults.Params.Mtu;
        if (!link->handle || link->mtu < L2CAP_MIN_MTU || link->mtu > LIMIT) {
            d->api.BthFreeBrb(b);
            Disconnect(d, link);
            return STATUS_DEVICE_CONFIGURATION_ERROR;
        }
    }
    d->api.BthFreeBrb(b);
    return status;
}

static NTSTATUS Transfer(DEVICE *d, LINK_STATE *link, BOOLEAN read,
                         UCHAR *buffer, size_t length, ULONG_PTR *used)
{
    PBRB b;
    struct _BRB_L2CA_ACL_TRANSFER *x;
    NTSTATUS status;
    if (!link->handle) return STATUS_CONNECTION_DISCONNECTED;
    if (!length || length > (read ? LIMIT : link->mtu)) return STATUS_INVALID_BUFFER_SIZE;
    b = d->api.BthAllocateBrb(BRB_L2CA_ACL_TRANSFER, TAG);
    if (!b) return STATUS_INSUFFICIENT_RESOURCES;
    x = &b->BrbL2caAclTransfer;
    x->BtAddress = d->address;
    x->ChannelHandle = link->handle;
    x->TransferFlags = read ? ACL_TRANSFER_DIRECTION_IN | ACL_SHORT_TRANSFER_OK | ACL_TRANSFER_TIMEOUT
                            : ACL_TRANSFER_DIRECTION_OUT;
    x->Timeout = read ? 500 : 0;
    x->Buffer = buffer;
    x->BufferSize = (ULONG)length;
    if (read) RtlZeroMemory(buffer, length);
    status = Submit(d, b);
    // STATUS_TIMEOUT is nonnegative. Never return the original capacity as
    // a successful packet when the bus timed out without transferring data.
    if (status == STATUS_TIMEOUT) status = STATUS_IO_TIMEOUT;
    if (NT_SUCCESS(status) && read) {
        if (x->BufferSize > length) status = STATUS_DATA_ERROR;
        else *used = x->BufferSize;
    }
    d->api.BthFreeBrb(b);
    return status;
}

static NTSTATUS Execute(DEVICE *d, ULONG op, UCHAR *in, size_t n,
                        UCHAR *out, size_t cap, ULONG_PTR *used)
{
    LINK_STATE *link;
    NTSTATUS status;
    if (!d->active) return STATUS_DEVICE_NOT_READY;
    if (op == PEER && !n && cap >= sizeof(d->address)) {
        RtlCopyMemory(out, &d->address, sizeof(d->address));
        *used = sizeof(d->address);
        return STATUS_SUCCESS;
    }
    if (op == PING) return Echo(d, in, n, out, cap, used);
    if (!n || in[0] >= RTL_NUMBER_OF(d->links)) return STATUS_INVALID_PARAMETER;
    link = &d->links[in[0]];
    switch (op) {
    case OPEN:
        if (n != 1 || cap < sizeof(link->mtu)) return STATUS_INVALID_BUFFER_SIZE;
        status = Connect(d, link);
        if (NT_SUCCESS(status)) {
            RtlCopyMemory(out, &link->mtu, sizeof(link->mtu));
            *used = sizeof(link->mtu);
        }
        return status;
    case SEND: return Transfer(d, link, FALSE, in + 1, n - 1, used);
    case RECV: return Transfer(d, link, TRUE, out, cap, used);
    case CLOSE: return Disconnect(d, link);
    default: return STATUS_INVALID_DEVICE_REQUEST;
    }
}
