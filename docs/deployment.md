# Putting the apps online

```
iPhone app ──uploads scan──▶ Storage ──trigger──▶ Cloud Function ──creates──▶ scans/{id}, status 0
                                                                                 │
                              worker (your own server) ◀──is told by Firestore───┘
                                 │ 1. claims the scan (status 1), renews a lease while working
                                 │ 2. runs the engine
                                 └▶ comparisons/{id}.*, stats/{id}, status 2 ──▶ push notification
```

The worker only makes outgoing connections: no open port, public IP or API key. If it stops halfway, the lease expires and another worker, or the same one after a restart, takes the scan again. After three crashes on the same scan it gives up and marks the scan as failed.

Firebase runs the Cloud Function once per upload and does not retry it. So every five minutes the worker also looks for scans uploaded in the last day that were not registered, and registers them itself.

## Firebase

```bash
cd src/firebase
firebase deploy --only functions,firestore,storage
```

The 3D viewer of the web app downloads the models from Storage, and the browser allows it only for the sites listed in `storage.cors.json`. Check the addresses, then apply them once:

```bash
gcloud storage buckets update gs://pmds-project.firebasestorage.app --cors-file=src/firebase/storage.cors.json
```

What changes for a project that ran the first version:

- `get_all_pending` no longer exists; the CLI asks to delete it. The secrets `api-key-backend` and `backend-service-account-key` are not used any more.
- Storage rules read Firestore. The first deployment asks to grant that permission.
- Users can only read their own scans and results; levels 1 and 2 read all. Disabled users lose access at once.
- Creating users from a CSV file and deleting all scans now need level 2. A level 1 user could create superusers before.
- Push tokens move from `users` to `fcm_tokens`, which clients cannot read. Each phone moves its own the next time the app starts.
- Functions run on Python 3.13.

## Worker

On the server, with a service account that can read and write Firestore and Storage:

```bash
cd src/server
GCP_CREDENTIALS_FILE=/etc/pmds/secrets/gcp_credentials.json docker compose -f docker-compose.prod.yml up -d --build
```

Add `--scale worker=3` to analyse three scans at the same time. Settings: `GCP_PROJECT_ID`, `FIREBASE_STORAGE_BUCKET` (deduced from the project when missing), `WORKER_NAME`.

## Trying everything on one computer

The emulators replace Firebase, with a made-up project that cannot reach the real one. They need Java 25 or newer and the Firebase CLI.

```bash
cd src/firebase && firebase emulators:start --project demo-cadmatch
cd src/flutter/cad_match_webapp && flutter run -d chrome --dart-define=USE_EMULATORS=true
```

Create a user in the emulator page (http://localhost:4000): first the login, then a document `users/{uid}` with `level: 2` and `enabled: true`. On macOS, start the emulators with `OBJC_DISABLE_INITIALIZE_FORK_SAFETY=YES`.

The iPhone app takes the project from `ios/Runner/GoogleService-Info.plist`. To run it on the emulators, set `PROJECT_ID` to `demo-cadmatch` and `STORAGE_BUCKET` to `demo-cadmatch.firebasestorage.app` in that file for the time of the test, and do not commit the change.

## Apps

```bash
cd src/flutter/cad_match_webapp && flutter build web && firebase deploy --only hosting
cd src/flutter/cad_match && flutter build ipa
```

The iOS project uses Swift Package Manager. Build it from a folder **without spaces in its path**: a Firebase plugin fails otherwise. Guided photos need iOS 17 and an iPhone with LiDAR. Neither scanning mode works in the simulator.
