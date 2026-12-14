#include "probe.h"
#include <string.h>
#undef NDEBUG
#include <assert.h>

/* Synthetic HCI and ACL framing. Only the SBC/AAC codec bytes below are
 * from the Windows FreeClip 2 session. */
static void acl(Probe *s, int direction, const uint8_t *data, unsigned size, int split) {
    uint8_t buf[128] = {1,0x20,0,0,0,0,0x40,0};
    assert(size < sizeof buf - 8);
    buf[2] = (uint8_t)(size + 4);
    buf[4] = (uint8_t)size;
    memcpy(buf + 8,data,size);
    if (split) {
        buf[2] = 8;
        packet(s,direction,buf,12);
        buf[1] = 0x10;
        buf[2] = (uint8_t)(size - 4);
        memmove(buf + 4,buf + 12,size - 4);
        packet(s,direction,buf,size);
    } else packet(s,direction,buf,size + 8);
}

int main(void) {
    Probe s = {0};
    const uint8_t link[] = {3,11,0,1,0,1,2,3,4,5,6,1,0};
    const uint8_t discover[] = {0x10,1}, endpoints[] = {0x12,1,4,8,8,0};
    const uint8_t request[] = {0x20,12,4}, source[] = {0x20,12,8};
    const uint8_t offer[] = {0x22,12,1,0,7,13,0,255,125,2,0,0,55,76,2,20,1,96,0};
    const uint8_t selected[] = {0x20,3,4,8,7,12,0,255,125,2,0,0,55,76,2,4,1,0};
    const uint8_t bad[] = {7,13,0,255};
    assert(capabilities(bad,sizeof bad) < 0);
    assert(capabilities(offer + 2,sizeof offer - 3) < 0);
    packet(&s,2,link,sizeof link);
    assert(!s.active);
    memcpy(s.address,link + 5,6);
    packet(&s,2,link,sizeof link);
    assert(s.active);
    acl(&s,4,discover,sizeof discover,0);
    acl(&s,3,endpoints,sizeof endpoints,0);
    assert(s.sink_mask == 2);
    acl(&s,4,selected,sizeof selected,0);
    acl(&s,3,offer,sizeof offer,1);
    assert(!s.matches);
    acl(&s,4,source,sizeof source,0);
    acl(&s,3,offer,sizeof offer,0);
    assert(!s.matches);
    acl(&s,4,request,sizeof request,0);
    acl(&s,3,offer,sizeof offer,1);
    assert(s.matches == 1 && s.offers == 1);
    const uint8_t sinks[] = {0x12,1,8,8,40,8};
    const uint8_t get_sbc[] = {0x30,12,8}, get_aac[] = {0x40,12,40};
    const uint8_t sbc[] = {0x32,12,7,6,0,0,0x3f,0xff,2,0x35};
    const uint8_t aac[] = {0x42,12,7,8,0,2,0x80,1,0x8c,0x83,0x82,0x70};
    acl(&s,4,discover,sizeof discover,0);
    acl(&s,3,sinks,sizeof sinks,0);
    acl(&s,4,get_sbc,sizeof get_sbc,0);
    acl(&s,3,sbc,sizeof sbc,0);
    acl(&s,4,get_aac,sizeof get_aac,0);
    acl(&s,3,aac,sizeof aac,0);
    assert(s.matches == 1 && s.offers == 3);
    const uint8_t end[] = {5,4,0,1,0,19};
    packet(&s,2,end,sizeof end);
    assert(!s.active);
    return 0;
}
