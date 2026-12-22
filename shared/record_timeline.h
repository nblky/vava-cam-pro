#ifndef VAVA_RECORD_TIMELINE_H
#define VAVA_RECORD_TIMELINE_H
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <inttypes.h>

/* A metadata-only summary, independent of list pagination. Bound both RAM
 * and response size even when an archive contains tens of thousands of clips.
 * Counts are overlapping clips per bin, not a claim of continuous coverage. */
#define RECORD_TIMELINE_BINS 288u
struct record_timeline {
    uint64_t from,to;
    unsigned total,unknown_clock;
    unsigned counts[RECORD_TIMELINE_BINS];
    uint8_t kinds[RECORD_TIMELINE_BINS];
};
static inline bool record_timeline_init(struct record_timeline *t,uint64_t from,uint64_t to){
    if(!from||to<=from||to-from>172800||to>UINT64_MAX/1000)return false;
    memset(t,0,sizeof(*t));t->from=from;t->to=to;return true;
}
static inline bool record_time_overlaps(uint64_t start,uint64_t duration,uint64_t from,uint64_t to){
    if(!to)return true;
    if(start>=to)return false;
    if(start>=from)return true;
    return from-start<=UINT64_MAX/1000&&duration>(from-start)*1000;
}
static inline void record_timeline_add(struct record_timeline *t,uint64_t start,uint64_t duration,bool clock,unsigned type){
    if(!clock){++t->unknown_clock;return;}
    if(start>UINT64_MAX/1000||!record_time_overlaps(start,duration,t->from,t->to))return;
    uint64_t begin=start*1000,end=duration>UINT64_MAX-begin?UINT64_MAX:begin+duration;
    if(end<=begin)end=begin+1;
    uint64_t low=t->from*1000,high=t->to*1000,span=high-low;
    if(begin<low)begin=low;if(end>high)end=high;
    unsigned first=(unsigned)((begin-low)*RECORD_TIMELINE_BINS/span);
    unsigned last=(unsigned)((end-low-1)*RECORD_TIMELINE_BINS/span);
    unsigned kind=type==5?1:type==6?2:type==7?4:type==8?6:type==16?16:8;
    ++t->total;
    for(unsigned i=first;i<=last&&i<RECORD_TIMELINE_BINS;++i){++t->counts[i];t->kinds[i]|=(uint8_t)kind;}
}
static inline bool record_timeline_json(const struct record_timeline *t,const char *storage,uint64_t generation,char *out,size_t cap){
    int n=snprintf(out,cap,"{\"ok\":true,\"storage\":\"%s\",\"storage_generation\":%" PRIu64 ",\"from\":%" PRIu64 ",\"to\":%" PRIu64 ",\"bin_count\":%u,\"total\":%u,\"unknown_clock\":%u,\"buckets\":[",storage,generation,t->from,t->to,RECORD_TIMELINE_BINS,t->total,t->unknown_clock);
    if(n<0||(size_t)n>=cap)return false;size_t used=(size_t)n;unsigned count=0;
    for(unsigned i=0;i<RECORD_TIMELINE_BINS;++i)if(t->counts[i]){
        n=snprintf(out+used,cap-used,"%s[%u,%u,%u]",count++?",":"",i,t->counts[i],t->kinds[i]);
        if(n<0||(size_t)n>=cap-used)return false;used+=(size_t)n;
    }
    n=snprintf(out+used,cap-used,"]}\n");return n>=0&&(size_t)n<cap-used;
}
#endif
