# Server Health Dashboard

A dashboard for the state of one server: CPU, memory, disks, tracked services, uptime, HTTP checks and the alerts those values cross. It reads a single `status.json` snapshot, so it can be hosted as a static page next to the file, opened from disk, or fed a snapshot exported from another machine.

**Live:** https://hazemsaleh98.github.io/server-health-dashboard/

## Collectors

- `Get-ServerHealth.ps1` — Windows. CPU, memory and fixed disks from CIM, services from `Get-Service`, uptime from the last boot time, optional HTTP checks. Writes the same schema.
- `collect-health.py` — Linux, standard library only. Reads `/proc` and `statvfs`, optional HTTP checks. Writes the same schema.

```powershell
.\Get-ServerHealth.ps1 -Services W3SVC,DNS,LanmanServer -Checks https://intranet.contoso.local/health -Samples 30 -OutFile C:\inetpub\health\status.json
```

```bash
python3 collect-health.py --samples 30 --interval 4 --checks https://example.com --out status.json
```

## Dashboard

- Four headline figures (CPU, memory, worst disk, uptime) plus a chart of the collection window.
- Disk table with usage bars, service table with status, and the result of each check.
- **Thresholds are editable in the page** (CPU, memory, disk warning and critical levels) and saved in the browser; the alert list and colours recompute immediately.
- **Download report** writes a Markdown summary of the current snapshot.
- `status.json` is re-read on demand; any snapshot can also be loaded from disk with “Load a status file”.

## The snapshot in this repository

`status.json` is a real snapshot written by `collect-health.py` on a Linux test host, with real HTTP checks. It is the file the live page shows; replace it with your own snapshot from the collector.

## Notes

- No dependencies: one HTML file plus the two collector scripts.
- The page never sends the snapshot anywhere.
