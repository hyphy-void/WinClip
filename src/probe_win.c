#define _CRT_SECURE_NO_WARNINGS
#include <windows.h>
#include <bluetoothapis.h>
#include <evntrace.h>
#include <evntcons.h>
#include <stdio.h>
#include <ctype.h>
#include "probe.h"

static const GUID provider = {0x8a1f9517,0x3a8c,0x4a9e,{0xa0,0x18,0x4f,0x17,0xa2,0x00,0xf2,0x77}};
static Probe probe;
static unsigned count;
static HANDLE done;
static TRACEHANDLE reader;

static void WINAPI event(EVENT_RECORD *e) {
    if (!IsEqualGUID(&e->EventHeader.ProviderId, &provider) ||
        e->EventHeader.EventDescriptor.Id != 402 || e->UserDataLength < 8) return;
    const uint8_t *p = e->UserData;
    DWORD len;
    memcpy(&len, p + 4, 4);
    if (len > e->UserDataLength - 8u) return;
    ++count;
    packet(&probe, p[3], p + 8, len);
}
static DWORD WINAPI receive(void *unused) {
    (void)unused;
    return ProcessTrace(&reader, 1, NULL, NULL);
}
static BOOL WINAPI cancel(DWORD code) {
    if (code != CTRL_C_EVENT && code != CTRL_BREAK_EVENT) return FALSE;
    SetEvent(done);
    return TRUE;
}
static int watch(void) {
    struct { EVENT_TRACE_PROPERTIES props; WCHAR name[80]; } session = {0};
    EVENT_TRACE_PROPERTIES *p = &session.props;
    p->Wnode.BufferSize = sizeof session;
    p->Wnode.Flags = WNODE_FLAG_TRACED_GUID;
    p->Wnode.ClientContext = 1;
    p->LogFileMode = EVENT_TRACE_REAL_TIME_MODE;
    p->FlushTimer = 1;
    p->LoggerNameOffset = sizeof(EVENT_TRACE_PROPERTIES);
    WCHAR name[] = L"L2HC-Capability-Probe";
    TRACEHANDLE trace;
    ULONG rc = StartTraceW(&trace, name, p);
    if (rc) {
        printf("StartTrace failed (%lu). %s\n", rc, rc == 5 ? "Run as administrator." : "Check active sessions.");
        return 2;
    }
    EVENT_TRACE_LOGFILEW log = {0};
    log.LoggerName = name;
    log.ProcessTraceMode = PROCESS_TRACE_MODE_REAL_TIME | PROCESS_TRACE_MODE_EVENT_RECORD;
    log.EventRecordCallback = event;
    reader = OpenTraceW(&log);
    HANDLE thread = NULL;
    done = CreateEventW(NULL, TRUE, FALSE, NULL);
    SetConsoleCtrlHandler(cancel, TRUE);
    if (reader == INVALID_PROCESSTRACE_HANDLE || !done) rc = GetLastError();
    else rc = EnableTraceEx2(trace, &provider, EVENT_CONTROL_CODE_ENABLE_PROVIDER,
                             TRACE_LEVEL_VERBOSE, UINT64_C(0x8000000000000000), 0, 0, NULL);
    if (!rc) {
        thread = CreateThread(NULL,0,receive,NULL,0,NULL);
        if (!thread) rc = GetLastError();
    }
    if (thread) {
        puts("READY: disconnect and reconnect the headset NOW. Waiting 60 seconds...");
        HANDLE waits[] = {done,thread};
        WaitForMultipleObjects(2, waits, FALSE, 60000);
    } else printf("ETW setup failed (%lu).\n",rc);
    ULONG stop = ControlTraceW(trace, NULL, p, EVENT_TRACE_CONTROL_STOP);
    if (stop) printf("ETW stop failed (%lu)\n",stop);
    if (reader != INVALID_PROCESSTRACE_HANDLE) CloseTrace(reader);
    if (thread) {
        WaitForSingleObject(thread, INFINITE);
        CloseHandle(thread);
    }
    SetConsoleCtrlHandler(cancel,FALSE);
    if (done) CloseHandle(done);
    printf("HCI events: %u. Capability replies: %u. L2HC: %u. Lost events: %lu.\n",
           count,probe.offers,probe.matches,p->EventsLost);
    if (!probe.matches) puts("No confirmed L2HC offer. Absence is inconclusive.");
    return rc || stop ? 2 : probe.matches ? 0 : 3;
}

int main(int argc, char **argv) {
    setvbuf(stdout,NULL,_IONBF,0);
    if (argc == 3 && !strcmp(argv[1],"--caps")) {
        uint8_t buf[1024];
        size_t len = 0;
        for (char *str = argv[2]; *str;) {
            if (*str == ' ' || *str == ':') { ++str; continue; }
            unsigned v;
            if (len >= sizeof buf || !isxdigit((unsigned char)str[0]) ||
                !isxdigit((unsigned char)str[1]) || sscanf(str,"%2x",&v) != 1) return 2;
            buf[len++] = (uint8_t)v;
            str += 2;
        }
        puts("Offline AVDTP service capabilities (not live):");
        int result = capabilities(buf,len);
        return result < 0 ? 2 : result ? 0 : 3;
    }
    int list = argc == 2 && !strcmp(argv[1],"--list");
    if (!list && !(argc == 3 && !strcmp(argv[1],"--watch"))) {
        puts("l2hc-probe --list | --watch ADDRESS | --caps HEX");
        return argc == 2 && !strcmp(argv[1],"--help") ? 0 : 2;
    }
    BLUETOOTH_DEVICE_SEARCH_PARAMS search = {sizeof search,TRUE,TRUE,FALSE,TRUE,FALSE,0,NULL};
    BLUETOOTH_DEVICE_INFO dev = {0};
    dev.dwSize = sizeof dev;
    HBLUETOOTH_DEVICE_FIND it = BluetoothFindFirstDevice(&search,&dev);
    if (!it) { printf("No Bluetooth devices (error %lu).\n",GetLastError()); return 2; }
    int found = 0;
    do {
        char addr[20];
        snprintf(addr,sizeof addr,"%012llX",(unsigned long long)dev.Address.ullLong);
        if (list || !_stricmp(addr,argv[2])) {
            printf("%s  %-12s %ls\n",addr,dev.fConnected ? "connected" : "remembered",dev.szName);
            memcpy(probe.address,dev.Address.rgBytes,6);
            found = 1;
        }
    } while (BluetoothFindNextDevice(it,&dev));
    BluetoothFindDeviceClose(it);
    if (!found) { puts("Device not found. Use the 12 hex digits shown by --list."); return 2; }
    return list ? 0 : watch();
}
