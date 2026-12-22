#ifndef MYVAVA_MP4_ARCHIVE_H
#define MYVAVA_MP4_ARCHIVE_H
#include "files.h"
#include <sys/types.h>
typedef ssize_t (*mp4_archive_reader)(void *,uint32_t offset,void *,size_t);
/* Converts only TS produced by our recorder. Caller verifies source digest and
 * publishes destination atomically after success. Uses bounded <4 MiB scratch;
 * no decoder or plaintext temporary file. The reader can authenticate/decrypt
 * blocks directly; both conversion passes also verify the plaintext digest.
 * Per-track media time starts at zero; empty edits retain delayed track starts
 * and finite movie/track durations come from the actual final sample ends. */
bool mp4_archive(mp4_archive_reader,void *source,int destination,const struct myvava_file *);
#endif
