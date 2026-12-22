#include "local_station.h"
#include "policy.h"
#include <errno.h>
#include <time.h>
#include <poll.h>
#include <pthread.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

/* All journal access stays on the management thread. The camera thread owns
 * the sockets and settings. The spool, file and media queues are thread safe. */
static struct local_camera camera;
static pthread_t worker;
static struct task_store *journal;
static struct mvm_store *media;
static struct file_store *files;
static uint8_t epoch[16],boot[16];
static struct task pending;
static uint64_t next_event, next_control, next_lease, file_cookie, file_deadline;
static bool file_offer, control_pending;

bool local_option(struct local_options *o, const char *key, char *value) {
    if (!*value) return false;
    if (!strcmp(key,"--camera-state-dir")) { o->state_dir=value; return true; }
    if (!strcmp(key,"--camera-bind")) { o->bind=value; return true; }
    static char *const allowed[]={"--control-port","--media-port","--alive-port","--neighbor-file",
        "--pair-camera-mac","--rtsp-port","--rtsp-bind","--rtsp-auth-file","--record-dir",
        "--record-keyring","--record-encrypt","--nas-mount","--continuous-quality",
        "--record-max-mb","--time-offset-seconds","--storage-mount"};
    for (unsigned i=0;i<sizeof(allowed)/sizeof(*allowed);++i) {
        if (strcmp(key,allowed[i])) continue;
        if (o->count>=48) return false;
        if (!o->count) o->count=1;
        o->args[o->count++]=allowed[i];
        o->args[o->count++]=value;
        return true;
    }
    return false;
}
static bool private_dir(const char *path) {
    struct stat st;
    return (!mkdir(path,0700)||errno==EEXIST) && !lstat(path,&st) && S_ISDIR(st.st_mode) &&
           st.st_uid==geteuid() && !(st.st_mode&0077);
}
/* The original Mac preview had no policy store. Import just a completed,
 * MAC-bound registration, retaining manual PIR control. Never touch the source
 * or merge into an existing deployment. Publish the registry last. */
bool local_import_preview(const char *from,const char *to) {
    struct registration reg[VAVA_SLOTS]={0};
    struct policy policy[VAVA_SLOTS];
    struct stat st;
    char path[1024];
    if (lstat(from,&st) || !S_ISDIR(st.st_mode) || st.st_uid!=geteuid() || (st.st_mode&0077) ||
        snprintf(path,sizeof(path),"%s/registry.bin",from)>=(int)sizeof(path) ||
        lstat(path,&st) || !S_ISREG(st.st_mode) || st.st_uid!=geteuid() || (st.st_mode&0077) ||
        snprintf(path,sizeof(path),"%s/policies.bin",from)>=(int)sizeof(path) ||
        !lstat(path,&st) || errno!=ENOENT || registry_load(from,reg)) return false;
    unsigned count=0;
    for (unsigned i=0;i<VAVA_SLOTS;++i) {
        policy_daily_default(&policy[i]);
        if (!reg[i].stage) continue;
        if (reg[i].stage!=3 || !reg[i].mac[0]) return false;
        policy[i].mode=ARM_OFF;
        policy[i].managed=false;
        ++count;
    }
    if (!count || mkdir(to,0700)) return false;
    return !policy_save(to,reg,policy) && !registry_save(to,reg);
}
bool local_paths(struct local_options *o,const char *root,const char **archive) {
    if (o->state_dir) {
        if (snprintf(o->state,sizeof(o->state),"%s",o->state_dir)>=(int)sizeof(o->state)) return false;
    } else if (snprintf(o->state,sizeof(o->state),"%s/cameras",root)>=(int)sizeof(o->state)) return false;
    if (snprintf(o->events,sizeof(o->events),"%s/events",o->state)>=(int)sizeof(o->events)) return false;
    if (!*archive) {
        if (snprintf(o->archive,sizeof(o->archive),"%s/archive",root)>=(int)sizeof(o->archive)) return false;
        *archive=o->archive;
    }
    if (!private_dir(o->state)) return false;
    /* A bare preview registry predates policy persistence. Starting it in
     * place would silently arm PIR on the next connection. */
    char reg[1024],pol[1024];
    struct stat st;
    if (snprintf(reg,sizeof(reg),"%s/registry.bin",o->state)>=(int)sizeof(reg) ||
        snprintf(pol,sizeof(pol),"%s/policies.bin",o->state)>=(int)sizeof(pol)) return false;
    if (!lstat(reg,&st)) {
        if (!S_ISREG(st.st_mode) || lstat(pol,&st) || !S_ISREG(st.st_mode)) {
            fprintf(stderr,"local registry requires a policy store; use --import-preview for a standalone preview directory\n");
            return false;
        }
    } else if (errno!=ENOENT) return false;
    return private_dir(o->events) && private_dir(*archive);
}
bool local_start(struct local_options *o,const char *program,const char *archive,const uint8_t e[16],
                 const uint8_t b[16],struct task_store *tasks,struct mvm_store *streams,struct file_store *storage) {
    journal=tasks; media=streams; files=storage;
    memcpy(boot,b,16); memcpy(epoch,e,16);
    if (!task_new_boot(journal,epoch,LOCAL_STATION_ID,boot)) return false;
    camera.archive=archive;
    o->args[0]=(char *)program;
    if (!o->count) o->count=1;
    char *fixed[]={"--state-dir",o->state,"--event-dir",o->events,"--local-pairing","1",
                   "--bind",(char *)(o->bind?o->bind:"0.0.0.0")};
    for (unsigned i=0;i<sizeof(fixed)/sizeof(*fixed);++i) o->args[o->count++]=fixed[i];
    if (time(NULL)>=1609459200) o->args[o->count++]="--clock-valid";
    o->args[o->count]=NULL;
    if (camera_prepare((int)o->count,o->args,&camera)) return false;
    mvm_store_device(media,LOCAL_STATION_ID,boot);
    atomic_store(&camera.pulse,myvava_millis());
    if (!pthread_create(&worker,NULL,camera_run,NULL)) return true;
    camera_close();
    return false;
}

void local_refresh(void) {
    atomic_store(&camera.snapshot_requested,true);
}
void local_submitted(void) {
    control_pending=true;
}
static bool save_completion(uint64_t now) {
    if (!camera.length) return task_expire(journal,epoch,now);
    struct task result=pending;
    result.result=(uint8_t *)camera.result;
    result.received=result.result_size=(uint32_t)camera.length;
    return task_save_result(journal,&result) &&
           task_confirm_result(journal,epoch,LOCAL_STATION_ID,boot,pending.id,result.result_size);
}
static bool commands(uint64_t now,char *snapshot,uint64_t *snapshot_at) {
    if (atomic_load(&camera.snapshot_ready)) {
        if (camera.snapshot_at>=*snapshot_at) {
            strcpy(snapshot,camera.snapshot);
            *snapshot_at=camera.snapshot_at;
        }
        atomic_store(&camera.snapshot_ready,false);
    }
    if (now<next_control) return true;
    int phase=atomic_load(&camera.phase);
    if (phase==CAMERA_DONE) {
        /* A failed commit leaves the same finished request here for retry.
         * Never dispatch a completed camera mutation twice. */
        if (!save_completion(now)) return false;
        if (camera.length && !strcmp(pending.command,"status")) {
            memcpy(snapshot,camera.result,camera.length);
            snapshot[camera.length]=0;
            *snapshot_at=now;
        }
        task_clear(&pending);
        atomic_store(&camera.phase,CAMERA_IDLE);
        next_control=0;
    } else if (phase!=CAMERA_IDLE) return true;
    if (!control_pending) return true;
    int found=task_pending(journal,epoch,LOCAL_STATION_ID,&pending);
    if (found<0) return false;
    if (!found) { control_pending=false; return true; }
    if (pending.expires<=now) {
        task_clear(&pending);
        return task_expire(journal,epoch,now);
    }
    if (pending.state!=QUEUED || memcmp(pending.boot,boot,16) || !task_dispatch(journal,&pending)) {
        task_clear(&pending);
        return false;
    }
    control_pending=false;
    strcpy(camera.command,pending.command);
    camera.expires=pending.expires;
    atomic_store(&camera.phase,CAMERA_QUEUED);
    return true;
}

static void events(uint64_t now,unsigned limit) {
    if (now<next_event) return;
    uint8_t data[MYVAVA_EVENT_SIZE];
    struct myvava_event event;
    if (!myvava_events_peek(camera.events,data)) { next_event=now+40; return; }
    if (!myvava_event_decode(data,sizeof(data),&event) ||
        event_store_put(journal,LOCAL_STATION_ID,data,limit)!=1) {
        next_event=now+1000;
        return;
    }
    myvava_events_ack(camera.events,event.origin,event.sequence);
    next_event=now+20;
}
static void archive_tick(uint64_t now) {
    const struct myvava_file_channel *ch=camera.files;
    uint64_t cookie;
    uint8_t ack[33],data[MYVAVA_FILE_PAYLOAD_MAX];
    struct myvava_message m;
    while (file_store_poll(files,&cookie,&m,ack)) {
        if (!file_deadline || cookie!=file_cookie) continue;
        m.file_batch=file_offer;
        ch->reply(ch->arg,&m);
        file_deadline=0;
    }
    if (file_deadline && now>=file_deadline) {
        ch->reset(ch->arg);
        file_deadline=0;
    }
    if (file_deadline || !ch->peek(ch->arg,&m,data)) return;
    file_offer=m.type==MYVAVA_FILE_OFFER;
    if (file_store_submit(files,++file_cookie,LOCAL_STATION_ID,&m)) file_deadline=now+10000;
    else ch->reset(ch->arg);
}
static void media_tick(uint64_t now) {
    struct myvava_message m;
    uint8_t data[MYVAVA_CHUNK];
    if (now>=next_lease) {
        mvm_client_poll(camera.media,&m);
        memcpy(m.boot,boot,16);
        size_t n=mvm_store_control_version(media,LOCAL_STATION_ID,&m,data,true);
        if (!mvm_client_control_version(camera.media,data,n,true)) mvm_client_reset(camera.media);
        next_lease=now+40;
    }
    /* Bounded work per iteration, including when several cameras send IDRs. */
    for (unsigned i=0;i<512 && mvm_client_peek(camera.media,&m,data);++i) {
        memcpy(m.boot,boot,16);
        (void)mvm_store_frame(media,LOCAL_STATION_ID,&m);
    }
}
bool local_process(uint64_t *seen,char *snapshot,uint64_t *snapshot_at,unsigned limit,int listener) {
    if (atomic_load(&camera.exited)) return false;
    uint64_t pulse=atomic_load(&camera.pulse);
    if (pulse!=*seen) {
        *seen=pulse;
        mvm_store_device(media,LOCAL_STATION_ID,boot);
    }
    uint64_t now=myvava_millis();
    media_tick(now);
    events(now,limit);
    archive_tick(now);
    if (!commands(now,snapshot,snapshot_at)) next_control=now+1000;
    struct pollfd fd={.fd=listener,.events=POLLIN};
    return poll(&fd,1,file_deadline?1:10)>=0 || errno==EINTR;
}
void local_stop(void) {
    atomic_store(&camera.stop,true);
    pthread_join(worker,NULL);
    if (atomic_load(&camera.phase)==CAMERA_DONE && !save_completion(myvava_millis()))
        fprintf(stderr,"camera result unavailable at shutdown; check task history before retrying\n");
    task_clear(&pending);
    camera_close();
}
