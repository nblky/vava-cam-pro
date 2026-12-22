#ifndef VAVA_LOCAL_CAMERA_H
#define VAVA_LOCAL_CAMERA_H
#include "myvava.h"
#include <stdatomic.h>

/* One producer (server loop), one consumer (camera loop). Publishing a request
 * transfers ownership of the command/result buffers until CAMERA_DONE. */
enum camera_phase { CAMERA_IDLE, CAMERA_QUEUED, CAMERA_BUSY, CAMERA_DONE };
struct local_camera {
    atomic_bool stop, exited;
    /* HA reads the camera loop's RAM state, without a durable control job. */
    atomic_bool snapshot_requested, snapshot_ready;
    char snapshot[MYVAVA_RESULT_MAX];
    uint64_t snapshot_at;
    atomic_uint_fast64_t pulse;
    atomic_int phase;
    char command[MYVAVA_COMMAND_MAX + 1], result[MYVAVA_RESULT_MAX];
    size_t length;
    uint64_t expires;
    const char *archive;
    struct myvava_events *events;
    struct mvm_client *media;
    const struct myvava_file_channel *files;
};
int camera_prepare(int argc, char **argv, struct local_camera *camera);
void *camera_run(void *arg);
void camera_close(void);
int nas_admin_main(int, char **);
int nas_copy_main(int, char **);
#endif
