# Shared phone collection

The local collector is at [the collection page](http://127.0.0.1:8765/collect). It is not available on the public web yet. The local mode trusts the coordinator on this Mac; do not expose that mode through a tunnel or public port.

The shared web mode uses HTTPS and private access links. The coordinator can configure 2–20 coded signer IDs in a batch and create or revoke their links. A signer link only allows collecting under its assigned signer ID and batch. Signers can see the team's aggregate counts and their own detailed angles; only the coordinator can retrieve media, download the sheet, make review decisions and unlock the next stage.

Saved takes update the shared media folder and labels.csv together, under one process lock. Visible pages check for new progress every 3.5 seconds and on returning to the page. A pending preview is kept until the signer saves or discards it. After a network failure, they can retry the same save without creating another row.

## Verified locally

- Concurrent HTTPS uploads from separate signer sessions: no lost CSV rows, and distinct angle counts for each signer.
- Independent 390px Chrome contexts using a simulated camera: sign-in, session setup, photo preview, file-camera fallback and progress appearing on the other screens without refresh.
- Shared-mode signer permissions, link replacement/revocation, and denied access to other signers' media, the batch sheet or review actions.
- The Docker collector image starts without downloading or installing the ML checkpoints. A mounted collection volume preserves the batch after container replacement.

Run the browser test on this Mac from the workspace root with:

```sh
node nsl_ml/camera_recognition/tests/shared_collection_smoke.mjs
```

It creates temporary test credentials, a temporary HTTPS certificate and synthetic media, then removes them. It does not publish the collector or alter real collection data. Real iPhone/Android camera permissions, recording formats and mobile-network behavior still need a device check after deployment. JPEG photos and MP4, MOV or WebM videos can use the phone-camera/file fallback; HEIC photos are not accepted.

## Deploy later to a server with Docker

Use a hostname pointing at the server, working ports 80/443, and persistent storage with sufficient space for the original media. The [Compose file](compose.yaml) starts one collector behind Caddy HTTPS. The collector stores all batches and invite hashes in its named data volume.

1. Prepare private coordinator credentials outside the source checkout. Replace the example hostname and output directory:

   ```sh
   nsl_ml/.venv-camera/bin/python nsl_ml/camera_recognition/prepare_web_access.py \
     --origin https://collect.example.org --output /private/location/nsl-collector-access
   ```

2. Transfer the application source and the private collector.env to the server. Keep coordinator-link.txt private; anyone holding that link controls the collector.
3. On the server, start from this application's source root:

   ```sh
   docker compose --env-file /private/location/nsl-collector-access/collector.env \
     -f nsl_ml/camera_recognition/compose.yaml up -d --build
   ```

4. Open coordinator-link.txt in the browser to sign in, create the batch, then open **Give signers phone access** and create a private link for each signer. Send each person only their own link. Take one photo and video from an actual phone and verify them before starting the full batch.

Keep a single collector instance for this CSV storage implementation. Multiple phones work concurrently, but multiple app replicas would require a shared database and object storage. Back up the entire persistent collection directory, including protocol.json, labels.csv, media folders and .phone-access.json. Keep the backup private and test that it restores before relying on it. Do not remove the data volume when restarting or updating the service.

For managed Docker hosting, use the same Dockerfile, set NSL_PUBLIC_ORIGIN and NSL_ADMIN_TOKEN_SHA256, and mount a persistent disk at /var/data owned by UID 10001. The platform must terminate HTTPS, preserve the original Host header and accept request bodies up to 32 MiB. The collector itself is collection-only in shared mode: live ML predictions remain a separate local research demo.
