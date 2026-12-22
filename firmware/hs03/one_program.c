// SPDX-License-Identifier: MIT
/* RAM only. No address, block bytes or executable code accepted from USB. */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/ioctl.h>
#include <unistd.h>

#define PAGE 4096u
#define BLOCK 65536u
#define SIZE 0x800000u
#define APP 0x080000u
#define END 0x480000u
#define PAIR 0x520000u
#define MAX_BLOCKS ((END-APP)/BLOCK+1)
struct entry { uint32_t offset, before, after; };
struct plan { uint32_t count; struct entry blocks[MAX_BLOCKS]; };
struct frame { uint32_t offset, crc; unsigned char data[PAGE]; };
_Static_assert(sizeof(struct frame)==4104 && sizeof(struct plan)==784 &&
               __BYTE_ORDER__==__ORDER_LITTLE_ENDIAN__, "HS03 wire format");

static int emit(const void *data, size_t size) {
    const unsigned char *p=data;
    while (size) {
        ssize_t n=write(STDOUT_FILENO,p,size);
        if (n<0 && errno==EINTR) continue;
        if (n<=0) return -1;
        p+=n; size-=n;
    }
    return 0;
}

static uint32_t checksum(const unsigned char *p, size_t n) {
    uint32_t c=~0u;
    while (n--) {
        c^=*p++;
        for (int i=0;i<8;i++) c=(c>>1)^((0u-(c&1u))&0xedb88320u);
    }
    return ~c;
}

/* Same HS03NOR1 frames as the dedicated read-only loader. Query the chip
 * for each pass; stream pages directly, never keep a whole NOR image in RAM. */
static int backup(int fd) {
    for (uint32_t pass=1;pass<=2;pass++) {
        unsigned char head[16]="HS03NOR1";
        struct frame f;
        if (ioctl(fd,0x4801,head+8) || memcmp(head+8,"\xc2\x20\x17\x40",4)) return 1;
        memcpy(head+12,&pass,4);
        if (emit(head,sizeof head)) return 1;
        for (f.offset=0;f.offset<SIZE;f.offset+=PAGE) {
            if (pread(fd,f.data,PAGE,f.offset)!=PAGE) return 1;
            f.crc=checksum(f.data,PAGE);
            if (emit(&f,sizeof f)) return 1;
        }
    }
    return emit("HS03DONE",8)!=0;
}

static int program(int fd, const struct plan *plan) {
    static unsigned char target[BLOCK], page[PAGE];
    struct plan approved;
    int record=open("/checked.plan",O_RDONLY), slot=open("/blocks",O_RDONLY);
    if (record<0 || slot<0 || read(record,&approved,sizeof approved)!=sizeof approved ||
        memcmp(&approved,plan,sizeof approved) || close(record)) return 1;
    for (unsigned i=0;i<plan->count;i++) {
        const struct entry *b=&plan->blocks[i];
        unsigned pos=b->offset;
        if (CLEAR_PAIRING && pos==PAIR && !i) {
            /* Only the original unpaired 02.conf format can be generated.
             * No device-specific values or configuration files are imported. */
            memset(target,0xff,BLOCK);
            memset(target+4,0,80);
            uint32_t crc=checksum(target+4,80);
            memcpy(target,&crc,4);
        } else if (pread(slot,target,BLOCK,pos-APP)!=BLOCK) return 1;
        if (checksum(target,BLOCK)!=b->after ||
            pwrite(fd,target,BLOCK,pos)!=BLOCK) return 1;
        for (unsigned j=0;j<BLOCK;j+=PAGE)
            if (pread(fd,page,PAGE,pos+j)!=PAGE || memcmp(target+j,page,PAGE)) return 1;
        if (printf("HS03-ONE verified=%u offset=%06x\n",i+1,pos)<0 || fflush(stdout)) return 1;
    }
    return close(slot)!=0;
}

int main(int argc, char **argv) {
    if (argc!=2) return 1;
    int writing=!strcmp(argv[1],"write");
    int fd=open("/dev/hs03-update",writing?O_RDWR:O_RDONLY);
    if (fd<0) return 1;
    if (!strcmp(argv[1],"backup")) return backup(fd);
    struct plan plan;
    if (ioctl(fd,0x4802,&plan) || !plan.count || plan.count>MAX_BLOCKS) return 1;
    unsigned last=END;
    for (unsigned i=0;i<plan.count;i++) {
        unsigned pos=plan.blocks[i].offset;
        if (CLEAR_PAIRING && !i && pos==PAIR) continue;
        if (pos<APP || pos>=last || pos%BLOCK) return 1;
        last=pos;
    }
    if (!strcmp(argv[1],"plan")) return emit(&plan,sizeof plan)!=0;
    return !writing || program(fd,&plan) || close(fd);
}
