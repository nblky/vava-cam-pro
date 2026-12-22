#include "live_hub.h"
#include "live_mux.h"
#include "nvr_store.h"
#include "json.h"
#undef NDEBUG
#include <assert.h>
#include <poll.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
static const char owner[]="0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";
static uint8_t boot[16]={1};
static uint32_t u32(const uint8_t *p){return (uint32_t)p[0]<<24|(uint32_t)p[1]<<16|(uint32_t)p[2]<<8|p[3];}
static void p32(uint8_t *p,uint32_t n){p[0]=(uint8_t)(n>>24);p[1]=(uint8_t)(n>>16);p[2]=(uint8_t)(n>>8);p[3]=(uint8_t)n;}
static bool lookup(void *arg,const char *d,uint8_t b[16]){(void)arg;if(strcmp(d,"BASE_A"))return false;memcpy(b,boot,16);return true;}
static void drain(struct live_hub *h,uint64_t id,FILE *f){uint8_t *data=malloc(1024*1024);assert(data);unsigned kind;uint32_t epoch;int n;while((n=live_hub_read(h,id,data,1024*1024,&kind,&epoch))>0){uint8_t header[16]={0};memcpy(header,"MVL2",4);header[4]=(uint8_t)kind;p32(header+8,epoch);p32(header+12,(uint32_t)n);assert(fwrite(header,1,16,f)==16&&fwrite(data,1,(size_t)n,f)==(size_t)n);}assert(n==0);free(data);}
int main(int argc,char **argv){
    assert(argc==3);char path[4096];FILE *input=fopen(argv[1],"rb");assert(input);struct mvm_store *m=mvm_store_new();assert(m);mvm_store_device(m,"BASE_A",boot);struct live_hub *h=live_hub_new(m,true);assert(h);
    struct record_vault *v=record_vault_open(argv[2]);assert(v&&record_vault_setup(v,"test password is long")==200);assert(record_vault_unlock(v,owner,"test password is long")==200);
    snprintf(path,sizeof(path),"%s/nvr",argv[2]);struct nvr_store *n=nvr_store_open(path,512u*1024*1024,h,v,lookup,NULL);assert(n);assert(!nvr_store_open(path,512u*1024*1024,h,v,lookup,NULL));
    assert(nvr_store_configure(n,"BASE_A","CAMERA_1",0,0,true,true)==200);assert(nvr_store_configure(n,"BASE_A","CAMERA_1",0,0,true,true)==409);assert(nvr_store_forget(n,"BASE_A","CAMERA_1",1)==409);
    uint64_t ids[4];FILE *out[4];for(unsigned i=0;i<3;++i){ids[i]=live_hub_open(h,"BASE_A",boot,0,"CAMERA_1",i,i==0,owner);assert(ids[i]);snprintf(path,sizeof(path),"%s/profile-%u.mvl",argv[2],i);out[i]=fopen(path,"wb");assert(out[i]);}ids[3]=0;out[3]=NULL;uint64_t slow=live_hub_open(h,"BASE_A",boot,0,"CAMERA_1",0,false,owner);assert(slow);unsigned switched=0;
    assert(!live_hub_open(h,"BASE_A",boot,0,"WRONG_CAMERA",0,false,owner));assert(!live_hub_open(h,"BASE_A",boot,0,"CAMERA_1",0,true,owner));assert(live_hub_quality(h,"BASE_A",ids[1],"ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff",0)==403);
    uint8_t control[MYVAVA_CHUNK];struct myvava_message request={0};memcpy(request.boot,boot,16);assert(mvm_store_control_version(m,"BASE_A",&request,control,true)==MVM_CONTROL);uint64_t lease=mvm_u64(control);assert(lease&&control[42]==1);
    uint8_t header[18],packet[MYVAVA_CHUNK];uint64_t seq=0;unsigned samples=0;char stats[4096];
    while(fread(header,1,18,input)==18){uint32_t size=u32(header+14);uint8_t *data=malloc(size);assert(data&&fread(data,1,size,input)==size);uint64_t timestamp=mvm_u64(header+6);memset(packet,0,32);mvm_p64(packet,++seq);mvm_p64(packet+8,timestamp);mvm_p64(packet+16,1);packet[25]=header[0];packet[26]=header[1];packet[30]=1;packet[31]=2;
        struct myvava_message msg={.type=MYVAVA_MEDIA_FRAME,.id=lease,.data=packet,.total=size};memcpy(msg.boot,boot,16);for(uint32_t offset=0;offset<size;offset+=MVM_FRAGMENT){uint32_t k=size-offset;if(k>MVM_FRAGMENT)k=MVM_FRAGMENT;msg.offset=offset;msg.length=(uint16_t)(32+k);memcpy(packet+32,data+offset,k);assert(mvm_store_frame(m,"BASE_A",&msg));}free(data);poll(NULL,0,12);
        if(!ids[3]&&timestamp>=30000){ids[3]=live_hub_open(h,"BASE_A",boot,0,"CAMERA_1",0,false,owner);assert(ids[3]);snprintf(path,sizeof(path),"%s/profile-late.mvl",argv[2]);out[3]=fopen(path,"wb");assert(out[3]);}
        if(ids[3]&&timestamp>=60000&&switched==0){assert(live_hub_quality(h,"BASE_A",ids[3],owner,1)==200);++switched;}if(ids[3]&&timestamp>=90000&&switched==1){assert(live_hub_quality(h,"BASE_A",ids[3],owner,2)==200);++switched;}
        for(unsigned i=0;i<4;++i)if(ids[i])drain(h,ids[i],out[i]);++samples;
    }assert(samples>100&&switched==2);unsigned dead_kind;uint32_t dead_epoch;assert(live_hub_read(h,slow,packet,sizeof(packet),&dead_kind,&dead_epoch)==-1);live_hub_close(h,slow);for(unsigned wait=0;wait<40;++wait){poll(NULL,0,20);for(unsigned i=0;i<4;++i)if(ids[i])drain(h,ids[i],out[i]);}
    assert(live_hub_stats(h,stats,sizeof(stats))&&strstr(stats,"\"sources\":1"));assert(nvr_store_configure(n,"BASE_A","CAMERA_1",0,1,false,true)==200);poll(NULL,0,200);assert(nvr_store_settings(n,"BASE_A",stats,sizeof(stats)));fprintf(stderr,"NVR settings: %s\n",stats);assert(nvr_store_list(n,"BASE_A",NULL,0,0,0,stats,sizeof(stats)));fprintf(stderr,"NVR list: %s\n",stats);assert(strstr(stats,"committed"));
    /* Removing a stopped configuration keeps its indexed recordings and never reuses its revision. */
    int forgotten=409;for(unsigned i=0;i<20&&forgotten==409;++i){poll(NULL,0,50);forgotten=nvr_store_forget(n,"BASE_A","CAMERA_1",2);}assert(forgotten==200);
    assert(nvr_store_configure(n,"BASE_A","CAMERA_1",0,0,false,true)==200);assert(nvr_store_configure(n,"BASE_A","CAMERA_1",0,2,true,true)==409);
    assert(nvr_store_forget(n,"BASE_A","CAMERA_1",3)==200);assert(nvr_store_settings(n,"BASE_A",path,sizeof(path))&&strstr(path,"\"cameras\":[]")&&strstr(path,"\"quota_scope\":\"server\""));
    snprintf(path,sizeof(path),"%s/list.json",argv[2]);FILE *list=fopen(path,"wb");assert(list);fputs(stats,list);fclose(list);
    struct json_doc doc;char idhex[17];assert(json_parse(&doc,stats));int rows=json_field(&doc,0,"records"),row=rows+1;assert(json_text(&doc,json_field(&doc,row,"id"),idhex,sizeof(idhex)));uint8_t idraw[8];assert(myvava_unhex(idhex,idraw,8));uint64_t id=mvm_u64(idraw),bytes;bool encrypted;struct nvr_reader *r=nvr_store_acquire(n,"BASE_A",id,owner,&bytes,&encrypted);assert(r&&encrypted);assert(nvr_store_delete(n,"BASE_A",id)==409);uint8_t ts[188];assert(nvr_store_read(r,0,ts,sizeof(ts))==188&&ts[0]==0x47);nvr_store_release(r);assert(nvr_store_delete(n,"BASE_A",id)==200);
    for(unsigned i=0;i<4;++i){live_hub_close(h,ids[i]);fclose(out[i]);}nvr_store_stop(n);poll(NULL,0,100);assert(live_hub_stats(h,stats,sizeof(stats))&&strstr(stats,"\"sources\":0"));live_hub_free(h);record_vault_close(v);mvm_store_free(m);fclose(input);return 0;
}
