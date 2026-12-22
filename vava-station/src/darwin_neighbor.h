#ifndef VAVA_DARWIN_NEIGHBOR_H
#define VAVA_DARWIN_NEIGHBOR_H

#include <arpa/inet.h>
#include <errno.h>
#include <net/if_dl.h>
#include <net/route.h>
#include <stddef.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/sysctl.h>

/* NET_RT_FLAGS yields direct IPv4 routes, with destination and gateway
 * first when both are present. Darwin route addresses are aligned to 4
 * bytes even in a 64-bit process. Never pick the first of conflicting
 * neighbors across interfaces or use the gateway as the camera's MAC. */
static bool darwin_arp_entry(const uint8_t *data,size_t length,uint32_t peer,uint8_t found[6]) {
    bool seen=false;
    while (length) {
        struct rt_msghdr header;
        if (length<sizeof(header)) return false;
        memcpy(&header,data,sizeof(header));
        size_t size=header.rtm_msglen;
        if (size<sizeof(header) || size>length) return false;
        const uint8_t *dst=data+sizeof(header);
        data+=size; length-=size; size-=sizeof(header);
        if (header.rtm_version!=RTM_VERSION || !(header.rtm_flags&RTF_LLINFO) ||
            (header.rtm_flags&(RTF_GATEWAY|RTF_REJECT|RTF_LOCAL|RTF_BROADCAST|RTF_MULTICAST)) ||
            (header.rtm_addrs&(RTA_DST|RTA_GATEWAY))!=(RTA_DST|RTA_GATEWAY)) continue;
        if (size<sizeof(struct sockaddr_in) || dst[0]<sizeof(struct sockaddr_in) ||
            dst[1]!=AF_INET || memcmp(dst+offsetof(struct sockaddr_in,sin_addr),&peer,4)) continue;
        size_t offset=(dst[0]+3u)&~3u;
        size_t prefix=offsetof(struct sockaddr_dl,sdl_data);
        if (offset+prefix>size) return false;
        const uint8_t *link=dst+offset;
        if (link[0]>size-offset || link[0]<prefix) return false;
        if (link[1]!=AF_LINK || link[offsetof(struct sockaddr_dl,sdl_alen)]!=6) continue;
        size_t start=prefix+link[offsetof(struct sockaddr_dl,sdl_nlen)];
        if (start+6>link[0]) return false;
        const uint8_t *mac=link+start;
        if ((mac[0]&1) || !memcmp(mac,(uint8_t[6]){0},6)) continue;
        if (seen && memcmp(found,mac,6)) return false;
        memcpy(found,mac,6); seen=true;
    }
    return seen;
}

static void darwin_lookup_mac(uint32_t peer,char out[18]) {
    int mib[]={CTL_NET,PF_ROUTE,0,AF_INET,NET_RT_FLAGS,RTF_LLINFO};
    out[0]=0;
    for (int attempt=0;attempt<2;++attempt) {
        size_t length=0;
        if (sysctl(mib,6,NULL,&length,NULL,0) || !length || length>4*1024*1024) return;
        uint8_t *data=malloc(length), mac[6];
        if (!data) return;
        if (sysctl(mib,6,data,&length,NULL,0)) {
            int error=errno;
            free(data);
            if (error==ENOMEM) continue; /* Neighbor table grew between calls. */
            return;
        }
        if (darwin_arp_entry(data,length,peer,mac))
            snprintf(out,18,"%02x:%02x:%02x:%02x:%02x:%02x",mac[0],mac[1],mac[2],mac[3],mac[4],mac[5]);
        free(data);
        return;
    }
}
#endif
