# Passive signal surveys

Open **Signal surveys** in the left navigation. The page reads saved companion receptions and Meshtastic Android Signal Survey CSVs. Viewing, filtering, comparing and exporting send no RF requests. It never opens an additional radio connection.

To record new samples, use Meshtastic Android's Signal Survey recorder or the existing survey companion. The dashboard does not start a recorder on your phone. Choose a saved outing, or export a CSV from Android, unlock dashboard settings, and use **Preview import** followed by **Import reviewed survey**.

The Android CSV does not identify its receiver or modem preset. Supply the travelling receiver's actual node ID and the preset used when recording; choose Unknown if uncertain. These fields are labelled as importer-supplied context. They do not change radio configuration.

The supported header is:

```csv
time_ms,latitude,longitude,accuracy_m,from,rssi,snr,direct
```

Timestamps are Unix milliseconds, `from` is a canonical node ID, RSSI is dBm and SNR is dB. Accuracy and SNR may be empty. `direct` is true or false; an empty field in a dashboard export means unknown, as with companion observations that did not record hop evidence. Imports are bounded to 2 MiB and 30,000 readings. Invalid rows reject the entire import. Repeating the same file for the same receiver and preset returns the existing session.

Imports live in the private `signal-surveys.sqlite3` sidecar. They do not add collector packets or nodes, alter last-heard times, feed Tater, or enter the receiver role comparison. Excluded nodes are omitted. The original file's checksum and import context are retained; the dashboard does not retain a second raw CSV copy. Existing companion recordings remain in their own store and are read without copying them.

Cells show median signal, with best reading, sample count, sender count and latest observation in their popup. Repeated stationary readings do not increase cell opacity. Select RSSI or SNR and optionally compare two sessions with solid versus dashed outlines. Large maps automatically use larger cells to keep rendering bounded, and display the effective size. Comparisons are descriptive; differing routes, receivers, presets and traffic prevent them from proving a role change improved delivery.

By default the map excludes missing accuracy or reported accuracy over 100 metres. Approximate readings remain saved and can be included explicitly. The Android CSV does not carry GPS fix age or position source, so reported accuracy is not proof of a fresh fix. A relayed sample measures its last radio hop, not the original sender's direct signal. Neither tracks nor colored cells guarantee coverage or message delivery.

CSV protocol reference: [Meshtastic Android SignalSurveyCsv.kt, v2.8.5](https://github.com/meshtastic/Meshtastic-Android/blob/v2.8.5/feature/map/src/commonMain/kotlin/org/meshtastic/feature/map/survey/SignalSurveyCsv.kt).
