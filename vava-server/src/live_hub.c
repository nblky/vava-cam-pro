#include "live_hub.h"
#include "live_mux.h"
#include "video_transcode.h"
#include <openssl/crypto.h>
#include <openssl/sha.h>
#include <pthread.h>
#include <poll.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define HUB_SOURCES 4u
#define HUB_SUBSCRIBERS 24u
#define HUB_BYTES (4u*1024u*1024u)
#define HUB_PACKETS 256u
struct packet {struct packet *next;unsigned kind;uint32_t epoch;size_t size;uint8_t data[];};
struct queue {struct packet *first,*last;size_t bytes;unsigned count;};
struct source;
struct profile {struct source *source;unsigned index;struct live_mux *mux;struct video_transcode *transcoder;struct queue header,gop;bool cached,failed,ready;uint64_t gop_at,frames;};
struct source {struct live_hub *hub;pthread_t thread;struct mvm_sample *sample;bool started,active,failed,clock;char device[64],serial[32],owner[65];uint8_t boot[16];unsigned slot;uint64_t lease,origin,generation;uint32_t epoch;struct profile profiles[3];};
struct subscriber {uint64_t id,seen;unsigned source,profile;uint32_t wire_epoch;bool failed,talk,waiting;uint8_t owner[32];struct queue queue;};
struct live_hub {pthread_mutex_t lock;bool stop,transcode;struct mvm_store *media;struct source sources[HUB_SOURCES];struct subscriber subscribers[HUB_SUBSCRIBERS];uint64_t dropped;};
static void clear(struct queue *q){while(q->first){struct packet *p=q->first;q->first=p->next;free(p);}memset(q,0,sizeof(*q));}
/* Called with the hub lock held. Revoke talk before a replacement can acquire it. */
static void subscriber_fail(struct live_hub *h,struct subscriber *s){if(s->talk)mvm_store_talk_enable(h->media,h->sources[s->source].lease,false);s->talk=false;s->failed=true;clear(&s->queue);}
static bool append(struct queue *q,unsigned kind,uint32_t epoch,const void *data,size_t n){if(n>HUB_BYTES-q->bytes||q->count==HUB_PACKETS)return false;struct packet *p=malloc(sizeof(*p)+n);if(!p)return false;p->next=NULL;p->kind=kind;p->epoch=epoch;p->size=n;if(n)memcpy(p->data,data,n);if(q->last)q->last->next=p;else q->first=p;q->last=p;q->bytes+=n;++q->count;return true;}
static bool copy(struct queue *dest,const struct queue *src){for(struct packet *p=src->first;p;p=p->next)if(!append(dest,p->kind,p->epoch,p->data,p->size))return false;return true;}
static bool seed(struct subscriber *s,struct profile *p){if(!p->cached||myvava_millis()-p->gop_at>5000)return true;return copy(&s->queue,&p->header)&&copy(&s->queue,&p->gop);}
static bool emit(void *arg,unsigned kind,uint32_t epoch,const uint8_t *data,size_t n){
    struct profile *p=arg;struct source *source=p->source;struct live_hub *h=source->hub;pthread_mutex_lock(&h->lock);
    unsigned index=(unsigned)(source-h->sources);
    if(kind==LIVE_GOP){clear(&p->gop);p->cached=true;p->gop_at=myvava_millis();for(unsigned i=0;i<HUB_SUBSCRIBERS;++i){struct subscriber *s=&h->subscribers[i];if(s->id&&!s->failed&&s->source==index&&s->profile==p->index&&s->waiting){if(!copy(&s->queue,&p->header))subscriber_fail(h,s);else s->waiting=false;}}pthread_mutex_unlock(&h->lock);return true;}
    if(kind==LIVE_CONFIG){clear(&p->header);clear(&p->gop);p->cached=false;for(unsigned i=0;i<HUB_SUBSCRIBERS;++i){struct subscriber *s=&h->subscribers[i];if(s->id&&s->source==index&&s->profile==p->index){clear(&s->queue);s->waiting=true;}}}
    if(kind==LIVE_CONFIG||kind==LIVE_INIT){if(!append(&p->header,kind,epoch,data,n)){p->failed=true;pthread_mutex_unlock(&h->lock);return false;}}
    if(kind==LIVE_MEDIA){if(p->cached&&(myvava_millis()-p->gop_at>5000||!append(&p->gop,kind,epoch,data,n))){clear(&p->gop);p->cached=false;}++p->frames;}
    for(unsigned i=0;i<HUB_SUBSCRIBERS;++i){struct subscriber *s=&h->subscribers[i];if(!s->id||s->failed||s->waiting||s->source!=index||s->profile!=p->index||kind==LIVE_CONFIG||kind==LIVE_INIT)continue;if(!append(&s->queue,kind,epoch,data,n)){subscriber_fail(h,s);++h->dropped;}}
    pthread_mutex_unlock(&h->lock);return true;
}
static bool transformed(void *arg,const struct mvm_sample *s){struct profile *p=arg;return live_mux_push(p->mux,s);}
static void profile_free(struct profile *p){live_mux_free(p->mux);video_transcode_free(p->transcoder);p->mux=NULL;p->transcoder=NULL;clear(&p->header);clear(&p->gop);p->cached=p->failed=p->ready=false;}
static void *source_worker(void *arg){
    struct source *s=arg;struct live_hub *h=s->hub;struct mvm_sample *sample=s->sample;
    for(;;){pthread_mutex_lock(&h->lock);if(h->stop){pthread_mutex_unlock(&h->lock);break;}bool needed[4]={0};uint64_t now=myvava_millis();unsigned index=(unsigned)(s-h->sources);
        for(unsigned i=0;i<HUB_SUBSCRIBERS;++i){struct subscriber *sub=&h->subscribers[i];if(sub->id&&sub->source==index&&!sub->failed){if(now-sub->seen>5000){subscriber_fail(h,sub);++h->dropped;}else needed[sub->profile]=true;}}
        if(s->active&&!needed[0]&&!needed[1]&&!needed[2]&&!needed[3]){mvm_store_close(h->media,s->lease);for(unsigned i=0;i<3;++i)profile_free(&s->profiles[i]);s->active=false;s->lease=0;}
        bool active=s->active&&!s->failed;uint64_t lease=s->lease;pthread_mutex_unlock(&h->lock);
        if(!active){poll(NULL,0,10);continue;}
        for(unsigned i=0;i<3;++i){struct profile *p=&s->profiles[i];pthread_mutex_lock(&h->lock);if(!needed[i]&&(p->mux||p->failed))profile_free(p);if(needed[i]&&!p->mux&&!p->failed){p->mux=live_mux_new(emit,p);if(i&&p->mux)p->transcoder=video_transcode_new(i,transformed,p);if(!p->mux||(i&&!p->transcoder))p->failed=true;}pthread_mutex_unlock(&h->lock);}
        int got=mvm_store_read_sample(h->media,lease,sample,MVM_FRAME_MAX);if(got<0){pthread_mutex_lock(&h->lock);s->failed=true;pthread_mutex_unlock(&h->lock);continue;}if(!got){poll(NULL,0,5);continue;}
        pthread_mutex_lock(&h->lock);for(unsigned i=0;i<HUB_SUBSCRIBERS;++i){struct subscriber *sub=&h->subscribers[i];if(sub->id&&!sub->failed&&sub->source==index&&sub->profile==HUB_RAW&&!append(&sub->queue,0,sample->epoch,sample,sizeof(*sample)+sample->size)){subscriber_fail(h,sub);++h->dropped;}}pthread_mutex_unlock(&h->lock);
        if(s->clock&&(sample->generation!=s->generation||sample->epoch!=s->epoch)){pthread_mutex_lock(&h->lock);s->failed=true;pthread_mutex_unlock(&h->lock);continue;}
        if(!s->clock&&!sample->audio&&sample->key){s->origin=sample->timestamp;s->generation=sample->generation;s->epoch=sample->epoch;s->clock=true;}
        for(unsigned i=0;i<3;++i){struct profile *p=&s->profiles[i];if(!needed[i]||p->failed||!p->mux)continue;if(!p->ready){if(sample->audio||!sample->key)continue;p->ready=true;}if(s->clock)live_mux_origin(p->mux,s->origin);if(!(i?video_transcode_push(p->transcoder,sample):live_mux_push(p->mux,sample))){pthread_mutex_lock(&h->lock);p->failed=true;pthread_mutex_unlock(&h->lock);}}
    }
    return NULL;
}
struct live_hub *live_hub_new(struct mvm_store *media,bool transcode){if(!media||!live_mux_available()||(transcode&&!video_transcode_available()))return NULL;struct live_hub *h=calloc(1,sizeof(*h));if(!h)return NULL;h->media=media;h->transcode=transcode;if(pthread_mutex_init(&h->lock,NULL)){free(h);return NULL;}for(unsigned i=0;i<HUB_SOURCES;++i){struct source *s=&h->sources[i];s->hub=h;s->sample=malloc(sizeof(*s->sample)+MVM_FRAME_MAX);if(!s->sample)goto fail;uint8_t random[32];if(!myvava_random(random,32))goto fail;myvava_hex(random,32,s->owner);for(unsigned q=0;q<3;++q){s->profiles[q].source=s;s->profiles[q].index=q;}if(pthread_create(&s->thread,NULL,source_worker,s))goto fail;s->started=true;}return h;
fail:live_hub_free(h);return NULL;}
void live_hub_free(struct live_hub *h){if(!h)return;pthread_mutex_lock(&h->lock);h->stop=true;pthread_mutex_unlock(&h->lock);for(unsigned i=0;i<HUB_SOURCES;++i){struct source *s=&h->sources[i];if(s->started)pthread_join(s->thread,NULL);free(s->sample);if(s->lease)mvm_store_close(h->media,s->lease);for(unsigned q=0;q<3;++q)profile_free(&s->profiles[q]);}for(unsigned i=0;i<HUB_SUBSCRIBERS;++i)clear(&h->subscribers[i].queue);pthread_mutex_destroy(&h->lock);free(h);}
uint64_t live_hub_open(struct live_hub *h,const char *device,const uint8_t boot[16],unsigned slot,const char *serial,unsigned profile,bool talk,const char *owner){
    if(!h||profile>3||slot>3||!myvava_id_valid(device)||!myvava_id_valid(serial)||strlen(serial)>31||!owner||strlen(owner)!=64||((profile==1||profile==2)&&!h->transcode))return 0;uint64_t id=0;pthread_mutex_lock(&h->lock);unsigned source=HUB_SOURCES,empty=HUB_SOURCES,entry=HUB_SUBSCRIBERS;for(unsigned i=0;i<HUB_SUBSCRIBERS;++i)if(!h->subscribers[i].id){entry=i;break;}if(entry==HUB_SUBSCRIBERS)goto done;
    for(unsigned i=0;i<HUB_SOURCES;++i){struct source *s=&h->sources[i];if(!s->active){if(empty==HUB_SOURCES)empty=i;}else if(!strcmp(s->device,device)&&s->slot==slot){if(s->failed||strcmp(s->serial,serial)||memcmp(s->boot,boot,16))goto done;source=i;break;}}
    if(source==HUB_SOURCES){if(empty==HUB_SOURCES)goto done;source=empty;struct source *s=&h->sources[source];uint64_t lease=mvm_store_open_frames(h->media,device,boot,slot,serial,false,s->owner);if(!lease)goto done;s->lease=lease;s->slot=slot;strcpy(s->device,device);strcpy(s->serial,serial);memcpy(s->boot,boot,16);s->failed=false;s->active=true;s->clock=false;mvm_store_source_lock(h->media,lease,true);}
    if(talk)for(unsigned i=0;i<HUB_SUBSCRIBERS;++i)if(h->subscribers[i].id&&h->subscribers[i].source==source&&h->subscribers[i].talk&&!h->subscribers[i].failed)goto done;
    if(!myvava_random((uint8_t *)&id,8)||!id){id=0;goto done;}struct subscriber *sub=&h->subscribers[entry];memset(sub,0,sizeof(*sub));sub->id=id;sub->seen=myvava_millis();sub->source=source;sub->profile=profile;sub->talk=talk;SHA256((const uint8_t *)owner,64,sub->owner);if(profile<3){struct profile *p=&h->sources[source].profiles[profile];sub->waiting=!p->cached||myvava_millis()-p->gop_at>5000;if(!seed(sub,p)){clear(&sub->queue);memset(sub,0,sizeof(*sub));id=0;}}if(talk&&id)mvm_store_talk_enable(h->media,h->sources[source].lease,true);
done:pthread_mutex_unlock(&h->lock);return id;
}
int live_hub_read(struct live_hub *h,uint64_t id,void *out,size_t cap,unsigned *kind,uint32_t *epoch){if(!h||!id||!out)return -1;int result=-1;pthread_mutex_lock(&h->lock);for(unsigned i=0;i<HUB_SUBSCRIBERS;++i){struct subscriber *s=&h->subscribers[i];if(s->id!=id)continue;struct source *source=&h->sources[s->source];if(s->failed||source->failed||(s->profile<3&&source->profiles[s->profile].failed)){subscriber_fail(h,s);break;}s->seen=myvava_millis();result=0;struct packet *p=s->queue.first;if(p){if(p->size>cap){subscriber_fail(h,s);break;}memcpy(out,p->data,p->size);*kind=p->kind;if(p->kind==LIVE_CONFIG&&s->profile<3){if(s->wire_epoch==UINT32_MAX){subscriber_fail(h,s);break;}++s->wire_epoch;}*epoch=s->profile==HUB_RAW?p->epoch:s->wire_epoch;result=(int)p->size;s->queue.first=p->next;if(!s->queue.first)s->queue.last=NULL;s->queue.bytes-=p->size;--s->queue.count;free(p);}break;}pthread_mutex_unlock(&h->lock);return result;}
void live_hub_close(struct live_hub *h,uint64_t id){if(!h)return;pthread_mutex_lock(&h->lock);for(unsigned i=0;i<HUB_SUBSCRIBERS;++i){struct subscriber *s=&h->subscribers[i];if(s->id!=id)continue;if(s->talk)mvm_store_talk_enable(h->media,h->sources[s->source].lease,false);clear(&s->queue);memset(s,0,sizeof(*s));break;}pthread_mutex_unlock(&h->lock);}
static struct subscriber *owned(struct live_hub *h,const char *device,uint64_t id,const char *owner){uint8_t hash[32];if(!owner||strlen(owner)!=64)return NULL;SHA256((const uint8_t *)owner,64,hash);for(unsigned i=0;i<HUB_SUBSCRIBERS;++i){struct subscriber *s=&h->subscribers[i];if(s->id==id&&!s->failed&&!strcmp(h->sources[s->source].device,device)&&!CRYPTO_memcmp(s->owner,hash,32))return s;}return NULL;}
int live_hub_quality(struct live_hub *h,const char *device,uint64_t id,const char *owner,unsigned quality){if(!h||quality>2)return 400;if(quality&&!h->transcode)return 501;pthread_mutex_lock(&h->lock);struct subscriber *s=owned(h,device,id,owner);int code=s&&s->profile<3?200:403;if(code==200&&s->profile!=quality){clear(&s->queue);s->profile=quality;s->seen=myvava_millis();struct profile *p=&h->sources[s->source].profiles[quality];s->waiting=!p->cached||myvava_millis()-p->gop_at>5000;if(!seed(s,p)){subscriber_fail(h,s);code=503;}}pthread_mutex_unlock(&h->lock);return code;}
int live_hub_talk(struct live_hub *h,const char *device,uint64_t id,const char *owner,const uint8_t *aac,size_t n){if(!h)return 503;pthread_mutex_lock(&h->lock);struct subscriber *s=owned(h,device,id,owner);int code=403;if(s&&s->talk){struct source *src=&h->sources[s->source];code=mvm_store_talk(h->media,device,src->lease,src->owner,aac,n);}pthread_mutex_unlock(&h->lock);return code;}
bool live_hub_stats(struct live_hub *h,char *out,size_t cap){if(!h)return false;pthread_mutex_lock(&h->lock);unsigned sources=0,subscribers=0;size_t queued=0,cached=0;for(unsigned i=0;i<HUB_SOURCES;++i){sources+=h->sources[i].active;for(unsigned q=0;q<3;++q)cached+=h->sources[i].profiles[q].header.bytes+h->sources[i].profiles[q].gop.bytes;}for(unsigned i=0;i<HUB_SUBSCRIBERS;++i){subscribers+=h->subscribers[i].id!=0;queued+=h->subscribers[i].queue.bytes;}int n=snprintf(out,cap,"{\"ok\":true,\"sources\":%u,\"subscribers\":%u,\"queued_bytes\":%zu,\"cached_bytes\":%zu,\"slow_consumers_closed\":%llu,\"transcode\":%s}",sources,subscribers,queued,cached,(unsigned long long)h->dropped,h->transcode?"true":"false");pthread_mutex_unlock(&h->lock);return n>0&&(size_t)n<cap;}
