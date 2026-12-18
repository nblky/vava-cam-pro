#ifndef HS03_FORM_H
#define HS03_FORM_H
#include <stdint.h>

struct setup_candidate {
    char ssid[32], key[32];
    uint8_t agent[4];  /* IPv4 in network byte order */
};
/* Only for the form body from the live setup AP. No trailing NUL needed.
 * Return 1 on success. Clear output on failure. Body and output may not alias. */
int setup_parse(struct setup_candidate *out, const char *body, unsigned length);
void setup_clear(struct setup_candidate *candidate);
#endif
