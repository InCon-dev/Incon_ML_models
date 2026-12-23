# Shared phone collection

The public collection website is hosted on Vercel at [collector.inconnova.com](https://collector.inconnova.com/collect). The local collector is available at [the collection page](http://127.0.0.1:8765/collect). The local mode trusts the coordinator on this Mac, so keep that server on loopback.

The shared web mode uses HTTPS and private access links. The coordinator can configure 2–20 coded signer IDs in a new batch and create or revoke their links. A reviewer can create more batches for one or more signers assigned to the current batch, using the existing plan or a new plan. Active signer and reviewer invitations for the assigned participants carry over to those batches. Participants select their assigned batches from **Your batches**. Signers can see their team's aggregate counts and their own detailed angles. Reviewers can approve, reject, or flag outstanding takes, and the sheet records the code from their login. The coordinator manages invitations, CSV exports, and individual pilot approvals.

**Dataset statistics** opens with the current batch selected. Use **Dataset scope** to select any assigned batch or **All assigned batches**, or select a batch name in the contribution table. All totals and label coverage follow the selected scope, including alphabet letters, words, sentences, and gestures. The training candidate counts use approved main-stage takes with a permission record reference and a content hash, merging exact duplicates and excluding content with conflicting labels. This view reports dataset preparation statistics. Model training and evaluation results are tracked outside the collector.

For words, sentences, or gestures, reviewers use **Batches** to select a dataset type and add at least one task to each of **Practice tasks** and **Main tasks**. Each task has a name, recording instructions, a media type and a target per signer. Tasks that use both photos and videos have separate counts. Signers follow the tasks in their assigned batch, and their own approved practice takes unlock their main tasks.

In **Review**, enter the confirmed label and, when needed, the written translation and its language code. Sentence approvals require a written translation. For videos, type the sign’s start and end times in seconds or mark each one with **Use current time**. Approval stores the annotation in the batch’s `labels.csv` alongside the task, capture and reviewer details. Existing alphabet and typed sheets are read automatically and facial annotation columns are appended when the sheet is next written.

Saved takes update the media and labels.csv together. Visible pages check for new progress every eight seconds on Vercel, every 3.5 seconds locally, and on returning to the page. A pending preview is kept until the signer saves or discards it. After a network failure, they can retry the same save without creating another row.

After starting the camera, signers can turn on **Show hand, body and face landmarks** to check framing. Tracking runs in the browser with MediaPipe and draws over the live preview. The saved photo or video uses the original camera frame. The mobile preview shows the full frame and follows the camera orientation. The deployment staging script and Docker build prepare the tracking assets automatically. To enable them in a direct local run, use `python3 nsl_ml/camera_recognition/prepare_landmark_assets.py` first. The pinned runtime and model sources are declared in that script.

## Facial gestures and nonmanual markers

Reviewers can annotate facial movements for any dataset type and for both photos and videos, including previously approved captures. Under **Facial gestures and nonmanual markers**, select whether a marked gesture is present, absent, or unclear. Add one event per visible movement (brows, eyes/gaze, mouth, cheeks/nose, head, or a combined expression), describe the movement, and record its NSL meaning in context when known. Video events have independent start and end timestamps and may overlap. The signed label and translation and the facial caption are stored together without making the facial annotation a replacement for the signed label. This follows the independent time-alignment approach described in the [Auslan Corpus annotation guidelines](https://media.auslan.org.au/django-summernote/2024-11-29/AuslanCorpusAnnotationGuidelines_2024v2.0.pdf), with NSL meanings confirmed by the NSL reviewer.

By default, saving a facial review extracts features from the original media. Reviewers can also generate tracking before saving or disable automatic extraction for a particular take. A failed extraction still permits a manual caption. The CSV stores the facial review status, caption, independent events, reviewer, timestamp, feature file path, and detected/sample frame counts. The referenced private JSON file contains 142 expressive facial landmark positions, 52 MediaPipe blendshape coefficients, and a 4×4 face transformation matrix for each detected face, sampled at 8 Hz for videos or once for a photo. Missing detections are stored explicitly as null. Each feature file records the source sample ID and media hash. The dashboard reports facial annotations and feature availability for the selected batch scope. The model's numerical outputs describe visible facial movement; linguistic meaning is supplied by the NSL reviewer.

Tracking processes one frame at a time in a dedicated web worker where supported, prioritizes hand resolution, and adjusts cadence to inference time. The body model runs less frequently. The hand overlay uses the [One Euro filter](https://gery.casiez.net/1euro/) and wrist-based association to reduce jitter and briefly fade a missing hand. When the signer has selected a signing hand and a visible body wrist is missing from hand detections, the worker can retry a small wrist-centered crop, following the [pose-guided region approach](https://www.research.google/blog/mediapipe-holistic-simultaneous-face-hand-and-pose-prediction-on-device/). Very short dropouts fade and expire. The main-thread compatibility path limits processing frequency. Run `node nsl_ml/camera_recognition/tests/hand_stability.mjs` for synthetic jitter, continuity, dropout and crop geometry checks. Actual sign-language landmark quality depends on camera conditions and needs validation on NSL clips.

## Vercel and Hugging Face

- [Vercel project](https://vercel.com/in-con/incon-nsl-collector) serves the HTTPS website and the authenticated collection and review endpoints.
- [Private Hugging Face dataset](https://huggingface.co/datasets/Tomcyrus/incon-nsl-collection) retains the original media, per-batch `labels.csv` and `protocol.json`, invitation hashes and the internal ledger index. Each saved take commits the original file and its label together. Concurrent changes use the previous repository commit as a precondition and are retried against the updated ledger.
- [Private Hugging Face bucket](https://huggingface.co/buckets/Tomcyrus/incon-nsl-collection) temporarily holds upload parts for recordings and high-resolution photos. The parts are removed after the final dataset commit succeeds. The existing photo and video limits are 12 MiB and 32 MiB respectively.

The production coordinator link is stored in `.runtime/collector-access/coordinator-link.txt` under the `nsl_ml` directory. Open it privately to create a batch and invite signers and reviewers. Choose **Create batch and invite reviewers first** if a fluent reviewer still needs to confirm the alphabet reference, pilot letters and movement list. Once confirmed, each signer's practice opens. After all of their required practice takes are approved, the signer can select **Unlock main collection** regardless of other signers' progress. The coordinator can also unlock any approved signer via **Pilot approvals**, and can add more signers to batches with individual unlocks, up to 20. Save each participant's personal access link. Replacing or revoking a shared invitation updates all batches linked to that credential. The signer may choose their signing hand for each take. Coordinator access is required to download label sheets.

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
