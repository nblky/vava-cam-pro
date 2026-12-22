#include "battery_history.h"
#include "protocol.h"
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

int battery_charge_percent(uint8_t percent,uint8_t supply,uint32_t voltage) {
    /* HS03 1.4.0.54 / L5, 0x404f8408. Use the charging lookup at
     * 0x4001d874 without the MCU's previous (possibly discharging) level. */
    static const uint16_t charge[]={
        3535,3629,3667,3682,3689,3695,3702,3709,3722,3729,
        3735,3748,3753,3759,3764,3769,3778,3782,3789,3793,
        3796,3803,3806,3809,3812,3817,3820,3823,3829,3831,
        3834,3837,3842,3845,3851,3853,3856,3859,3861,3867,
        3870,3873,3879,3883,3886,3892,3896,3900,3903,3911,
        3914,3918,3927,3931,3936,3940,3950,3955,3960,3971,
        3977,3982,3989,3995,4007,4014,4028,4035,4042,4050,
        4065,4073,4081,4097,4105,4114,4123,4131,4140,4157,
        4175,4184,4193,4197,4197,4197,4197,4197,4197,4197,
        4197,4197,4197,4197,4197,4197,4197,4197,4198,4198,4198
    };
    /* The MCU has a separate full indication. Never infer full from an
     * out-of-range voltage or turn a reported full battery back into 83%. */
    if (supply!=1 || percent>=100 || voltage<2500 || voltage>charge[100]) return -1;
    if (voltage<=charge[0]) return 0;
    int i=1;
    while (voltage>charge[i]) ++i;
    return voltage==charge[i]?i:i-1; /* first equal entry on a plateau */
}

void battery_observe(struct battery_history *history, const uint8_t p[116], uint64_t at_ms) {
    struct battery_sample *s=history->samples;
    if (!at_ms) return;
    if (s->at_ms>at_ms) memset(history,0,sizeof(*history));
    /* Keep the last real heartbeat of each run, newest first. */
    uint32_t voltage=vava_u32(p+8);
    if (s->percent!=p[4] || s->supply!=p[5] ||
        battery_charge_percent(s->percent,s->supply,s->voltage)!=battery_charge_percent(p[4],p[5],voltage))
        memmove(s+1,s,(BATTERY_SAMPLES-1)*sizeof(*s));
    *s=(struct battery_sample){.at_ms=at_ms,.percent=p[4],.supply=p[5],.has_measurements=true,
        .voltage=voltage,.temperature=vava_u32(p+12),.ele=vava_u32(p+16)};
}

/* Best-effort private cache, written only on orderly shutdown. A changed
 * registration, damaged cache or future timestamp cannot create a reading. */
enum { SAMPLE_BYTES=24, SLOT_BYTES=52+BATTERY_SAMPLES*SAMPLE_BYTES, CACHE_BYTES=12+4*SLOT_BYTES };
void battery_restore(const char *dir,const struct registration reg[4],struct battery_history history[4],uint64_t now) {
    char path[1024];
    uint8_t buf[CACHE_BYTES+1];
    if (snprintf(path,sizeof(path),"%s/battery.cache",dir)>=(int)sizeof(path)) return;
    int fd=open(path,O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_NONBLOCK);
    if (fd<0) return;
    ssize_t n=read(fd,buf,sizeof(buf));
    close(fd);
    if (n!=CACHE_BYTES || memcmp(buf,"VAVABAT1",8) ||
        vava_u32(buf+8)!=vava_crc32(buf+12,CACHE_BYTES-12)) return;
    for (unsigned i=0;i<4;++i) {
        const uint8_t *row=buf+12+i*SLOT_BYTES;
        if (reg[i].stage!=3 || memcmp(row,reg[i].serial,32) || memcmp(row+32,reg[i].mac,18)) continue;
        uint64_t limit=now;
        for (unsigned j=0;j<BATTERY_SAMPLES;++j) {
            const uint8_t *p=row+52+j*SAMPLE_BYTES;
            uint64_t at=vava_u64(p);
            if (!at || at>limit || p[10]>1) break;
            history[i].samples[j]=(struct battery_sample){.at_ms=at,.percent=p[8],.supply=p[9],
                .has_measurements=p[10]!=0,.voltage=vava_u32(p+12),.temperature=vava_u32(p+16),.ele=vava_u32(p+20)};
            limit=at;
        }
    }
}

bool battery_checkpoint(const char *dir,const struct registration reg[4],const struct battery_history history[4]) {
    char path[1024],tmp[1024];
    uint8_t buf[CACHE_BYTES]={0};
    if (snprintf(path,sizeof(path),"%s/battery.cache",dir)>=(int)sizeof(path) ||
        snprintf(tmp,sizeof(tmp),"%s/.battery-XXXXXX",dir)>=(int)sizeof(tmp)) return false;
    memcpy(buf,"VAVABAT1",8);
    for (unsigned i=0;i<4;++i) {
        if (reg[i].stage!=3) continue;
        uint8_t *row=buf+12+i*SLOT_BYTES;
        memcpy(row,reg[i].serial,32);
        memcpy(row+32,reg[i].mac,18);
        for (unsigned j=0;j<BATTERY_SAMPLES;++j) {
            const struct battery_sample *s=&history[i].samples[j];
            uint8_t *p=row+52+j*SAMPLE_BYTES;
            vava_put32(p,(uint32_t)s->at_ms);
            vava_put32(p+4,(uint32_t)(s->at_ms>>32));
            p[8]=s->percent; p[9]=s->supply; p[10]=s->has_measurements;
            vava_put32(p+12,s->voltage); vava_put32(p+16,s->temperature); vava_put32(p+20,s->ele);
        }
    }
    vava_put32(buf+8,vava_crc32(buf+12,CACHE_BYTES-12));
    int fd=mkstemp(tmp);
    if (fd<0) return false;
    bool ok=write(fd,buf,sizeof(buf))==sizeof(buf);
    if (close(fd) || !ok || rename(tmp,path)) { unlink(tmp); return false; }
    return true;
}
