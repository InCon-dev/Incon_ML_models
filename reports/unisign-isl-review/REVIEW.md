# Review: tal1569/unisign-isl

Reviewed 16 December 2026. Source: [Hugging Face dataset](https://huggingface.co/datasets/tal1569/unisign-isl). Inspected revision: `946998183e2b9cef331b6e13428fdc8045142982`.

## Recommendation

Useful as a reference for organising paired sign videos, landmarks and dictionary labels, and potentially for testing an ingestion pipeline. It is an **Israeli Sign Language (ISL) dataset**, rather than Nigerian Sign Language training ground truth or a downloadable trained model. Hebrew/English translations describe ISL signs; they do not make those signs NSL. The similar name does not establish that it belongs to the ZechengLi19/Uni-Sign model project.

Auxiliary motion pretraining could be investigated later, retaining language-specific labels and testing whether it improves NSL performance against a baseline without this additional data. Do not mix its labels into the NSL vocabulary or use its videos as Nigerian dictionary entries without NSL verification. It is not evidence that the planned text/speech-to-sign product can already be trained end to end.

## Verified file inventory

Derived from the repository API at the inspected revision; see `repository-metadata.json` and `inventory-summary.json`.

| Item | Count / size |
| --- | --- |
| Video class folders | 115 |
| Videos | 1,838 |
| Skeleton JSON files | 1,838 |
| Videos per class folder | 15–30 |
| Video bytes | 14,850,158,708 |
| Skeleton bytes | 898,203,512 |
| Total repository bytes | 15,748,446,709, about 15.75 GB |
| Other files | README, `.gitattributes`, `words.xlsx` |
| Model checkpoints | None found |

After removing the skeleton filename suffix `_R` and ignoring file extensions, all 1,838 video stems match skeleton stems in the same class folder. This is a filename-pairing check, not a check of video contents, landmark alignment or annotation correctness.

Most filenames encode participant IDs `p01`, `p02` or `p03`. This suggests limited signer diversity; participant identity was not independently verified. No explicit train/validation/test manifests were present in the file inventory. Splits would need careful construction by signer/source recording rather than random clip assignment.

## Landmark compatibility

Inspected one sample: [aba_var01_p01_t01_R.json](https://huggingface.co/datasets/tal1569/unisign-isl/blob/946998183e2b9cef331b6e13428fdc8045142982/skeletons/aba/aba_var01_p01_t01_R.json).

Its metadata describes normalized MediaPipe image-space x/y coordinates, 14 selected pose points, 13 selected face points and up to 21 points for each hand. The sample explicitly drops z coordinates. It contains 56 frames, with left-hand landmarks present in 45 frames and no right-hand landmarks. Without reviewing the matching video, this does not establish a tracking error or general dataset quality issue.

The downloaded Uni-Sign code instead uses a COCO WholeBody/RTMPose 133-point layout and its own preprocessing. These JSONs cannot be loaded unchanged into that code. Options are to re-extract the original videos with the expected extractor, or implement and validate a representation adapter. The reduced face/pose subset cannot supply every missing joint through simple renaming.

## Documentation and licensing observations

The dataset card lists MIT. It also says some original footage comes from the Institute for the Advancement of Deaf Persons in Israel's YouTube channel, alongside additional participant recordings. The card does not provide enough original-footage permission detail to assume that the repository's MIT tag settles all commercial reuse rights. No separate licence file was present in the inspected inventory.

The card contains placeholder documentation for the skeleton schema and project/paper links. Hugging Face's viewer currently fails with a JSON schema error. The inspected JSON sample itself parsed successfully; the viewer error does not establish that the video or skeleton assets are corrupt. A custom loader should explicitly read the per-clip `metadata` and `frames` structure.

Only the repository metadata, dataset card and one skeleton sample were downloaded for this review. The full dataset and raw videos were not downloaded, and no training or inference was performed.
