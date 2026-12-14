// Build against genuine WDK types but replace the bus, not the request logic.
#include "requests.h"

static BRB mock;
static ULONG live, failed, writes;
static BOOLEAN corrupt, deny, timeoutRead, failClose;
static ULONG closes;
static void Initialize(PBRB b, BRB_TYPE type)
{
    RtlZeroMemory(b, sizeof(*b));
    b->BrbHeader.Type = (USHORT)type;
}
#define CHECK(test) do { if (!(test)) return __LINE__; } while (0)

static PBRB Alloc(BRB_TYPE type, ULONG tag)
{
    if (deny) return NULL;
    if (tag != TAG || live++) failed=__LINE__;
    RtlZeroMemory(&mock, sizeof(mock));
    mock.BrbHeader.Type = (USHORT)type;
    return &mock;
}

static void Free(PBRB b)
{
    if (b != &mock || !live) failed=__LINE__;
    else live--;
}

static NTSTATUS Submit(DEVICE *d, PBRB b)
{
    struct _BRB_L2CA_ACL_TRANSFER *x = &b->BrbL2caAclTransfer;
    switch (b->BrbHeader.Type) {
    case BRB_L2CA_OPEN_CHANNEL:
        if (b->BrbL2caOpenChannel.Psm != 25 || b->BrbL2caOpenChannel.BtAddress != d->address ||
            !(b->BrbL2caOpenChannel.ChannelFlags & CF_LINK_ENCRYPTED)) failed=__LINE__;
        b->BrbL2caOpenChannel.ChannelHandle = (L2CAP_CHANNEL_HANDLE)(ULONG_PTR)1;
        b->BrbL2caOpenChannel.OutResults.Params.Mtu = corrupt ? 0 : 895;
        break;
    case BRB_L2CA_CLOSE_CHANNEL:
        if (b->BrbL2caCloseChannel.BtAddress != d->address ||
            !b->BrbL2caCloseChannel.ChannelHandle) failed=__LINE__;
        closes++;
        if (failClose) return STATUS_CONNECTION_DISCONNECTED;
        break;
    case BRB_L2CA_PING:
        if (b->BrbL2caPing.PingRequestLength != 2 ||
            b->BrbL2caPing.PingRequestData[0] != 0x3f) failed=__LINE__;
        b->BrbL2caPing.PingResponseLength = corrupt ? 45 : 1;
        b->BrbL2caPing.PingResponseData[0] = 0xf3;
        break;
    case BRB_L2CA_ACL_TRANSFER:
        if (!x->ChannelHandle || x->BtAddress != d->address) failed=__LINE__;
        if (x->TransferFlags & ACL_TRANSFER_DIRECTION_IN) {
            if (!(x->TransferFlags & ACL_TRANSFER_TIMEOUT) || x->Timeout != 500) failed=__LINE__;
            if (timeoutRead) return STATUS_TIMEOUT;
            *(UCHAR*)x->Buffer = 42;
            x->BufferSize = corrupt ? x->BufferSize + 1 : 1;
        } else {
            if (x->BufferSize != 895 || *(UCHAR*)x->Buffer != 128) failed=__LINE__;
            writes++;
        }
        break;
    default:
        return STATUS_NOT_SUPPORTED;
    }
    return STATUS_SUCCESS;
}

int main(void)
{
    DEVICE d = {0};
    UCHAR buf[LIMIT + 1] = {0};
    ULONG_PTR used = 0;
    d.api.BthInitializeBrb = Initialize;
    d.api.BthAllocateBrb = Alloc;
    d.api.BthFreeBrb = Free;
    d.address = 0x010203040506;
#define CALL(op,n,cap) Execute(&d,op,buf,n,buf,cap,&used)
    CHECK(OPEN == 0x22e008 && CLOSE == 0x22e014);
    CHECK(CALL(PEER,0,8) == STATUS_DEVICE_NOT_READY);
    d.active = TRUE;
    CHECK(CALL(PEER,0,8) == STATUS_SUCCESS && used == 8 && buf[0] == 6);
    CHECK(CALL(PING,45,44) == STATUS_INVALID_BUFFER_SIZE);
    buf[0] = 0x3f;
    corrupt = TRUE;
    CHECK(CALL(PING,2,44) == STATUS_DATA_ERROR);
    corrupt = FALSE;
    CHECK(CALL(PING,2,44) == STATUS_SUCCESS && used == 1 && buf[0] == 0xf3);
    buf[0] = 2;
    CHECK(CALL(OPEN,1,2) == STATUS_INVALID_PARAMETER);
    buf[0] = 0;
    deny = TRUE;
    CHECK(CALL(OPEN,1,2) == STATUS_INSUFFICIENT_RESOURCES);
    deny = FALSE;
    corrupt = TRUE;
    CHECK(CALL(OPEN,1,2) == STATUS_DEVICE_CONFIGURATION_ERROR && !d.links[0].handle);
    corrupt = FALSE;
    CHECK(CALL(OPEN,1,2) == STATUS_SUCCESS && used == 2 && buf[0] == 0x7f);
    buf[0] = 0;
    CHECK(CALL(OPEN,1,2) == STATUS_DEVICE_BUSY);
    buf[0] = 1;
    CHECK(CALL(OPEN,1,2) == STATUS_SUCCESS);
    buf[0] = 1;
    buf[1] = 128;
    CHECK(CALL(SEND,897,0) == STATUS_INVALID_BUFFER_SIZE);
    CHECK(CALL(SEND,896,0) == STATUS_SUCCESS && writes == 1);
    buf[0] = 0;
    CHECK(CALL(RECV,1,LIMIT) == STATUS_SUCCESS && used == 1 && buf[0] == 42);
    buf[0] = 0;
    corrupt = TRUE;
    CHECK(CALL(RECV,1,LIMIT) == STATUS_DATA_ERROR);
    buf[0] = 0;
    CHECK(CALL(CLOSE,1,0) == STATUS_SUCCESS && !d.links[0].handle);
    CHECK(CALL(RECV,1,LIMIT) == STATUS_CONNECTION_DISCONNECTED);
    buf[0] = 1;
    CHECK(CALL(CLOSE,1,0) == STATUS_SUCCESS);
    corrupt = FALSE;
    buf[0] = 0;
    CHECK(CALL(OPEN,1,2) == STATUS_SUCCESS);
    buf[0] = 1;
    CHECK(CALL(OPEN,1,2) == STATUS_SUCCESS);
    timeoutRead = TRUE;
    used = 0;
    buf[0] = 0;
    CHECK(CALL(RECV,1,LIMIT) == STATUS_IO_TIMEOUT && !used);
    closes = 0;
    deny = failClose = TRUE;
    CloseLinks(&d, TRUE);
    CHECK(closes == 2 && !d.active && !d.links[0].handle && !d.links[1].handle);
    CHECK(!d.links[0].mtu && !d.links[1].mtu);
    CloseLinks(&d, FALSE);
    CHECK(closes == 2 && CALL(OPEN,1,2) == STATUS_DEVICE_NOT_READY);
    deny = failClose = FALSE;
    d.active = TRUE;
    CHECK(CALL(OPEN,1,2) == STATUS_SUCCESS);
    CloseLinks(&d, FALSE);
    CHECK(closes == 3 && d.active && !d.links[0].handle);
    if (failed) return failed;
    CHECK(!live);
    return 0;
}
