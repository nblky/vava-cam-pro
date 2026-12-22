// SPDX-License-Identifier: MIT
/* Run the real RAM program on regular files under a private temporary cwd.
 * No forwarding of device names or ioctl requests to the host. */
#define _GNU_SOURCE
#include <fcntl.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <unistd.h>

static int nor_fd = -1, writing;

static int test_open(const char *path, int flags)
{
    if (!strcmp(path, "/dev/hs03-update")) {
        writing = flags == O_RDWR;
        return nor_fd = open("nor", flags | O_NOFOLLOW);
    }
    if (flags == O_RDONLY && !strcmp(path, "/blocks"))
        return open("blocks", O_RDONLY | O_NOFOLLOW);
    if (flags == O_RDONLY && !strcmp(path, "/checked.plan"))
        return open("checked.plan", O_RDONLY | O_NOFOLLOW);
    return -1;
}

static int test_ioctl(int fd, unsigned cmd, void *dst)
{
    static unsigned pass;
    if (fd != nor_fd) return -1;
    if (cmd == 0x4801) {
        memcpy(dst, "\xc2\x20\x17\x40", 4);
        if (++pass == 2 && getenv("HS03_TEST_SECOND_ID"))
            ((unsigned char *)dst)[0] ^= 1;
        return 0;
    }
    if (cmd != 0x4802) return -1;
    int guard = open("guard", O_RDONLY | O_NOFOLLOW);
    if (guard < 0) return -1;
    ssize_t n = read(guard, dst, 784);
    return close(guard) || n != 784;
}

static ssize_t test_pread(int fd, void *dst, size_t n, off_t pos)
{
    ssize_t got = pread(fd, dst, n, pos);
    /* A bad last byte of the last page must fail the entire block. */
    if (writing && fd == nor_fd && got > 0 && !((pos + got) % 65536) && getenv("HS03_TEST_READBACK"))
        ((unsigned char *)dst)[got - 1] ^= 1;
    return got;
}

#define open test_open
#define ioctl test_ioctl
#define pread test_pread
#include "one_program.c"
