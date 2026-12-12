# Offline Complaint Queue & Sync — Browser Verification Checklist

1. **App Shell Caching & Privacy Check (Online)**
   - Sign in as a passenger at `http://127.0.0.1:8000/`.
   - Open Chrome/Edge DevTools -> **Application** -> **Service Workers** and confirm `/service-worker.js` (`rail-madad-shell-v9`) is activated.
   - Check **Cache Storage** -> `rail-madad-shell-v9`: confirm it contains `/`, `/static/styles.css`, `/static/offline-queue.js`, and `/static/app.js`, and **no** `/api/*` endpoints.

2. **Offline Preparation & Emergency Guidance**
   - In DevTools -> **Network**, switch throttling to **Offline**.
   - Reload the page (`Ctrl+R`): verify the offline app shell loads cleanly and shows the `#offline-banner` warning (*complaints saved offline stay on device and have NOT reached railway staff; call 139 / 112 for emergencies*).
   - Type `"smoke and sparking wire in coach B2"` into the description box: confirm the inline `#offline-emergency-inline` warning highlights immediately that queued drafts have not reached staff.

3. **Draft Persistence, Attachment Validation, Edit & Delete**
   - Attach an invalid/oversized file or >5 files: verify the existing type/count/size error blocks it cleanly.
   - Attach a valid small image/audio file and click **Save draft locally** (or **Save offline to queue**).
   - Refresh the page while offline: confirm the queued draft reappears under **Offline complaint queue** with `Pending` status and unique `RMQ-...` idempotency key.
   - Click **Edit**, modify the text, click **Save draft locally**, and verify the same `RMQ-...` draft updates in place. Add a second draft and click **Delete** to confirm draft deletion removes it from IndexedDB.

4. **Reconnection, Manual Retry Fallback & Cleanup**
   - Switch DevTools **Network** back to **Online** (if expired, sign in again when prompted; expired sessions keep failed drafts in IndexedDB instead of discarding them).
   - Confirm queued draft transitions through `Syncing` -> `Submitted` (automatically on reconnect/Background Sync or via **Sync queued now** / **Retry**).
   - In DevTools -> **Application** -> **IndexedDB** -> `rail-madad-offline-db` -> `pending_complaints`, confirm synced drafts and attachment blobs have been purged from device storage.

5. **Cross-Account Protection**
   - Queue a draft while signed in as Passenger A (`pax1@example.in`), sign out, and sign in as Passenger B (`pax2@example.in`).
   - Confirm Passenger B sees the draft marked `Locked to pax1@example.in` (`Failed` / disabled sync) and cannot submit it under Passenger B's account (clicking **Delete** removes it cleanly).
