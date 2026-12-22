#ifndef VAVA_VIDEO_TRANSCODE_H
#define VAVA_VIDEO_TRANSCODE_H
#include "media_store.h"
struct video_transcode;
typedef bool (*video_output)(void *,const struct mvm_sample *);
bool video_transcode_available(void);
struct video_transcode *video_transcode_new(unsigned quality,video_output,void *);
bool video_transcode_push(struct video_transcode *,const struct mvm_sample *);
void video_transcode_free(struct video_transcode *);
#endif
