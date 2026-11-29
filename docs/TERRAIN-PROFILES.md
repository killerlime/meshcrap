# Experimental terrain profiles

## Enabling experimental terrain profiles

Create `heywhatsthat-config.json` beside the installation's `mesh.db` containing
`{"enabled": true}`. It is disabled when this private file is absent. On secured
installations, unlock dashboard controls, open **What-if → Real terrain profile**,
enter endpoints and antenna heights above ground, and choose **Generate**. This
explicit action sends the entered coordinates and heights to HeyWhatsThat over
HTTPS. Review the provider terms and contact the author before regular production
use. The source identifier is `meshcrap-experiment`; tell the author that identifier
when discussing permission. Public installations should obtain their own agreement
before enabling broad use. Nothing is sent on page load or input changes.

The local experiment guardrail is 20 new requests per UTC day and at least 30
seconds between new requests. These are application limits, **not provider quotas**.
Identical profiles use a bounded 32-entry, 30-day cache. Failed attempts count and
are not automatically retried. Requests time out after 20 seconds; redirects are
rejected; only bounded PNG responses are accepted. No arbitrary upstream URL is
accepted. The endpoint remains behind existing dashboard controls.

`/api/heywhatsthat/usage` reports 1/7/30 UTC calendar-day attempts, successful
profiles and cache hits. The private `heywhatsthat-usage.sqlite3` file contains
aggregate daily counters and cached images keyed by a digest; it does not store
raw coordinates or node identities. Images can themselves expose terrain context,
so keep this file private. Both settings and usage files are gitignored. Set
`enabled` to false to stop new requests without deleting usage history.

Images are terrain references only, not numerical elevations. They do not alter
the simulator's calculations or establish current propagation or RF coverage.
