# Text-to-sign research setup

Updated 17 December 2026. Output preference: accurate signing, primarily a 3D avatar.

## Selected model

[SignSparK](https://github.com/JianHe0628/SignSparK) is the selected downloadable generation research candidate. Its public release includes hand, body and facial-motion checkpoints and a companion [text-to-gloss/retrieval implementation](https://github.com/JianHe0628/SignSparK_Retrieval). It is a suitable candidate for the planned dictionary-plus-avatar approach, rather than a proven best model for NSL. No NSL evaluation or fine-tuning has occurred.

The main generation model learns motion conditioned on text and sparse signing keyframes. The retrieval pipeline translates text to glosses, retrieves isolated sign motions, then asks SignSparK to generate transitions. A standalone text-only motion command is also supplied here for execution experiments, without a dictionary. Its output is not validated signing.

Alternatives checked: SOKE publishes a multilingual generator architecture and tokenizer resources, but its README did not provide a clearly identified trained autoregressive-generator checkpoint. SignViP targets rendered video rather than the chosen 3D-avatar path. The lightweight Text2Sign release produces 64x64 clips, which is not an adequate basis for assuming readable finger detail. SignLLM's official page says the model will not be open-sourced. This choice is based on available assets, training support and output fit, not a cross-model NSL benchmark.

## Downloaded assets

| Location | Role |
| --- | --- |
| `models/signspark/{hand,body,face}/ema_0.9999_200000.pt` | Three generation streams, approximately 1.4B parameters each; 16.74 GB combined |
| `models/mclip/` | Multilingual text-conditioning encoder and tokenizer |
| `models/xlm-roberta-large/` | The M-CLIP backbone and configuration expected by the upstream constructor |
| `models/mbart-large-cc25/` | Full multilingual text-model initialization for future NSL text-to-gloss adaptation |
| `models/signspark-retrieval/t2g/CSL-Daily/` | Released Chinese Sign Language text-to-gloss example, not an English-to-NSL translator |
| `vendor/SignSparK/` and `vendor/SignSparK_Retrieval/` | Official source checkouts, with commits recorded in `model-manifest.json` |

The generation additions total 25.17 GB; all model assets together total approximately 30.31 GB, before the environment and source. Model revisions, individual sizes and authoritative hashes are pinned in `model-manifest.json`. All files passed checksum verification. No source training dataset was downloaded.

## Local environment and checks

An isolated native environment is installed at `.venv-generation`: Python 3.11.18, PyTorch 2.10.0, Transformers 4.56.1, and the dependencies in `requirements-generation.lock.txt`. It is separate from the older upstream Uni-Sign/CUDA environment, which has not been installed or validated.

The local adapter in `generation_runtime.py` constructs the architecture without unnecessary random-weight allocations, loads official checkpoints with `weights_only=True`, `mmap=True` and strict state matching, and loads tokenizer/config files locally. Non-persistent position/rotary buffers are recreated using their deterministic definitions. The upstream source files were not edited.

Verified on the Apple M5 using MPS:

- All three checkpoints matched the model state exactly.
- Short text-conditioned forward passes returned finite tensors with expected shapes: hand `[1,90,32]`, body `[1,60,32]`, face `[1,56,32]`.
- The retrieval project's 21 synthetic-data tests passed. They emitted 24 NumPy runtime warnings in dictionary distance calculations; real dictionary data still needs numerical/quality validation.

Reports: `reports/generation-preflight.json`, `reports/retrieval-tests.json`, and `reports/download-verification.json`. The download report's execution flags describe its checksum-only procedure; the generation report records actual checkpoint execution separately. These checks do not establish intelligibility, translation quality, live performance or NSL accuracy.

Repeat the execution check from this folder:

```bash
.venv-generation/bin/python check_generation.py --forward --device mps
```

To reproduce the environment, create a Python 3.11 virtual environment and install `requirements-generation.lock.txt` from this folder. To resume/reproduce model downloads, use `python3 download_models.py --workers 3`.

## Experimental text-to-motion command

```bash
.venv-generation/bin/python generate_motion.py \
  --text "Hello" --language-tag ASL \
  --frames 96 --steps 50 --device mps \
  --out outputs/experimental-motion.npz
```

The language tag should match the training-data language convention. An NSL tag by itself does not teach the model NSL. The example runs the released model in a research setting; it is not an assertion that the output correctly signs "Hello" in ASL.

The command integrates the learned vector field from noise and exports per-stream arrays plus provenance metadata. It encodes the prompt once and processes the streams sequentially. Both hand samples use the model's trained right-hand coordinate convention; the left hand must be converted before SMPL-X rendering. No ground-truth motion is fabricated, and no avatar video is rendered by this command.

## Local avatar preview

The approved SMPL-X v1.1 neutral model is installed at `models/smplx/SMPLX_NEUTRAL.npz`. With `requirements-rendering.txt` installed in `.venv-generation`, `render_motion.py` loaded the model and rendered all 96 motion frames at 768 × 768 and 20 fps. The 4.8-second H.264 preview and its first frame are in `outputs/avatar-preview.mp4` and `outputs/avatar-preview.png`. The sample used the experimental `Hello` prompt with an ASL tag. Signing accuracy has not been evaluated. The asset checksum and local playback check are in `reports/renderer-preflight.json`.

```bash
.venv-generation/bin/python render_motion.py \
  --input outputs/experimental-motion.npz \
  --out outputs/avatar-preview.mp4
```

The neutral NPZ came from the [official SMPL-X v1.1 download](https://smpl-x.is.tue.mpg.de/download.php) under the [SMPL-X Model licence](https://smpl-x.is.tue.mpg.de/modellicense.html). The local `models/` folder is excluded from Git. The [SMPL-X Body licence](https://smpl-x.is.tue.mpg.de/bodylicense.html) grants CC BY 4.0 for a subset of body assets. The full model's research download is limited to non-commercial use.

## What remains for the NSL avatar

1. **NSL motion data.** The generator uses 3D rotation and expression features. Validate body, hand and face motion estimation or motion capture on the NSL recordings. Some extraction tools also require separately licensed MANO assets.
2. **NSL text and dictionary adaptation.** Train an NSL text-to-gloss mapping, build the reviewed NSL motion dictionary and fine-tune the motion model. The downloaded CSL-Daily translator is a reference implementation.
3. **Application integration.** Connect speech transcription and typed text to the NSL path, convert generated motion to the target avatar rig, and validate signing with fluent Deaf NSL signers.

## NSL data schema

The upstream LMDB records contain `language`, `translation`, `gloss`, `segment`, `left_features`, `right_features`, `body_features`, and `face_features`. Features are 6D joint rotations plus facial-expression coefficients; see `vendor/SignSparK/DATA.md`. Preserve raw video so the generation representation and recognition representation can be extracted independently. Alphabet collection is a separate pilot; full phrase/sentence generation needs paired natural NSL sentences and translations.

## Training and licensing

The upstream generation trainer targets Linux NVIDIA CUDA. Its Dockerfile and pinned CUDA requirements are supplied under `vendor/SignSparK/`; no GPU image has been built or Linux training run validated here. Native MPS forward checks are not a validation of full training on the Mac. Profile actual sequences before choosing a GPU server; no paid compute has been started.

SignSparK code is Apache 2.0, while its released weights are for non-commercial research under the source-data terms. The retrieval release is also research-only. The existing Uni-Sign weights are non-commercial. A commercial product still requires a compatible licensing route or replacement training initialization. The SMPL-X asset licence is separate from both model and code licences.

Sources: [generation release](https://huggingface.co/LionelLow/SignSparK), [official code](https://github.com/JianHe0628/SignSparK), [retrieval release](https://huggingface.co/LionelLow/SignSparK_Retrieval), [SOKE](https://github.com/2000ZRL/SOKE), [SignViP](https://github.com/umnooob/signvip/), [Text2Sign](https://huggingface.co/xiaruize/text2sign).
