# NSL camera recognition pilot

This pilot fine-tunes MobileNetV3 Small to identify one isolated sign in an image, then scores short camera clips by averaging predictions over still frames. Train locally on the Mac with PyTorch MPS. The [historical GitHub repo](https://github.com/ML-Collective/Sign-to-Speech-for-Sign-Language-Understanding) is in `nsl_ml/vendor/Sign-to-Speech-for-Sign-Language-Understanding` at commit `d5e5a9f1f63a29d022348c6917631130ce09864c`. This pilot does not require its DeepStack server or old checkpoints.

The local smoke test exercised pixel deduplication (including conflicting labels), one MPS training epoch, checkpoint reload and MP4 scoring. It used synthetic images and clips, so it measured whether the pipeline runs, not NSL accuracy.

The [Lanfrica release](https://huggingface.co/datasets/Lanfrica/sign-to-speech-for-sign-language-understanding-a-case-study-of-nigerian-sign-language) is gated and licensed CC BY-NC 4.0. Use this dataset and its trained checkpoint in the research track. Keep assets and reports local; use independently collected and appropriately consented data for the product.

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
