# Drive mode: requirements (brief 052, B1-B2)

- R1 (B1) The GitHub Pages build offers "Export session JSON". Pages stays key-free: no lazarus or ingest token is ever stored or sent from sudocreate258.github.io.
- R2 Drive mode starts only after the contributor ticks "the car is parked", and stops only after a deliberate second tap.
- R3 No sound, speech or prompt while a drive is recording.
- R4 Sitting-only posture model: head, neck, upper back, shoulders.
- R5 A drive is its own record type (`nymbus.drive_session.v1`), not a minute. Minutes are frozen until 10 Dec; no write to core_twinminute or any twin table.
- R6 Every value is flagged estimate (camera angle differs from the desk).
- Out of scope: B3 (Taildrop import into the twin) needs the owner's OK.
