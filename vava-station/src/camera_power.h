#ifndef VAVA_CAMERA_POWER_H
#define VAVA_CAMERA_POWER_H

#include <stdbool.h>
#include <stdint.h>

/* Per registered camera, retained across TCP reconnects. These are monotonic
 * times. Ppcs_vava uses 90 s for presence and 180 s for an offline notice.
 * The shorter telemetry window matches the Web battery display. */
enum { HEARTBEAT_FRESH_MS=15000, PRESENCE_MS=90000, OFFLINE_NOTICE_MS=180000 };
struct camera_power {
    uint64_t last_report, alive_at;
    bool low_notified, offline_notified;
};

static inline void camera_report(struct camera_power *power, uint64_t now) {
    power->last_report=now;
    power->offline_notified=false;
}

static inline bool camera_stale(uint64_t last, uint64_t now) {
    return last && now>=last && now-last>=PRESENCE_MS;
}

static inline bool camera_keepalive_expired(const struct camera_power *power, uint64_t opened,
                                            uint64_t now, bool control_connected, bool waking) {
    return !control_connected && !waking && camera_stale(opened,now) &&
           (!power->last_report || camera_stale(power->last_report,now));
}

static inline bool camera_offline_notice(struct camera_power *power, uint64_t now) {
    if (!power->last_report || power->offline_notified || now<power->last_report ||
        now-power->last_report<OFFLINE_NOTICE_MS) return false;
    power->offline_notified=true;
    return true;
}

/* -1 is an unknown measurement. A discharging battery fluctuating above
 * 15 percent does not rearm the alert. Only a charging report does. */
static inline int camera_battery_low(uint8_t percent, uint8_t supply) {
    if (percent>100 || supply>1) return -1;
    return supply==0 && percent<=15;
}

static inline bool camera_low_notice(struct camera_power *power, uint8_t percent, uint8_t supply) {
    int low=camera_battery_low(percent,supply);
    if (low<0) return false;
    if (supply==1) power->low_notified=false;
    if (!low || power->low_notified) return false;
    power->low_notified=true;
    return true;
}

#endif
