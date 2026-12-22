#include "live_hub.h"
#undef NDEBUG
#include <assert.h>
#include <poll.h>
#include <string.h>

static const char owner[]="0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";
static uint8_t boot[16]={1};

static bool talking(struct mvm_store *media){
    uint8_t control[MYVAVA_CHUNK];
    struct myvava_message request={0};
    memcpy(request.boot,boot,16);
    assert(mvm_store_control_version(media,"BASE_A",&request,control,true)==MVM_CONTROL);
    return control[40]!=0;
}
static void empty(struct live_hub *hub){
    char stats[512];uint64_t deadline=myvava_millis()+2000;
    do{
        assert(live_hub_stats(hub,stats,sizeof(stats)));
        if(strstr(stats,"\"sources\":0")&&strstr(stats,"\"subscribers\":0"))return;
        poll(NULL,0,10);
    }while(myvava_millis()<deadline);
    assert(!"live source was not released");
}
int main(void){
    struct mvm_store *media=mvm_store_new();assert(media);
    mvm_store_device(media,"BASE_A",boot);
    struct live_hub *hub=live_hub_new(media,false);assert(hub);
    uint64_t viewer=live_hub_open(hub,"BASE_A",boot,0,"CAMERA_1",HUB_RAW,false,owner);
    uint64_t abandoned=live_hub_open(hub,"BASE_A",boot,0,"CAMERA_1",HUB_RAW,true,owner);
    assert(viewer&&abandoned&&talking(media));
    unsigned kind;uint32_t epoch;uint8_t data[64];uint64_t until=myvava_millis()+5300;
    /* One reader stays active while the abandoned talker's lease expires. */
    do{assert(live_hub_read(hub,viewer,data,sizeof(data),&kind,&epoch)==0);poll(NULL,0,20);}while(myvava_millis()<until);
    assert(live_hub_read(hub,abandoned,data,sizeof(data),&kind,&epoch)==-1);
    assert(!talking(media));
    uint64_t replacement=live_hub_open(hub,"BASE_A",boot,0,"CAMERA_1",HUB_RAW,true,owner);
    assert(replacement&&talking(media));
    live_hub_close(hub,abandoned);
    assert(talking(media)); /* A late close cannot turn off the new talker. */
    live_hub_close(hub,replacement);assert(!talking(media));
    uint8_t changed[16]={2};mvm_store_device(media,"BASE_A",changed);
    until=myvava_millis()+1000;
    while(live_hub_read(hub,viewer,data,sizeof(data),&kind,&epoch)==0){assert(myvava_millis()<until);poll(NULL,0,10);}
    live_hub_close(hub,viewer);empty(hub);
    mvm_store_device(media,"BASE_A",boot);
    for(unsigned cycle=0;cycle<20;++cycle){
        mvm_store_device(media,"BASE_A",boot);
        uint64_t ids[4];
        for(unsigned slot=0;slot<4;++slot){ids[slot]=live_hub_open(hub,"BASE_A",boot,slot,"CAMERA_1",HUB_RAW,false,owner);assert(ids[slot]);}
        for(unsigned slot=0;slot<4;++slot)live_hub_close(hub,ids[slot]);
        empty(hub);
    }
    live_hub_free(hub);mvm_store_free(media);return 0;
}
