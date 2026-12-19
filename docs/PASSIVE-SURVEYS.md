# Passive mobile coverage surveys

The Android companion records what its connected travelling radio hears during an outing. Version 0.8.0 replaces automatic and manual traceroutes with passive reception recording. The app submits no mesh packets for survey testing. Normal radio firmware forwarding is unchanged.

## Take an outing

1. Install the matching app update over the existing installation. Keep the saved collector pairing; uninstalling deletes unsent observations.
2. Disconnect Meshtastic from the travelling radio, then connect that radio in the companion.
3. Enable phone GPS and tap **Start survey**. No target-node list, target coordinates, discovery radius or collector connection is needed to collect receptions.
4. Keep the radio, Bluetooth and foreground service running while travelling. **Pause recording** pauses new observations; **Resume recording** continues the same outing. **End survey** closes it locally.
5. Saved observations upload when the collector becomes available. Disconnecting releases Bluetooth without deleting queued data or ending the outing.

After a Bluetooth disconnect, app restart or restored outing, recording requires an explicit resume. A full queue stops new recording instead of overwriting previous records. The existing 100,000-record private queue, pairing encryption and revocation remain in use.

## What a reception proves

A current RF envelope from another node is evidence that the travelling radio received traffic at that time. Decoding the payload is unnecessary: encrypted packets count too. RSSI and SNR are optional. Internet-delivered packets and the travelling radio's own packets do not establish received mesh coverage. Delivery replays must not create repeated observations.

The source node can be far away or have no coordinates. A relayed packet shows reception of its last hop, not a direct radio path to its original sender. Unknown relay information stays unknown. Reception does not prove that the sender can hear the travelling node or that a message can be delivered in both directions.

## How cells are credited

Cells use the dashboard's configured area boundaries and grid sizes. A cell needs at least one received packet located by a phone GPS fix within 15 seconds and 100 metres reported accuracy. The uncertainty around the fix must fit inside that cell. This includes its reported accuracy plus a conservative allowance for possible movement between the fix and packet reception: 53.6448 metres per elapsed second (a 120 mph bound). This is an uncertainty guard, not measured driving speed. A boundary-ambiguous reception remains visible but does not credit an arbitrary neighboring cell.

The phone requests GPS updates every two seconds; Android determines when fixes are actually available. Route samples remain every 15 seconds. Reception placement uses the saved fix closest to the packet's receive time.

The green cell therefore means **RF was received at an observed location inside this cell**. It is not a prediction that every point in that cell is covered. Repeated packets increase the sample count, not the geographic extent of the evidence.

Older or less accurate saved positions appear as hollow approximate points. A reception without usable coordinates still contributes to packet and node totals but cannot be mapped. GPS tracks alone never validate coverage, and silence is not automatically a failed test: the network may simply have had no traffic to hear.

## Dashboard review

The outing summary emphasizes packets heard, unique senders, reception cells and location quality. **View trip on map** opens its opt-in overlay. Cell shading stays beneath node markers and does not capture node clicks. A channel hash on encrypted traffic is labeled as a hash rather than a known local channel slot.

Earlier traceroute records remain available in a collapsed historical section. They are retained for review and queued legacy records can still upload, but they do not validate passive reception cells. Previously unrecorded packets cannot be reconstructed from an old GPS track.

Phone observations remain separate from the collector's own RF measurements. The companion sends reception metadata and the travelling fix, not message text or encryption keys. Route and location records are private data and should remain outside published source.

## Validation limits

Automated policy, ingestion and map-rendering tests cover synthetic reception, position and replay cases. A successful build is not a real Bluetooth or driving test. Verify your phone with the screen off, background restrictions and intermittent network access before relying on a long outing.

Signal-strength visualization is separately available in [Signal surveys](SIGNAL-SURVEYS.md); it requires the relevant measured signal values. Missing RSSI/SNR does not invalidate a basic RF reception observation.