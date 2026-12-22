// SPDX-License-Identifier: GPL-2.0-only
/* Scan once under the controller mutex, before publishing the device.
 * Only target CRCs come from the package. No ioctl may supply a write plan. */
static struct {
    u32 count;
    struct { u32 offset, before, after; } item[65];
} guard;

/* The sole allowed replacement for 02.conf is the known factory default:
 * little-endian CRC32 of 80 zero bytes, then the zero bytes, then erased NOR.
 * A CRC match alone cannot authorize arbitrary bytes in the pairing slot. */
static int empty_pair(const u8 *data)
{
    static const u8 record[84] = {0xe6, 0x18, 0x23, 0x8e};
    return !memcmp(data, record, sizeof(record)) &&
           !memchr_inv(data + sizeof(record), 0xff, BLOCK - sizeof(record));
}

static int safe_pair_page(const u8 *data, u32 offset)
{
    u32 skip = offset ? 0 : 84;
    return !memchr_inv(data + skip, 0xff, CHUNK - skip);
}

static int scan_app(void)
{
    u32 n, off, i, crc, after;
    for (n = ARRAY_SIZE(slot_crc) + CLEAR_PAIRING; n; --n) {
        if (n > ARRAY_SIZE(slot_crc)) {
            off = PAIR_OFFSET;
            after = EMPTY_PAIR_CRC;
        } else {
            off = 0x080000u + (n - 1) * BLOCK;
            after = slot_crc[n - 1];
        }
        if (!WRITABLE(off)) return -EPERM;
        crc = ~0U;
        for (i = 0; i < BLOCK; i += CHUNK) {
            if (raw_page(off + i)) return -EIO;
            crc = crc32_le(crc, controller->buffer, CHUNK);
        }
        crc ^= ~0U;
        if (crc == after) continue;
        guard.item[guard.count].offset = off;
        guard.item[guard.count].before = crc;
        guard.item[guard.count].after = after;
        guard.count++;
    }
    return 0;
}

#ifdef __KERNEL__
static long update_ioctl(struct file *file, unsigned int cmd, unsigned long arg)
{
    void __user *dst = (void __user *)arg;
    u8 info[4];
    int rc;
    BUILD_BUG_ON(sizeof(guard) != 784);
    BUILD_BUG_ON(ARRAY_SIZE(slot_crc) + 1 != ARRAY_SIZE(guard.item));
    BUILD_BUG_ON(CHUNK < 84);
    switch (cmd) {
    case 0x4801:
        mutex_lock(&controller->lock);
        rc = hs03_id(controller, info);
        mutex_unlock(&controller->lock);
        if (rc) return rc;
        if (memcmp(info, "\xc2\x20\x17\x40", 4)) return -ENODEV;
        return copy_to_user(dst, info, sizeof(info)) ? -EFAULT : 0;
    case 0x4802:
        /* Immutable and zero-filled outside the populated entries. */
        return copy_to_user(dst, &guard, sizeof(guard)) ? -EFAULT : 0;
    default:
        return -ENOTTY;
    }
}
#endif
