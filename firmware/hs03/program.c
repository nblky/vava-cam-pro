// SPDX-License-Identifier: MIT
#define _GNU_SOURCE
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>
#include "plan.h"
#define BLOCK 65536U
static unsigned char target[BLOCK],verify[BLOCK];
int main(void) {
    int fd=open("/dev/hs03-update",O_RDWR|O_CLOEXEC), src=open("/blocks",O_RDONLY);
    if (fd<0 || src<0) return 1;
    unsigned last=0x800000;
    for(unsigned i=0;i<sizeof(plan)/sizeof(plan[0]);i++) {
        unsigned pos=plan[i].offset;
        if (pos>=last || pos%BLOCK || !WRITABLE(pos)) return 2;
        if (pread(src,target,BLOCK,i*BLOCK)!=BLOCK || pwrite(fd,target,BLOCK,pos)!=BLOCK) return 3;
        for(unsigned j=0;j<BLOCK;j+=4096)
            if (pread(fd,verify+j,4096,pos+j)!=4096) return 4;
        if(memcmp(target,verify,BLOCK)) return 5;
        printf("HS03-UPDATE verified=%u offset=%06x\n",i+1,pos);
        fflush(stdout);
        last=pos;
    }
    return close(src) || close(fd);
}
