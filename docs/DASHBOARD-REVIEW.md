# Dashboard cohesion and correctness review

The existing dashboard can be improved in place. A second application would duplicate navigation, data contracts, authentication and maintenance without solving the underlying refresh and evidence issues. This review keeps the existing toolset and gives each view a clear purpose.

This is a source-level review candidate. It does not confirm deployment to any private installation. Private installations may have different page layouts and custom features; compare those files before applying these changes.

## Page responsibilities

| View | Primary purpose |
| --- | --- |
| Overview | Selected-window reception, stored-history totals and recently heard nodes; links to deeper analysis. |
| Nodes and node details | Searchable records, individual telemetry and RF history. |
| Node map | Known positions and a selected-node detail table. |
| Map & coverage | Coverage evidence, regions and spatial exploration. |
| Survey | Travelling-node measurements and recorded trips. |
| Graphs | Reception, unique-node and signal trends with filters and LNA annotations. |
| Insights | Interpretation, traffic composition and useful comparisons; links to Overview totals. |
| LNA test | Test setup, eligibility and comparison evidence; links to Graphs for hourly trends. |
| Relays and Mesh explorer | Observed forwarding, topology and route evidence. |
| What-if and role comparison | Explicitly modeled scenarios, separate from measurements. |
| Heard by | External context with source and evidence limits. |
| Messages, Node control, System and Utilities | Communication, deliberate operations, diagnostics and maintenance. |
| RF sniffer | Optional, independently operated receiver, embedded without merging its measurements into collector evidence. |

Compact contextual summaries remain useful. Repeated full chart sets and repeated headline cards were removed from Insights/LNA where a direct link preserves access to the authoritative view. The optional game launcher belongs in Utilities and no longer adds spacing above every dynamically created page.

## Changes made

### Refresh and loading

- Shared passive reads coalesce identical in-flight requests and retain results for five seconds, up to 24 entries. Callers receive independent copies. Controls, messages and external requests are excluded.
- GET timeouts cover response bodies as well as headers. Failures are not automatically retried and writes are never replayed.
- Older responses cannot replace a newer graph filter, time window or selected node. Superseded node-detail requests are cancelled.
- Refresh requests arriving during a load remain queued. Identical page loads share work. Duplicate registration of the same scheduler callback is ignored.
- A failed section remains a failed refresh even if another section succeeds. Previous content remains available when refresh fails.
- Hidden/offline page loads are suppressed. Automatic refresh waits during editing or map interaction; explicit Refresh remains available.
- Map refresh updates existing markers, preserves selection and viewport, and does not refit the map after every update.

### Evidence correctness

- Shared RF predicates exclude buffered startup records, MQTT traffic, internal records and receiver self records. RF measurements require LoRa transport or radio-signal evidence.
- Stored LIVE update counts remain distinct from RF reception counts. They are not interchangeable.
- Direct percentage uses RF packets with known hop counts as its denominator; unknown hops remain unknown.
- Map signal, hop count and last-RF timestamp come from the same received packet. The timestamp is labeled **Last RF receipt**.
- Installed positions are selected as complete valid coordinate pairs. Incomplete site coordinates cannot be mixed with a different advertised position. Distance calculations follow the same rule.
- Duplicate site-name associations no longer multiply map rows. The newest matching site is used deterministically; a future ID-based association would be less ambiguous.
- Latest receipt follows ingestion order. Collector wall-clock timestamps are not guaranteed monotonic during system-clock corrections. Radio timestamps are separate evidence.

Position availability does not establish coverage. Relayed-packet SNR describes the final radio hop, not the entire route. Missing records do not prove receiver failure or inability to communicate.

### Navigation and usability

- Sidebar search finds pages and tools, follows the displayed order and supports Enter. Search and menu rearrangement cannot hide items from one another.
- Browser Back/Forward restore pages without creating extra history entries. Delayed pages such as Receiver comparison can restore after initialization.
- The node drawer uses a native modal dialog with Escape, focus containment and focus restoration. Node rows have explicit keyboard-operable detail buttons and sortable headers expose their state.
- **View RF History** opens the Nodes view for the selected node.
- Node-detail maps respect the selected offline basemap and cancel delayed initialization when closed.
- Consistent panel spacing reduces unnecessary scrolling, including on narrow screens.

### Map & Coverage selection

The map workspace groups area selection, coverage evidence and node filters together. Coverage-cell choices distinguish current evidence, current plus stale evidence, stale evidence alone, untested cells, all cells and no grid. Node scope and a name/ID search narrow the markers independently. Visible counts describe the filters; area totals keep their full-area denominator.

The shared dashboard time window is hidden on this page because its data has different scopes: coverage classifies the most recent 30 days and retains older cells as stale, while node positions are the latest stored values. Coverage now excludes buffered, MQTT, internal and receiver-self position records, including legacy startup windows.

Choosing an area explicitly moves to that area after its data loads. Refreshing does not. Saved view choices preserve the selected layers. Range rings and recorded-trip overlays are optional; trips are labeled and **View trip on map** opens their actual map view. Configured sites without node IDs have stable identities so multiple sites cannot collapse into one marker.

The existing `PROVEN` cell category is a reception heuristic: at least three current observations, mean last-hop SNR of at least -12 dB, and mean known hop count no greater than four when present. It is not a guarantee of two-way delivery, direct range or radio performance throughout the cell. Untested means no qualifying recorded evidence, not failed coverage.

## Verification

The review used synthetic local data and a disposable Linux installation. No radio settings, transmissions or production database writes were needed.

- Linux Python checks passed across the existing portable-installation suite, including setup, ownership, surveys, security/privacy, optional receiver/sniffer, RF analyses and licensing. Focused data regressions cover RF inclusion, coherent map evidence, duplicate sites and coordinate-pair distances.
- JavaScript behavior checks cover scheduler errors and concurrency, shared reads and bounds, graph/annotation races, map selection, node-dialog navigation, late page restoration and offline map behavior.
- Rendered frontend syntax checks and source privacy scans passed. New tests are included in CI.
- Browser QA covered desktop and a 390-pixel mobile viewport, page navigation, search, Back/Forward, node drawer keyboard behavior, RF-history navigation and map refresh. The narrow layout had no page-wide horizontal overflow in the tested views.

A synthetic benchmark with 500 nodes and 50,000 packets measured selected-node summarization at about **0.57 ms**, versus **251.82 ms** for aggregating every node. The node endpoint now asks for only the requested node. These are local benchmark medians, not production latency or Raspberry Pi performance promises.

This is targeted standards and behavior testing, not a formal accessibility certification, exhaustive cross-browser test or independent penetration test. Hardware, companion-radio actions and third-party provider availability require their own validation.

## Follow-up priorities

1. Replace name-based site associations with explicit node/site IDs through a reversible migration.
2. Profile all-time NOC record searches and historical positioned-evidence scans on representative large databases before adding indexes or retained aggregates.
3. Bound the cost of startup-window exclusions as restart history grows.
4. Gradually move page registration, activation and data dependencies into one registry. This can be done incrementally without replacing the application.
5. Consolidate remaining legacy cache policies where their freshness requirements match; do not make weather, map geometry and reception data share an arbitrary universal interval.

## Standards and sources

- [WAI modal dialog pattern](https://www.w3.org/WAI/ARIA/apg/patterns/dialog-modal/) and [native HTML dialog technique](https://www.w3.org/WAI/WCAG22/Techniques/html/H102): modal behavior, keyboard handling and focus restoration.
- [MDN AbortSignal](https://developer.mozilla.org/en-US/docs/Web/API/AbortSignal) and [Fetch API](https://developer.mozilla.org/en-US/docs/Web/API/Fetch_API/Using_Fetch): cancellation, deadlines and response-body consumption.
- [MDN Page Visibility API](https://developer.mozilla.org/en-US/docs/Web/API/Page_Visibility_API): foreground-aware background work.

No new third-party dependency was added by this review. Existing project and dependency licenses still apply.
