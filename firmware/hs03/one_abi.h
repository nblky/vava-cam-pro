/* SPDX-License-Identifier: GPL-2.0-only
 * Test the actual scan_app/replace_block code against the HS03 NOR model.
 * stdout is the exact binary plan a user program would obtain via 0x4802. */
static void reset(void)
{
    memcpy(nor, initial, CAPACITY);
    index_next = wel = erases = writes = fail_erase = fail_page = corrupt_read = 0;
    memcpy(target, expected + guard.item[0].offset, BLOCK);
}

int main(void)
{
    assert(fread(initial, 1, CAPACITY, stdin) == CAPACITY);
    assert(fread(expected, 1, CAPACITY, stdin) == CAPACITY);
    memcpy(nor, initial, CAPACITY);
    assert(!scan_app() && !erases && !writes && !wel);
    assert(sizeof(guard) == 784 && guard.count <= 64 + CLEAR_PAIRING);
    assert(fwrite(&guard, 1, sizeof(guard), stdout) == sizeof(guard));
    for (unsigned off = 0; off < CAPACITY; off += BLOCK)
        if (!TEST_WRITABLE(off))
            assert(replace_block(off) == -EPERM);
    if (!guard.count) {
        assert(replace_block(0x080000) == -EINVAL && !erases && !writes);
        assert(!memcmp(nor, expected, CAPACITY));
        return 0;
    }

    reset();
    unsigned start = guard.item[0].offset;
    if (start == 0x520000) {
        assert(CLEAR_PAIRING && empty_pair(target));
        const unsigned indices[] = {0, 4, 83, 84, BLOCK - 1};
        for (unsigned i = 0; i < ARRAY_SIZE(indices); ++i) {
            unsigned byte = indices[i];
            target[byte] ^= 1;
            assert(!empty_pair(target) && replace_block(start) == -EINVAL);
            target[byte] ^= 1;
            if (byte >= 84) {
                nor[start + byte] ^= 1;
                assert(replace_block(start) == -ESTALE);
                nor[start + byte] ^= 1;
            }
        }
        assert(!erases && !writes && !wel);
    }
    assert(replace_block(start + 1) == -EPERM);
    assert(replace_block(start == 0x080000 ? 0x090000 : 0x080000) == -EINVAL);
    target[1] ^= 1;
    assert(replace_block(start) == -EINVAL);
    target[1] ^= 1;
    nor[start] ^= 1;
    assert(replace_block(start) == -ESTALE && !erases && !writes && !wel);
    reset();
    fail_erase = 1;
    assert(replace_block(start) == -ETIMEDOUT && !writes && !index_next);

    /* An erase-only block cannot experience a page-program failure. */
    for (unsigned i = 0; i < guard.count; ++i) {
        unsigned pos = guard.item[i].offset;
        if (!memchr_inv(expected + pos, 255, BLOCK)) continue;
        for (unsigned mode = 0; mode < 2; mode++) {
            reset();
            index_next = i;
            fail_page = mode;
            corrupt_read = !mode;
            memcpy(target, expected + pos, BLOCK);
            assert(replace_block(pos) == -EIO && index_next == i && erases == 1);
            /* Faults cannot touch anything beyond the block being replaced. */
            assert(!memcmp(nor, initial, pos));
            assert(!memcmp(nor + pos + BLOCK, initial + pos + BLOCK, CAPACITY - pos - BLOCK));
        }
        if (pos != 0x520000) break; /* Cover both the reset and first programmed app block. */
    }
    reset();
    for (unsigned i = 0; i < guard.count; i++) {
        unsigned pos = guard.item[i].offset;
        assert(TEST_WRITABLE(pos) && (!i || pos < guard.item[i - 1].offset));
        memcpy(target, expected + pos, BLOCK);
        assert(!replace_block(pos) && index_next == i + 1);
    }
    if (guard.item[guard.count - 1].offset == 0x080000)
        assert(last_addr == 0x080000);
    assert(replace_block(0x080000) == -EINVAL);
    assert(erases == guard.count && !memcmp(nor, expected, CAPACITY));
    return 0;
}
