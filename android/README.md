# Meshcrap Survey — private Android test build

**CRAP = CuriousityReportingAndPossibilties**

## Passive surveys — 0.8.0-test

The companion records what your travelling Meshtastic radio hears during an outing. It sends **no traceroutes, discovery probes or test messages**. The radio retains its normal firmware behavior. This is a debug-signed test build for Android 8 or later; real-phone Bluetooth/background and driving verification are still needed.

Open your collector's `/survey-companion` page over private HTTPS to download the APK and pair once. Install updates over the existing app with the same signing identity to preserve pairing and unsent records. Uninstalling or clearing app storage deletes them. The matching collector must support the passive reception fields before uploading this version.

## Everyday use

1. Keep your saved collector pairing. Disconnect Meshtastic from the travelling radio and connect it to this companion over Bluetooth.
2. Tap **Start survey**. It creates a phone-owned outing and starts listening, even without a collector connection or GPS fix.
3. Drive or walk normally. The app records live RF envelopes on all channels the radio receives, including encrypted payloads. Sender GPS coordinates, distance and last-heard age do not determine eligibility.
4. **Pause recording** stops new receptions and route samples. **Resume recording** continues the same outing. Reconnects restore the outing but leave recording paused until you explicitly resume.
5. **End survey** ends the phone outing locally, even offline. **Disconnect** releases Bluetooth without deleting records. Bluetooth can remain connected after ending while uploads finish.

The screen reports saved receptions and distinct sender IDs. Green data-flow pulses indicate actual saved radio receptions and collector-acknowledged uploads. The existing notification, saved pairing, scroll position, activity log and motion option remain available. No channel settings are written by the app; the channel list is informational.

## What validates a cell

A live RF reception is evidence of **hearing the mesh at the receiver's location**. It may have arrived through relays and does not prove a direct link or successful transmission back. GPS samples alone and silence never establish coverage or a dead zone.

- A cell is validated only with a reception tied to phone GPS within **15 seconds** of radio receive time and **100 m** reported accuracy. GPS uncertainty plus a conservative allowance for travel since the fix must fit inside the cell; ambiguous boundary observations do not paint it.
- Older/coarse fixes and radio GPS with unknown accuracy stay approximate points. A reception without a usable fix stays in totals as unplaced. Neither paints a precise cell.
- The app keeps recent original GPS fixes and associates each packet with the nearest suitable fix to its **radio receive timestamp**, rather than the phone's location when Bluetooth delivered it. An accurate contemporaneous phone fix is preferred over radio GPS with unknown accuracy. Fix timestamps are never rewritten.
- Only envelopes received after recording starts or resumes qualify; packets more than two minutes old, future/unknown receive times, MQTT/UDP transports and the radio's own packets are excluded. Downloading a saved node list never creates reception evidence.
- Envelope replays are deduplicated durably using outing, travelling radio, sender, packet ID, channel and receive time. The same packet received at a genuinely later time remains a separate observation. Acknowledging an upload does not erase the replay claim.

Phone GPS positions can be retained up to 24 hours old with reported accuracy within half a mile (804.672 m), but these relaxed limits never make an old/coarse fix precise coverage evidence. The fallback is the travelling radio's internal GPS, never a manually installed position. Phone GPS updates are requested every two seconds (subject to Android and GPS availability) to keep receive-time matching useful while moving. Route samples are still stored every 15 seconds while recording.

The uploaded reception includes only envelope metadata: receiver/sender IDs, packet/channel, receive time, optional last-hop RSSI/SNR, available travelling fix, encryption status, transport and bounded hop/relay metadata. No message content, private keys or full node database is uploaded. Encrypted packets retain a **channel hash**, which is not presented as a configured channel slot. Unknown signal readings stay null. A short relay byte never uniquely identifies a full relay node.

## Offline storage, pairing and recovery

The phone starts, records and ends its own outings offline. Observation records and route samples queue in app-private SQLite until acknowledged by the collector. Pairing and active outing state remain encrypted with Android Keystore and excluded from backups. A phone-owned outing does not require a per-outing network start command. Existing collector-started outing support and revocation checks remain intact.

The queue holds 100,000 records and reserves 100 slots for session/end metadata. When nearly full, recording pauses instead of deleting old observations. Idle sync remains every 15 seconds; backlogs upload in batches of ten at 2.5-second intervals with failures backing off to 60 seconds. Upload retries are HTTPS only and do not create RF traffic. Existing queued traceroutes from older app versions still upload as historical records; this version never creates new ones.

- **GPS missing:** receptions still save; enable phone GPS to place future receptions on the map.
- **Collector offline:** check the private hostname, Internet/Tailscale and saved pairing. Do not regenerate pairing only because the network is unavailable.
- **Bluetooth lost:** disconnect/reconnect explicitly, then resume recording. Verify your device's screen-off/background behavior before relying on an outing.
- **Upload rejected:** data remains on the phone. Check collector version, pairing and diagnostics. Invalid/conflicting records are not silently deleted and can block later uploads.
- **Radio changes/reboots:** recording pauses; reconnect and verify the selected local radio.

Local radio configuration reads and Bluetooth heartbeat messages keep the connection usable; they are not over-air survey probes. The firmware can continue its own normal beacons/relaying. This app cannot guarantee immediate remote revocation while the phone is offline.

## Build and licensing

Use Java 17, Android SDK 35 and Gradle 8.9. Set `ANDROID_HOME`, then run `gradle assembleDebug testDebugUnitTest lintDebug` in this directory. The APK appears in `app/build/outputs/apk/debug/`. Source can be built independently; dependencies download from the configured official repositories.

Source is GPL-3.0; see LICENSE. Meshtastic protocol definitions are under `app/src/main/proto`; their GPL-3.0 license and Protocol Buffers Java Lite's BSD-3-Clause notice are included in the app's **Licenses and source** screen. No private pairing tokens or radio keys are included. Android software checks cannot establish physical-device Bluetooth/background compatibility.

The iPhone option includes the HTTPS dashboard added to the Home Screen and native dashboard/control source under [`ios/`](../ios/README.md). Bluetooth surveys are not supported there.

## Live verification

The activity panel keeps the latest 100 timestamped events in memory, including connection/configuration, recording changes, reception counts and upload acknowledgments. It does not force scrolling. Pairing codes, keys, message payloads and exact coordinates are not added to the log. The log is not a replacement for permanent survey history.

## Earlier release notes

The following notes describe older versions. The passive 0.8.0 workflow above supersedes all older traceroute, candidate-selection, retry and cooldown behavior. Older queued results remain readable.

### Packaging review: 0.4.1-test

Version code 5 keeps the existing application ID. Start/end transitions block new requests until collector status is refreshed; Pause during startup cancels automatic resume. The collector lease is measured from the beginning of a sync, so a slow reply cannot extend authorization. Upload acknowledgments can remove only records submitted in that batch. Bluetooth permission loss and foreground-service startup failures are handled without blaming every failure on the pairing code. The phone GPS source now uses the GPS provider only; network-derived positions are not labelled as GPS. Backup is explicitly disabled on both older and newer Android versions.

Local checks passed: 15 Java unit tests, 9 synthetic collector integration tests, APK signature verification and alignment. Android lint has zero errors and 15 English-string localization warnings. The APK is debug-signed for field evaluation, not a production release. Match the signing certificate before updating an existing installation; never uninstall with pending survey results just to resolve a signing mismatch.

## Pairing compatibility: 0.4.2-test

Older collector codes containing only `url` and `token` are supported. The app asks once for the local radio-name prefix instead of rejecting the code. Enter the prefix configured on your collector; it is not a password. Newer codes already carry this field and need no extra step. The same code is stored encrypted; authentication, HTTPS checks and revocation are unchanged.

Use **Save collector pairing** to save the code before connecting Bluetooth. This confirms local validation and secure storage, not successful server authorization. Then select the radio and connect to verify the collector. Incomplete pasted text, invalid addresses/secrets, secure-storage failures and Bluetooth-start failures now have separate messages. Do not generate a replacement code merely to upgrade the app; doing so revokes the previous pairing. Phone Start/End still requires a collector that supports those controls.

Version 0.4.3-test relaxes only the travelling-position limits. Candidate-node freshness, 30-second traceroute cadence, and collector authorization timing are unchanged. Collector validation must also be updated to accept the expanded limits; older collectors reject fixes over 100 metres or five minutes old.

## Field measurements and calmer UI: 0.5.0-test

The default discovery radius is 25 miles, with 5/10/25/50/100-mile choices saved on the phone. This changes candidate selection, not RF power. Automatic repeats use the rules above; the eight-hour cooldown is persisted per destination across outings, channels and travelling radios on this phone. One outstanding request and the existing 30-second global spacing remain enforced.

New collectors advertise support for passive RF reception metadata. The companion uploads sender/packet/channel, reception time and last-hop RSSI/SNR, plus the available travelling position. No message contents or keys are uploaded. Internet-delivered packets and the radio's own packets are excluded. Older collectors keep the previous position/traceroute protocol. Old trips cannot acquire missing passive observations retroactively.

Trip totals include all retained records, with duplicate fixes and results combined. Pending requests do not count as unanswered completed tests. Map evidence distinguishes replies (possibly relayed), received packets and inconclusive timeouts. Precise map evidence requires recent phone GPS with reported accuracy within 100 m; old or coarse fixes remain in storage. Tracked distance excludes gaps, implausible jumps and movement within GPS uncertainty, so it is an estimate, not an odometer.

Status refreshes preserve the visible section and leave unchanged text alone. The activity log no longer requests focus or automatically scrolls; use **Show latest activity** intentionally. Saved pairing setup and detailed connection diagnostics are collapsible. The main action guides connection, starting and pausing.

Validation includes synthetic complete-history, duplicate/late-result, GPS-quality and ingestion tests, Java cadence tests, APK build and lint. Scroll, keyboard, accessibility focus and Bluetooth behavior still require a real-phone check.

## Eligibility update: 0.5.1-test

Travelling fixes: up to 24 hours. Candidate GPS fixes: up to 12 hours (fixed/manual positions retain their 24-hour limit). Last heard is informational only. An eight-hour per-destination cooldown applies across sessions, radios and channels on the same phone; 0.5.2 allows up to three attempts for timeout/routing failures before that cooldown. Previously stored attempt times migrate on update. Separate phones do not share cooldowns. The collector accepts these older observation timestamps without relabelling them as precise coverage evidence.

## Retry and review update: 0.5.2-test

Three total attempts (initial plus two retries), one outstanding request at a time. Confirmed timeout/routing failures permit another attempt after 30 seconds, subject to eligibility and the global cadence. Success, late success or the third failure starts eight hours of cooldown. Persisted reservations keep interrupted/uncertain sends on cooldown across restarts. Pause stops automatic retries; manual attempts share the same budget. The scheduler continues considering other eligible nodes while a retry waits.

Nearby calculations are cached for at most one second; radius changes invalidate immediately. Uploads remain capped at ten records per batch; a backlog uses five-second syncs instead of fifteen seconds. This changes HTTPS upload throughput, not radio cadence.

## Offline outings and status — 0.6.0-test

Phone outings use persistent UUIDs and original observation times. They import as separate recorded trips, including while another collector survey is active. Repeated uploads acknowledge existing identical records; a conflicting UUID is rejected and retained on the phone. Start/end markers are queued too. Unfinished uploaded trips show “upload in progress” with their latest uploaded observation as the displayed end time; this does not mean the phone stopped. Ending a phone outing never ends an unrelated collector outing.

The queue holds 100,000 records and reserves space for results by stopping passive receptions near capacity. Full storage pauses new requests instead of deleting older data. Idle sync is every 15 seconds, backlog batches of ten every 2.5 seconds; failures back off to 60 seconds. Pairing and active outing state are encrypted with Android Keystore. Observation records are in the app-private SQLite database, excluded from backup. Uninstalling or clearing app storage deletes unsent records. Keep the phone clock correct; rebooting does not fabricate missed samples or automatically resume RF requests. App/radio shutdown creates a recording gap.

The notification uses green/check = connected and healthy, yellow/arrows = connecting, red/warning = offline or attention needed. Offline text explicitly says records are saved locally. Android renders small status-bar icons monochrome; notification color presentation depends on the device. No sound or repeated alerts are requested. Device background restrictions can still stop recording; verify operation with the screen off on your phone.

An older collector-started session can continue under a server-issued, radio-scoped authorization for up to 24 hours. Late delivery is accepted based on observation time. These records retain their original session even if it was ended remotely while the phone was offline. New phone-owned outings do not need this authorization or a network start command.

## Live data flow — 0.6.1-test

The outing card shows Radio ↔ Phone → Collector. Green pulses follow actual incoming radio packets and acknowledged collector uploads; blue pulses follow completed Bluetooth traceroute writes, which do not establish successful RF delivery. Pulses display recent activity for four seconds, not packet travel speed or throughput. The phone shows its queued-record count and a logarithmic buffer fill indicator. Offline links stay still while the phone retains the queue; idle connections do not simulate traffic. Upload attempts without acknowledgment are labelled “Sending” rather than successful transfer.

Animation is display-only: no polling requests, RF traffic or new dependencies. It stops off-screen or when the activity is paused, respects Android's animator setting, and has a saved motion toggle. Text and accessibility descriptions explain direction/status without relying on motion or color. Large system fonts switch the diagram to a vertical layout. Physical-device visual/background validation remains required.

## Broader discovery — 0.6.2-test

The previous automatic gate required known location source and at least 20 precision bits. Many useful node advertisements omit those fields or use 13–15 bits, which removed them from automatic surveys. This version allows their valid advertised coordinates for discovery and labels uncertainty. GPS targets remain bounded to seven days; explicitly fixed/manual and unknown-source coordinates have no age cutoff. Missing age stays unknown rather than becoming a fabricated fresh timestamp. The collector must support these relaxed destination rules before accepting the new records.

Nearby counts separate candidates ready to test from those cooling down, and show why other known radio nodes were not listed. A zero count can mean missing coordinates or the configured radius rather than a lack of reachable radios. Only the attached radio's node list is searched; this update does not download remote node lists or refresh coordinates over RF. Tests use the advertised point; they do not estimate unknown node locations or claim a current destination position.

The travelling fix still requires the existing 24-hour and half-mile limits. Precise coverage evidence still requires recent accurate phone GPS; target discovery and coverage quality remain separate. The 30-second cadence, one outstanding request, three total failed attempts and eight-hour cooldown are unchanged. The queue-full guard now follows its actual 100,000-record capacity, reserving ten records for results rather than stopping at the former 10,000-record limit. No queue schema or saved pairing changes are needed.

Version code 13 preserves the application ID. The displayed version now comes from the installed package. Upgrade with the existing signing identity; retain queued observations and pairing by installing the update over the current app. Local software checks cannot establish real-phone Bluetooth or background operation.
