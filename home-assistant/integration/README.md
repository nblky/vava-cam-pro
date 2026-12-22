# VAVA Home for Home Assistant

Connect HA to VAVA Home Server using a dedicated, station-scoped integration credential. Server can run as an HA OS application, on a NAS, in Docker or on another computer. In an HA OS application you can choose either the `remote` transport (OpenWrt Agent) or the `local` transport (the application receives the camera's three channels directly).

Version `0.2.0-dev.7` provides battery/connectivity/storage sensors, confirmed movement/human event entities, native camera cards and camera setting entities. Live media and camera configuration each require an explicit permission grant. Existing credentials remain read-only. Credentials cannot log in to the management Web or unlock password-protected recordings; NVR, cloud upload and NAS are not implicitly enabled.

## Install

The development monorepo also contains an HA OS application. Export this directory using `python3 tools/export_home_assistant.py --integration dist/ha-integration`, then publish the clean output as a separate repository. The layout supports Marketplace on HA 2026.11 and HACS on HA 2026.10. Store publication/installation remains unverified.

For local installation, copy `custom_components/vava_home` into HA's `custom_components/` and restart Core. Preserve existing HA configuration.

1. As administrator, open VAVA Home → **External integrations / 外部集成**.
2. Create a credential for specific station IDs, or `*`. Explicitly enable live media and/or camera settings if required. Copy the token immediately; Server stores only its hash.
3. Add **VAVA Home** in HA Settings → Devices & services, or reconfigure the existing entry to replace its credential.
4. HA OS app URL: `http://local-vava-home:8081`. An external Server should use its HTTPS URL. Ingress URLs are for the management Web, not the integration.

For direct camera mode, set the HA application option `mode: local`, restart it, and keep the host mappings for TCP 16154/18154/20154 plus UDP 20154 unchanged. The camera protocol uses these fixed ports, so remapping them to another host port will prevent a connection. Open the VAVA Web pairing window, put the camera in pairing mode, and enter the HA host's LAN address as the camera server address. The camera must be able to reach those ports on the host; `device_keys_file` is only used by `mode: remote`. Do not run an OpenWrt Agent and a local Server for the same camera at the same time.

The same direct mode works when Server runs on a Mac, NAS or another Linux host: start the Server with `VAVA_MODE=local`, expose the same four fixed camera ports on that host, and pair the camera with that host's LAN address. In HA, add the integration with the external Server's reachable HTTPS or trusted-LAN URL. HA does not need access to the camera ports in this arrangement; it only needs the Server's integration API (normally port 8081 behind the chosen reverse proxy).

HA stores integration credentials in protected configuration storage; protect its backups. Web passwords and recording passwords are never requested. Revoke credentials in VAVA Home; replacement supports HA reauthentication/reconfiguration. Changing URL cannot silently replace the Server identity.

## Native camera cards

Add a native Picture Entity card for the new `camera` entity. Use `camera_view: auto` and a more-info tap action for viewing on demand. Enabling live/preload keeps the battery camera awake. Native playback uses 1080P H.264/AAC via HA HLS, shared with Web/NVR through one upstream per camera. It does not inherit Web's automatic-quality policy or two-way audio.

The integration explicitly declines automatic WebRTC providers for its fMP4 bridge. A provider matching an HTTP URL does not establish fMP4 compatibility; advertising it caused the native dialog to try an incompatible go2rtc route. Other cameras keep their providers. Close existing camera dialogs and refresh HA after upgrading from dev.6 or earlier.

Native LL-HLS returns a standard master playlist as soon as the first part is available. Its `CODECS` come from the actual initialization segment, and its variant uses Core's existing media endpoint. HA's native player needs that metadata to identify video: the bare media playlist used by dev.5/6 made the dialog fall back to a cached still. The adapter reuses Core's stream-token authentication and lifecycle, with a bounded startup wait. VAVA streams use their own short segment/part settings and a bounded H.264/AAC format probe; other cameras and global HA stream settings are unchanged. Explicitly disabling LL-HLS in HA keeps the normal master-playlist path. This adapter is exercised against Core 2026.10.0 and 2026.11.1. The native more-info dialog played a moving synthetic source in an isolated Core 2026.11.1 / frontend 20261028.5 instance; production media checks are recorded separately in `docs/VALIDATION.md`. Casting clients and future Core versions need separate validation. Camera wake-up still takes time.

Dashboard stills read only Server-cached event thumbnails. No cache or a password-locked recording vault means no image; refreshing a dashboard does not wake cameras. Native cards do not yet persist the last viewed frame. For VAVA, media requests renew a five-second idle lease; once the last viewer closes, it expires and actively closes the stream's RAM-only bridge to unblock media reads. Initial wake-up has a separate 40-second provider startup budget and a 35-second master wait. Reopening after idle creates a fresh Stream and revokes the old source URL, preventing late worker cleanup from removing a new provider. Other viewers and NVR consumers retain the shared upstream. Explicitly enabling preload keeps the camera awake. Unloading always stops the stream and bridge. Long-lived tokens are never embedded in media URLs.

## Camera settings

Native selects expose working mode, image orientation and anti-flicker. Sensitivity high/middle/low, clip length 5–60 seconds and retrigger interval 5–120 seconds (step 5) are available only in custom mode. Speaker volume/playback and detection rectangles retain Agent's hardware/report validation. IR wire policies 0/1 are disabled by default until their physical effects are verified. Watermark and upstream quality are not exposed as supported settings.

Entities distinguish saved intent, camera reports and delivery stage. A successful save or echo does not establish a visual/audio effect. Reads share a 30-second cache; a transient failure retains it for at most 90 seconds, records refresh error/age, then marks settings unavailable. Writes always read a fresh revision, bind the camera serial, serialize per station, and re-read after the task. Uncertain/expired commands and writes are not automatically retried. Only settings reads explicitly rejected with `device_busy` wait briefly and retry with the same request key; this avoids collisions with the shared status task.

## Events and lifecycle

One five-second coordinator serves all entities. Agent status refreshes are coalesced and read memory, without waking sleeping cameras. Station snapshots older than 90 seconds are stale. Removed serials cannot transfer settings/entities to a reused slot.

Initial setup/new station scopes start at the current event cursor. Reconnects resume in ascending order; journal pruning reports a gap. Confirmed detections older than 30 seconds do not trigger HA events. PIR wakeups and clip commits are separate records. Unknown detection codes stay unclassified; the original face notification type has not been verified. Detection events do not claim continuous occupancy or identity recognition.

The event-gap diagnostic latches until integration reload. Unloading closes listeners, streams and proxy tasks. Historical native media browsing, HA `camera.record`, native two-way audio and Marketplace/HACS publication remain separate work. Implementation and real-device validation: development repository `docs/HOME_ASSISTANT.md` and `docs/VALIDATION.md`.

### Mobile notifications

The integration exposes each camera detection as a HA `event` entity. Create a normal HA automation to send a phone notification; the integration does not send push messages itself:

```yaml
alias: VAVA detection notification
triggers:
  - trigger: state
    entity_id: event.vava_home_camera_detection
conditions: []
actions:
  - action: notify.mobile_app_your_phone
    data:
      title: VAVA 摄像头
      message: "{{ trigger.to_state.attributes.event_type or '检测到活动' }}"
mode: parallel
```

Use the actual event entity ID shown by HA. The `camera` entity provides on-demand live video through HA HLS; its still image is the latest Server-cached event thumbnail and does not wake a sleeping battery camera. Opening the camera's more-info dialog starts the live stream and may take several seconds while the camera wakes.
