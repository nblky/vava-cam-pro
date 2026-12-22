#include "video_transcode.h"
#include <stdlib.h>
#include <string.h>
#if VAVA_LIVE_AV
#include <libavcodec/avcodec.h>
#include <libavutil/opt.h>
#include <libswscale/swscale.h>
struct video_transcode {AVCodecContext *decoder,*encoder;struct SwsContext *scale;AVFrame *frame;struct mvm_sample *sample;video_output output;void *arg;uint64_t generation,last_key;uint32_t epoch;unsigned width,height;};
bool video_transcode_available(void){return avcodec_find_encoder_by_name("libx264")!=NULL;}
struct video_transcode *video_transcode_new(unsigned quality,video_output output,void *arg){
    if(quality<1||quality>2)return NULL;struct video_transcode *t=calloc(1,sizeof(*t));if(!t)return NULL;t->width=quality==1?1280:640;t->height=quality==1?720:360;t->output=output;t->arg=arg;
    t->decoder=avcodec_alloc_context3(avcodec_find_decoder(AV_CODEC_ID_H264));t->encoder=avcodec_alloc_context3(avcodec_find_encoder_by_name("libx264"));t->frame=av_frame_alloc();t->sample=malloc(sizeof(*t->sample)+MVM_FRAME_MAX);if(!t->decoder||!t->encoder||!t->encoder->codec||!t->frame||!t->sample)goto fail;
    t->decoder->thread_count=1;t->encoder->width=(int)t->width;t->encoder->height=(int)t->height;t->encoder->pix_fmt=AV_PIX_FMT_YUV420P;t->encoder->time_base=(AVRational){1,1000};t->encoder->framerate=(AVRational){15,1};t->encoder->bit_rate=quality==1?1000000:280000;t->encoder->rc_max_rate=t->encoder->bit_rate;t->encoder->rc_buffer_size=(int)t->encoder->bit_rate;t->encoder->gop_size=30;t->encoder->max_b_frames=0;t->encoder->thread_count=1;
    av_opt_set(t->encoder->priv_data,"preset","veryfast",0);av_opt_set(t->encoder->priv_data,"tune","zerolatency",0);av_opt_set(t->encoder->priv_data,"x264-params","repeat-headers=1:annexb=1:scenecut=0",0);
    if(avcodec_open2(t->decoder,t->decoder->codec,NULL)<0||avcodec_open2(t->encoder,t->encoder->codec,NULL)<0)goto fail;
    t->frame->format=AV_PIX_FMT_YUV420P;t->frame->width=(int)t->width;t->frame->height=(int)t->height;if(av_frame_get_buffer(t->frame,32)<0)goto fail;return t;
fail:video_transcode_free(t);return NULL;
}
bool video_transcode_push(struct video_transcode *t,const struct mvm_sample *s){
    if(!t||!s||!s->size||s->size>MVM_FRAME_MAX)return false;if(s->audio){if(!t->generation)return true;struct mvm_sample *a=t->sample;*a=*s;a->epoch=1;memcpy(a->data,s->data,s->size);return t->output(t->arg,a);}
    if(t->generation&&s->generation!=t->generation)return false;if(!t->generation&&!s->key)return true;t->generation=s->generation;
    AVPacket *p=av_packet_alloc();AVFrame *f=av_frame_alloc();if(!p||!f){av_packet_free(&p);av_frame_free(&f);return false;}bool ok=av_new_packet(p,(int)s->size)>=0;if(ok){memcpy(p->data,s->data,s->size);p->pts=p->dts=(int64_t)s->timestamp;ok=avcodec_send_packet(t->decoder,p)>=0;}av_packet_unref(p);int result=0;
    while(ok&&(result=avcodec_receive_frame(t->decoder,f))>=0){
        t->scale=sws_getCachedContext(t->scale,f->width,f->height,(enum AVPixelFormat)f->format,(int)t->width,(int)t->height,AV_PIX_FMT_YUV420P,SWS_FAST_BILINEAR,NULL,NULL,NULL);
        if(!t->scale||av_frame_make_writable(t->frame)<0||sws_scale(t->scale,(const uint8_t *const *)f->data,f->linesize,0,f->height,t->frame->data,t->frame->linesize)!=(int)t->height){ok=false;break;}
        t->frame->pts=f->pts==AV_NOPTS_VALUE?(int64_t)s->timestamp:f->pts;t->frame->pict_type=(!t->last_key||s->timestamp-t->last_key>=2000)?AV_PICTURE_TYPE_I:AV_PICTURE_TYPE_NONE;if(t->frame->pict_type==AV_PICTURE_TYPE_I)t->last_key=s->timestamp;
        if(avcodec_send_frame(t->encoder,t->frame)<0){ok=false;break;}int r;while((r=avcodec_receive_packet(t->encoder,p))>=0){if(p->size<=0||(unsigned)p->size>MVM_FRAME_MAX||p->pts<0){ok=false;break;}struct mvm_sample *out=t->sample;*out=*s;out->timestamp=(uint64_t)p->pts;out->epoch=1;out->key=(p->flags&AV_PKT_FLAG_KEY)!=0;out->size=(size_t)p->size;memcpy(out->data,p->data,out->size);ok=t->output(t->arg,out);av_packet_unref(p);if(!ok)break;}if(r!=AVERROR(EAGAIN)&&r!=AVERROR_EOF)ok=false;av_frame_unref(f);
    }
    av_packet_free(&p);av_frame_free(&f);return ok&&(result==AVERROR(EAGAIN)||result==AVERROR_EOF);
}
void video_transcode_free(struct video_transcode *t){if(!t)return;avcodec_free_context(&t->decoder);avcodec_free_context(&t->encoder);av_frame_free(&t->frame);sws_freeContext(t->scale);free(t->sample);free(t);}
#else
struct video_transcode {int unused;};
bool video_transcode_available(void){return false;}
struct video_transcode *video_transcode_new(unsigned quality,video_output output,void *arg){(void)quality;(void)output;(void)arg;return NULL;}
bool video_transcode_push(struct video_transcode *t,const struct mvm_sample *s){(void)t;(void)s;return false;}
void video_transcode_free(struct video_transcode *t){free(t);}
#endif
