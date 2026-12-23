# NSL camera recognition pilot

This pilot fine-tunes MobileNetV3 Small to identify one isolated sign in an image, then scores short camera clips by averaging predictions over still frames. Train locally on the Mac with PyTorch MPS. The [historical GitHub repo](https://github.com/ML-Collective/Sign-to-Speech-for-Sign-Language-Understanding) is in `nsl_ml/vendor/Sign-to-Speech-for-Sign-Language-Understanding` at commit `d5e5a9f1f63a29d022348c6917631130ce09864c`. This pilot does not require its DeepStack server or old checkpoints.

The local smoke test exercised pixel deduplication (including conflicting labels), one MPS training epoch, checkpoint reload and MP4 scoring. It used synthetic images and clips, so it measured whether the pipeline runs, not NSL accuracy.

The [Lanfrica release](https://huggingface.co/datasets/Lanfrica/sign-to-speech-for-sign-language-understanding-a-case-study-of-nigerian-sign-language) is gated and licensed CC BY-NC 4.0. Use this dataset and its trained checkpoint in the research track. Keep assets and reports local; use independently collected and appropriately consented data for the product.

## Try the live webcam

Open [the local demo](http://127.0.0.1:8765/) in Chrome. Select **Start camera**, allow camera access, and hold one isolated sign for a second or two. Use **Stop camera** when finished. The preview is mirrored, but the model receives the original frame. Everything stays on your Mac; video is written only after you select **Save clip**.

If the page is offline, restart it from the workspace root with:

```sh
nsl_ml/.venv-camera/bin/python nsl_ml/camera_recognition/webcam_demo.py --local-review --open
```

The demo loads the saved Lanfrica checkpoint, displays its three strongest guesses, and labels low scores **Uncertain**. The score is a model estimate; the threshold does not reliably distinguish empty frames from signs. This is a quick camera trial for isolated signs. Use the separate video evaluation below to measure accuracy and false positives.

To collect an evaluation clip, choose the correct label yourself and enter a coded signer ID (such as `S001`) and a session ID (such as `session01`). Keep a signer's ID consistent across their sessions. Select **Record clip**, perform one sign, then select **Stop recording**. Takes end automatically after 12 seconds. Review the clip, correct the label if needed, and select **Save clip**. Choose **No sign** for clips of ordinary movement without signing. The demo uses no microphone.

Saved videos go to `nsl_ml/data/raw/own-nsl-test/webcam/`, with one row per saved video in `nsl_ml/data/raw/own-nsl-test/evaluation.csv`. The first save creates the folder and CSV. The evaluation command below reads these files directly.

## Collect the alphabet from the revised brief

Open [Guided alphabet collection](http://127.0.0.1:8765/collect) in Chrome. This is separate from quick webcam recognition and its held-out test clips. The collection page does not run recognizer predictions or use them as labels.

The signer follows **Get ready → Make your sign → Check & save**. Session codes and permission references are entered before opening the camera. The capture screen shows one letter and angle, a camera-position diagram, remaining counts and a preview. **Use this photo/video** saves and advances; **Retake** discards. Photos are captured at the supplied camera resolution, and no label or guide is burned into the media.

The [shared phone mode and deployment guide](WEB_DEPLOYMENT.md) describes separate signer links, automatic progress updates and persistent storage. The production collector runs at [collector.inconnova.com](https://collector.inconnova.com/collect) and stores confirmed photos, videos and label sheets in the private Hugging Face collection dataset.

To try a separate reviewer login on this Mac, open the coordinator page in Chrome at `http://127.0.0.1:8765/collect`, open a configured batch, and select **Give a reviewer access**. Create a link using a reviewer code and open it in Chrome. The link uses `localhost` and is reachable on this Mac only. The reviewer sees the queue and can check the label and media, then save an approval or a rejection with a reason. The act is recorded under the reviewer's assigned code. Local test links use a separate credential store from deployed links.

1. Open a batch (start with `batch01`). Enter the agreed NSL reference, the fluent reviewer’s ID, the movement-dependent letters they identified, and 2–6 representative pilot letters. Include a movement-dependent letter and an easily confused handshape. The pilot uses one photo at each of the six angles and one front video per chosen letter, per signer. These are app defaults for a small pilot, not quantities set by the brief.
2. Select the assigned signer code and enter the session and separate permission record reference. In **Make your sign**, choose which hand(s) you will use. You can change your selection between takes, and the sheet records the hand(s) chosen for each capture. Follow the camera position shown for the active letter. The angle is logged from the guided step when the signer confirms it; the camera feed does not independently measure the angle. The capture station requests 1080p at 30 fps and preserves the actual camera frame dimensions; a lower resolution will be shown when the device supplies one.
3. Take a photo or record the complete sign, review the preview, and confirm it for the sheet. No media is saved on discard. Use **Save as needs review** with a note when the angle obscures the sign or the sample is uncertain. It stays in the sheet without filling a quota. You can pick another letter from the progress table and return to missing takes later.
4. In **Review queue**, review the saved media against the agreed reference. Once a signer's own required practice takes are approved, that signer can select **Unlock main collection**. The coordinator can also unlock an approved signer from **Pilot approvals**. Each signer advances independently.
5. In the full phase, each signer has 5 photos × 6 angles per letter (780 photos). The recommended plan adds 3 front-view videos per letter (78 videos per signer); the setup also allows front videos only for the reviewer-identified movement letters. Pilot samples stay in the batch but do not reduce these full-stage counts.

Each batch is stored under `nsl_ml/data/raw/nsl-alphabet/<batch-id>/`. **Download labels.csv** exports the UTF-8 sheet for Excel or Google Sheets; the app already keeps that same sheet updated on this Mac. It stores the sign label, relative media path, signer, session, angle, signing hand, take, motion requirement, mirror flag, permission reference, and separate review status. Keep permission documents outside the media folder and use their codes only. Do not edit the live CSV while capturing. Review and assign dataset splits by signer before using any samples for training or evaluation.

## Download, deduplicate and train

From the workspace root, the local camera environment is already set up. To recreate it elsewhere, use Python 3.11 to make `nsl_ml/.venv-camera` and install [requirements.txt](requirements.txt).

```sh
nsl_ml/.venv-camera/bin/hf auth login
```

Sign in and get access on the [dataset page](https://huggingface.co/datasets/Lanfrica/sign-to-speech-for-sign-language-understanding-a-case-study-of-nigerian-sign-language) first. Use a read token with access to the gated repository. Enter it only in the Terminal prompt. Adding the token to Git credentials is unnecessary.

```sh
py=nsl_ml/.venv-camera/bin/python
camera=nsl_ml/camera_recognition
raw=nsl_ml/data/raw/lanfrica
clean=nsl_ml/data/processed/lanfrica-camera
run_dir=nsl_ml/outputs/lanfrica-camera

"$py" "$camera/prepare.py" download --target "$raw"
"$py" "$camera/prepare.py" clean --images "$raw/dataset/images" --output "$clean"
"$py" "$camera/run.py" train --data "$clean" --output "$run_dir"
```

The download fetches the pinned release's canonical class folders only (4,815 photos across 137 classes). It uses Hugging Face's HTTP download path, waits on rate limits, and reuses finished files if you rerun it. If you already have an authorized local copy, skip the download and point `--images` to the directory that holds the class folders. The clean step preserves the source and writes a physically deduplicated copy. It compares oriented RGB pixels, removes exact copies before splitting, and excludes images that carry conflicting class labels. It writes `audit.json`, `excluded.csv` and `images.csv`. This detects exact pixel copies, not near duplicates or multiple photos from the same signer.

The upstream train/test folders contain duplicate photos across splits; see the [split audit](../reports/lanfrica-nsl-review.md). The new validation split has one copy per image but no verified signer grouping, so its score is an internal development check. Training writes `best.pt` and `metrics.json`; the best checkpoint is selected by mean recall across classes. Use fresh output directories for new prep or training runs. To experiment with A–Z only, pass `--alphabet-only` during cleaning. Alphabet labels for signs that require motion are still only useful as still-image research targets.

## Score your own camera clips

Keep evaluation signers out of all training and tuning. Record one intended sign per clip, have the label reviewed by a fluent NSL signer, and frame both hands, face and upper body. Include clips of ordinary movement with no signing; label those `__no_sign__`. Copy [the evaluation CSV template](evaluation.example.csv), and use paths relative to your test video folder. Leave timestamps blank for a full clip, or provide a start and end in seconds.

```sh
"$py" "$camera/run.py" evaluate \
  --checkpoint "$run_dir/best.pt" \
  --videos nsl_ml/data/raw/own-nsl-test \
  --manifest nsl_ml/data/raw/own-nsl-test/evaluation.csv \
  --output "$run_dir/own-nsl-test.json"
```

Use the `predict` subcommand with `--checkpoint` and `--video` to try a single MP4. Low-confidence clips return `__uncertain__`; this is not a trained no-sign detector. The batch report measures accuracy (uncertain predictions count as misses on signed clips), coverage, per-class recall, and false positives on no-sign clips. Tune any confidence threshold on separate validation signers before running a final held-out evaluation. This frame model does not read motion-dependent signs reliably by design and does not translate continuous signing.
