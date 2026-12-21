# Shared phone collection

The public collection website is hosted on Vercel at [collector.inconnova.com](https://collector.inconnova.com/collect). The local collector is available at [the collection page](http://127.0.0.1:8765/collect). The local mode trusts the coordinator on this Mac, so keep that server on loopback.

The shared web mode uses HTTPS and private access links. The coordinator can configure 2–20 coded signer IDs in a batch and create or revoke their links. A signer link allows collecting under its assigned signer ID and batch. Signers can see the team's aggregate counts and their own detailed angles. A reviewer link opens the review queue and media for one batch. Reviewers can approve, reject, or flag outstanding takes, and the sheet records the code from their login. The coordinator manages batch setup, invitations, CSV export and pilot sign-off.

Saved takes update the media and labels.csv together. Visible pages check for new progress every eight seconds on Vercel, every 3.5 seconds locally, and on returning to the page. A pending preview is kept until the signer saves or discards it. After a network failure, they can retry the same save without creating another row.

## Vercel and Hugging Face

- [Vercel project](https://vercel.com/in-con/incon-nsl-collector) serves the HTTPS website and the authenticated collection and review endpoints.
- [Private Hugging Face dataset](https://huggingface.co/datasets/Tomcyrus/incon-nsl-collection) retains the original media, per-batch `labels.csv` and `protocol.json`, invitation hashes and the internal ledger index. Each saved take commits the original file and its label together. Concurrent changes use the previous repository commit as a precondition and are retried against the updated ledger.
- [Private Hugging Face bucket](https://huggingface.co/buckets/Tomcyrus/incon-nsl-collection) temporarily holds upload parts for recordings and high-resolution photos. The parts are removed after the final dataset commit succeeds. The existing photo and video limits are 12 MiB and 32 MiB respectively.

The production coordinator link is stored in `.runtime/collector-access/coordinator-link.txt` under the `nsl_ml` directory. Open it privately to create a batch and invite signers and reviewers. Choose **Create batch and invite reviewers first** if a fluent reviewer still needs to confirm the alphabet reference, pilot letters and movement list. The invited reviewer can complete that confirmation through their account; the signers' waiting pages automatically transition to the practice round. The coordinator can add additional distinct signer codes to the same batch before full-stage sign-off, up to 20 signers. Each participant uses their own link. Save the original link so the participant can sign in again after their browser cookie expires. The signer may choose their signing hand for each take. Reviewers have access only to their assigned batch, and coordinator access is required to download its label sheet or unlock the full stage.

To redeploy after source changes from the workspace root, stage only the website and its server code, then run:

```sh
python3 nsl_ml/camera_recognition/prepare_cloud_deployment.py
npx --yes vercel@69.6.0 deploy --prod --yes --scope in-con --cwd nsl_ml/.runtime/collector-deploy
```

The existing production environment contains `NSL_PUBLIC_ORIGIN`, `NSL_HF_DATASET`, `NSL_HF_BUCKET`, `NSL_ADMIN_TOKEN_SHA256` and the server-only `HF_TOKEN`. The personal Hugging Face write credential was used with the account holder's approval. Never include these credentials or the private collection data in the staged source. Monitor [Hugging Face rate limits](https://huggingface.co/docs/hub/en/rate-limits) and the hosting plan during large, concurrent collection sessions.

## Verified locally

- Concurrent HTTPS uploads from separate signer sessions: no lost CSV rows, and distinct angle counts for each signer.
- Independent 390px Chrome contexts using a simulated camera: sign-in, session setup, photo preview, file-camera fallback and progress appearing on the other screens without refresh.
- Shared-mode signer permissions, link replacement/revocation, and denied access to other signers' media, the batch sheet or review actions.
- Reviewer sign-in, video approval, photo rejection, signer progress after rejection, and revocation of a reviewer session.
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

4. Open coordinator-link.txt in the browser to sign in and create the batch. Use **Give signers phone access** for signers or **Give a reviewer access** for reviewers. Give each person their own link. Try one photo and video from an actual phone before starting the full batch.

Keep a single collector instance for this CSV storage implementation. Multiple phones work concurrently, but multiple app replicas would require a shared database and object storage. Back up the persistent collection directory, including protocol.json, labels.csv, media folders and the .phone-access.json and .review-access.json invitation records. Keep backups private and test that they restore before relying on them.

For managed Docker hosting, use the same Dockerfile, set NSL_PUBLIC_ORIGIN and NSL_ADMIN_TOKEN_SHA256, and mount a persistent disk at /var/data owned by UID 10001. The platform must terminate HTTPS, preserve the original Host header and accept request bodies up to 32 MiB. The collector itself is collection-only in shared mode: live ML predictions remain a separate local research demo.
