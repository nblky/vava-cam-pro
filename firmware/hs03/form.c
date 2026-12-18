#include "form.h"

void setup_clear(struct setup_candidate *out)
{
    volatile unsigned char *p = (volatile unsigned char *)out;
    for (unsigned i = 0; i < sizeof *out; ++i) p[i] = 0;
}

static int hexval(char c)
{
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

/* The device page emits exactly three fields, in this order. */
static int field(const char **pos, const char *end, const char *name,
                 char *out, unsigned max, int ascii_only)
{
    const char *p = *pos;
    unsigned i = 0;
    while (*name) {
        if (p == end || *p++ != *name++) return 0;
    }
    while (p != end && *p != '&') {
        unsigned v = (unsigned char)*p++;
        if (v == '+') v = ' ';
        else if (v == '%') {
            if (end-p < 2) return 0;
            int hi = hexval(p[0]), lo = hexval(p[1]);
            if (hi < 0 || lo < 0) return 0;
            v = (unsigned)(hi*16+lo);
            p += 2;
        }
        if (i == max || v < 32 || v == 127 || (ascii_only && v > 126)) return 0;
        out[i++] = (char)v;
    }
    out[i] = 0;
    *pos = p;
    return (int)i;
}

static int ipv4(const char *p, uint8_t ip[4])
{
    for (unsigned i = 0; i < 4; ++i) {
        if (*p < '0' || *p > '9') return 0;
        if (*p == '0' && p[1] >= '0' && p[1] <= '9') return 0;
        unsigned value = 0;
        while (*p >= '0' && *p <= '9') {
            value = value*10 + (unsigned)(*p++ - '0');
            if (value > 255) return 0;
        }
        if (*p++ != (i == 3 ? '\0' : '.')) return 0;
        ip[i] = (uint8_t)value;
    }
    return ip[0] && ip[0] != 127 && ip[0] < 224;
}

int setup_parse(struct setup_candidate *out, const char *body, unsigned length)
{
    if (!out) return 0;
    setup_clear(out);
    if (!body || !length || length > 256) return 0;
    const char *p = body, *end = body + length;
    char addr[16];
    if (field(&p, end, "ssid=", out->ssid, 31, 0) &&
        field(&p, end, "&key=", out->key, 31, 1) >= 8 &&
        field(&p, end, "&agent=", addr, 15, 1) && p == end && ipv4(addr, out->agent))
        return 1;
    setup_clear(out);
    return 0;
}
