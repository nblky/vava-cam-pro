#ifndef VAVA_LOCAL_STATION_H
#define VAVA_LOCAL_STATION_H
#include "local_camera.h"
#include "file_store.h"
#include "media_store.h"
#include "task_store.h"

#define LOCAL_STATION_ID "local"
struct local_options {
    char *args[64];
    unsigned count;
    char state[1024], events[1024], archive[1024];
    const char *state_dir, *bind;
};
bool local_import_preview(const char *, const char *);
bool local_option(struct local_options *, const char *, char *);
bool local_paths(struct local_options *, const char *, const char **);
bool local_start(struct local_options *, const char *, const char *, const uint8_t [16],
                 const uint8_t [16], struct task_store *, struct mvm_store *, struct file_store *);
bool local_process(uint64_t *, char *, uint64_t *, unsigned, int);
void local_refresh(void);
void local_submitted(void);
void local_stop(void);
#endif
