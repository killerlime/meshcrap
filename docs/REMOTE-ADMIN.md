# Remote administration over RF

The Remote Admin tab controls selected remote nodes through the collector's existing radio connection. A configured name prefix limits new choices to your node group; a name is not proof of ownership or admin authorization. It never opens another connection to the radio. Opening the page, refreshing saved results and downloading a report do not transmit. Each RF request requires an unlocked settings session and an explicit action.

## What it can show

Choose a target from the cached node list. Selecting it pins the displayed cached public-key fingerprint locally and sends no radio traffic. Read target firmware and hardware metadata explicitly to check access. Read owner information, configuration sections, module sections and channel slots individually. Successful replies are saved with their target, sending radio, timestamps and request outcome. These reports describe the last received reply, not a continuously refreshed view. Unsupported firmware requests may time out; requests are not automatically retried.

The standard Meshtastic remote-admin protocol does **not** enumerate the remote node's complete node database. The connected receiver's node list is a different database. Ignore/unignore, favorite/unfavorite and remove-node commands exist, but their target-side flags cannot be read back through this protocol. A delivery acknowledgement alone does not prove an operation changed anything; behavior for an unknown node depends on firmware. Newer firmware may create an ignored entry; older implementations can do nothing. Ignoring may clear cached data or stored messages, depending on the firmware.

The LoRa `ignore_incoming` setting is a separate radio receive block list. It is readable and supports verification by reading the configuration back. The target and configured administration radios are protected against being placed in that list.

## Send a contact to a remote radio

The **Send a contact** card accepts a known receiver-cache contact or a Meshtastic contact link. Read device metadata to establish the admin session, review the contact ID and public-key fingerprint, and type the remote target ID before sending once. Missing or zero public keys, changed cache identities, expired previews and excluded contacts are blocked. The contact payload stays in memory; saved audit records contain identity summaries and fingerprints rather than the full link or key bytes.

This sends `add_contact` through the existing collector-owned admin connection. It does not add a local RF observation or grant admin permission. Most firmware roles favorite an added contact; CLIENT_BASE needs the separate Favorite action after the contact acknowledgment. No second command is sent automatically. An acknowledgment confirms delivery only; this feature does not enumerate or verify the remote node database.

## Changes and verification

Read a section, edit supported fields, inspect the target and preview, then explicitly apply. Every operation names its target; switching the selector cannot redirect an existing preview or late reply. The manager patches a complete in-memory protobuf section instead of reconstructing one from a redacted report. Preview revisions, session freshness, gateway identity and the target public-key fingerprint are checked before transmission. A stale preview needs another read.

After a settings command, explicitly read the same section again. Only a correlated matching reply verifies the new values. Reboot and node-list operations remain acknowledged or unconfirmed; they do not claim remote state that the protocol cannot report. Reboot is an explicit maintenance action. Key management, factory resets, firmware installation and settings that can disable the administration route are not exposed as generic arbitrary commands.

All sends are bounded and recorded before transmission. Request identifiers, the one-pending-request limit and the cooldown apply across targets, so switching nodes cannot bypass them. A repeated request identifier never retransmits. Interrupted or timed-out operations remain unconfirmed. There is no background PKI probing or scheduling. The radio firmware's own delivery behavior still applies to an individual submitted packet.

## Private setup

Enable normal radio controls, then place `.solar-control.json` in the collector's private data directory with these fields:

- `target_id`: the initial/default remote node ID in `!xxxxxxxx` format. Existing single-node installations retain their reports and history.
- `gateway_id`: the ID of the radio already owned by this collector.
- `candidate_name_prefix`: the leading name prefix used to offer new target choices.
- `target_public_key_sha256`: SHA-256 of the target's 32-byte public key, verified through your chosen trusted process.
- `protected_ids`: IDs of any additional administration radios.
- `label` and `gateway_label`: optional display labels.

New targets need a valid cached public key. The selector shows candidates from the existing receiver cache; it does not discover keys or scan for admin access over RF. Previously selected targets have separate pins, settings, sessions and reports. A changed key blocks fresh requests instead of silently replacing the pin.

Keep installation identities and this configuration outside the source repository. The target must already authorize the gateway's public key in its admin keys. Adding a contact is not admin authorization. The page requires a current settings unlock; remembered routine-access cookies alone cannot fetch configuration reports or send commands.

## Privacy and evidence

Admin packet history keeps envelope and correlation fields while dropping admin payloads and raw protobuf copies. Full settings and session material stay in memory. The dedicated administration database contains redacted saved reports and operation outcomes. This filter applies to newly received packets; it does not rewrite historical collector data.

A saved report is not a credentials backup or proof that every firmware feature is available. Device metadata establishes the responding firmware; actual successful section replies establish which reads work. Unsupported requests remain visibly unconfirmed.

## Protocol references

- [Remote administration guide](https://meshtastic.org/docs/configuration/remote-admin/)
- [Admin messages](https://github.com/meshtastic/protobufs/blob/master/meshtastic/admin.proto)
- [Firmware handlers](https://github.com/meshtastic/firmware/blob/master/src/modules/AdminModule.cpp)
- [Direct connection node-list stream](https://github.com/meshtastic/protobufs/blob/master/meshtastic/mesh.proto)
