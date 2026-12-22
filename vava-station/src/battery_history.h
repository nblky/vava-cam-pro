#ifndef VAVA_BATTERY_HISTORY_H
#define VAVA_BATTERY_HISTORY_H
#include "registry.h"
#include <stddef.h>

/* Local server only. Never restore a TCP heartbeat, alarm or presence from this. */
enum { BATTERY_SAMPLES=8 };
struct battery_sample {
    uint64_t at_ms;
    uint8_t percent, supply;
    bool has_measurements;
    uint32_t voltage, temperature, ele;
};
struct battery_history { struct battery_sample samples[BATTERY_SAMPLES]; };
/* -1 when the camera reading should be used instead. */
int battery_charge_percent(uint8_t percent, uint8_t supply, uint32_t voltage);
void battery_observe(struct battery_history *history, const uint8_t payload[116], uint64_t at_ms);
void battery_restore(const char *dir, const struct registration reg[4], struct battery_history history[4], uint64_t now);
bool battery_checkpoint(const char *dir, const struct registration reg[4], const struct battery_history history[4]);
#endif
