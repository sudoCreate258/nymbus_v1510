# Drive mode: design

- All code in `apps/dtom/index.html` (static page, works on Pages and locally).
- `driveSample()` runs each second while recording: head pitch vs road-ahead, neck / upper-back / shoulder load from the existing strain model.
- `driveSessionDoc()` builds the record; `driveSessionSave()` appends it to localStorage `dtom.drive_sessions.v1` on stop.
- "Export drive sessions JSON" downloads `nymbus.drive_sessions_export.v1` by hand. No network call, no token, nothing queued.
- `beep()` and `speak()` return early while `DRIVE.on`.
- Minute code is untouched (freeze to 10 Dec).
