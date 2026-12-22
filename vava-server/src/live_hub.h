#ifndef VAVA_LIVE_HUB_H
#define VAVA_LIVE_HUB_H
#include "media_store.h"
struct live_hub;
#define HUB_RAW 3u
struct live_hub *live_hub_new(struct mvm_store *,bool transcode);
void live_hub_free(struct live_hub *);
/* Profiles 0/1/2 = 1080P source / 720P / 360P, 3 = internal raw samples.
 * Every subscriber has an independent bounded queue and authenticated owner. */
uint64_t live_hub_open(struct live_hub *,const char *device,const uint8_t boot[16],unsigned slot,const char *serial,unsigned profile,bool talk,const char *owner);
int live_hub_read(struct live_hub *,uint64_t,void *,size_t,unsigned *kind,uint32_t *epoch);
void live_hub_close(struct live_hub *,uint64_t);
int live_hub_quality(struct live_hub *,const char *,uint64_t,const char *,unsigned);
int live_hub_talk(struct live_hub *,const char *,uint64_t,const char *,const uint8_t *,size_t);
bool live_hub_stats(struct live_hub *,char *,size_t);
#endif
