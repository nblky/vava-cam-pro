#include "record_timeline.h"
#include <stdio.h>
#include <stdlib.h>
#define CHECK(x) do{if(!(x)){fprintf(stderr,"line %d: %s\n",__LINE__,#x);exit(1);}}while(0)
int main(void){
    struct record_timeline t;char out[8192];
    CHECK(!record_timeline_init(&t,0,86400));CHECK(!record_timeline_init(&t,100,100));
    CHECK(!record_timeline_init(&t,100,200000));CHECK(record_timeline_init(&t,86400,172800));
    record_timeline_add(&t,86399,1000,true,5);CHECK(t.total==0); /* exclusive end */
    record_timeline_add(&t,86399,1001,true,5);CHECK(t.total==1&&t.counts[0]==1);
    record_timeline_add(&t,172800,5000,true,6);CHECK(t.total==1);
    record_timeline_add(&t,86700,1,true,8);CHECK(t.counts[1]==1&&t.kinds[1]==6);
    record_timeline_add(&t,86400,1,false,5);CHECK(t.total==2&&t.unknown_clock==1);
    for(unsigned i=0;i<65536;++i)record_timeline_add(&t,86400,86400000,true,16);
    CHECK(t.total==65538&&t.counts[287]==65536);CHECK(record_timeline_json(&t,"tf",7,out,sizeof(out)));
    CHECK(strstr(out,"[1,65537,22]")&&strstr(out,"\"total\":65538"));CHECK(out[strlen(out)-1]=='\n');CHECK(!record_timeline_json(&t,"tf",7,out,50));
    CHECK(!record_time_overlaps(1,UINT64_MAX,UINT64_MAX-1,UINT64_MAX));
    puts("timeline: half-open overlap, cross-midnight, combined detections, unknown clocks and bounded 65536-row summary passed");return 0;
}
