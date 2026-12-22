#ifndef VAVA_NVR_STORE_H
#define VAVA_NVR_STORE_H
#include "live_hub.h"
#include "record_vault.h"
struct nvr_store;
struct nvr_reader;
typedef bool (*nvr_device_boot)(void *,const char *,uint8_t [16]);
struct nvr_store *nvr_store_open(const char *directory,uint64_t quota,struct live_hub *,struct record_vault *,nvr_device_boot,void *);
void nvr_store_stop(struct nvr_store *);
int nvr_store_forget(struct nvr_store *,const char *,const char *,unsigned revision);
int nvr_store_configure(struct nvr_store *,const char *device,const char *serial,unsigned slot,unsigned revision,bool enabled,bool encrypted);
bool nvr_store_settings(struct nvr_store *,const char *device,char *,size_t);
bool nvr_store_list(struct nvr_store *,const char *device,const char *serial,uint64_t before,uint64_t from,uint64_t to,char *,size_t);
bool nvr_store_timeline(struct nvr_store *,const char *,const char *,uint64_t from,uint64_t to,char *,size_t);
bool nvr_store_info(struct nvr_store *,const char *device,uint64_t id,char *,size_t);
struct nvr_reader *nvr_store_acquire(struct nvr_store *,const char *device,uint64_t id,const char *token,uint64_t *bytes,bool *encrypted);
int nvr_store_read(struct nvr_reader *,uint64_t,void *,size_t);
bool nvr_store_next_object(struct nvr_store *,const char *,uint64_t since,uint64_t after,uint64_t *id);
/* Internal opaque backup only: never exposes plaintext or unlocks a key. */
struct nvr_reader *nvr_store_acquire_object(struct nvr_store *,const char *,uint64_t,int *fd);
void nvr_store_release(struct nvr_reader *);
int nvr_store_delete(struct nvr_store *,const char *device,uint64_t id);
#endif
