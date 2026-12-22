#ifndef VAVA_EXTERNAL_COPY_H
#define VAVA_EXTERNAL_COPY_H
#include "file_store.h"
#include "nvr_store.h"
struct external_copy;
struct external_copy *external_copy_open(const char *,struct file_store *,struct nvr_store *);
void external_copy_close(struct external_copy *);
bool external_copy_available(void);
bool external_copy_status(struct external_copy *,const char *,char *,size_t);
int external_copy_configure(struct external_copy *,const char *,unsigned,const char *,const char *,bool,bool);
#endif
