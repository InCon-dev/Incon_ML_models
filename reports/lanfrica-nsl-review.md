# Lanfrica Nigerian Sign Language dataset review

Use this release for a non-commercial experiment on isolated sign recognition from images. Keep collecting video for motion-dependent signs, continuous recognition and the 3D avatar.

## What is available

- The [ML-Collective repository](https://github.com/ML-Collective/Sign-to-Speech-for-Sign-Language-Understanding) points to the Lanfrica dataset. Its default branch, `master`, was at [`d5e5a9f`](https://github.com/ML-Collective/Sign-to-Speech-for-Sign-Language-Understanding/commit/d5e5a9f1f63a29d022348c6917631130ce09864c) when checked. The October 27, 2026 commit adds a plain-language summary and version information in the README. It does not update a model, dataset or training code.
- The [GitHub README](https://github.com/ML-Collective/Sign-to-Speech-for-Sign-Language-Understanding/blob/d5e5a9f1f63a29d022348c6917631130ce09864c/README.md) describes the project and demo. The Git tree contains Git LFS pointers for the YOLO and SSD model assets; the model binaries were not downloaded or tested. The webcam demo sends individual frames to a detector and speaks a predicted label.
- The [IJCAI paper](https://ijcai.org/proceedings/2022/855) describes roughly 5,000 still images for 137 isolated classes, with class labels and bounding boxes in YOLO and PASCAL VOC formats. For motion-heavy signs the authors photographed a representative instant, so these labels are not evidence of full movement. The [Hugging Face dataset card](https://huggingface.co/datasets/Lanfrica/sign-to-speech-for-sign-language-understanding-a-case-study-of-nigerian-sign-language) says access is gated and lists a [CC BY-NC 4.0 licence](https://creativecommons.org/licenses/by-nc/4.0/). Use independently collected data with consent that covers the intended product, or obtain separate permission for commercial use of this material.

## Split audit

The [public Hugging Face file metadata](https://huggingface.co/api/datasets/Lanfrica/sign-to-speech-for-sign-language-understanding-a-case-study-of-nigerian-sign-language/revision/32aa54e8cc40cd93cadfeb5c99c21f558c00190a?blobs=true) describes dataset revision `32aa54e` (October 31, 2024). Across all copies, its 14,718 JPEG paths reduce to 4,815 distinct image hashes. The class directories under `dataset/images/` include all A–Z labels (1,230 images in those folders) and 137 class directories in total.

| Published folders | Train JPEG paths | Test JPEG paths | Exact image hashes shared across train and test |
| --- | ---: | ---: | ---: |
| `dataset_YOLO/train/` and `dataset_YOLO/test/` | 3,873 | 1,101 | 159 |
| `train/` and `test/` | 4,333 | 596 | 114 |

Counts compare the sets of image content hashes from the Hub metadata, using LFS SHA-256 where present and Git blob ID otherwise. No media or individual annotation files were downloaded. This catches exact duplicates in the published split folders; it cannot detect near duplicates, shared people or sessions. The public file inventory did not show a signer/session manifest. The model checkpoints' original training splits were not independently verified.

## First experiment

1. Have fluent Deaf NSL signers verify which published letters and isolated signs match the variants our project intends to support. Use the other class names as candidates for the [dictionary](../DATA_COLLECTION.md).
2. With authorized access, start from the class-organized image folders and deduplicate by content. Train a small image model for verified static signs. Compare a model trained on our pilot data with one initialized using the Lanfrica images and then adapted on the same pilot data.
3. Use only our own held-out signers to compare the two models. Track per-sign results and camera false positives on no-sign footage. Keep all recordings from a given signer in the same split.
4. Keep complete isolated sign videos for motion-dependent recognition. Collect natural signed sentences and reviewed text translations for continuous recognition and text/speech-to-sign. Preserve both hands, face and upper body so the project can extract temporal features for Uni-Sign and fit 3D signing motion for the [avatar path](../GENERATION_SETUP.md).
