# NSL data collection for recognition and signing output

The product needs both directions: signing → text and text → signing. Collect complete video, rather than only alphabet images or extracted hand positions. Preserve original recordings so different pose extractors and visual encoders can be compared later.

For the A–Z pilot on this Mac, use the [guided alphabet capture workflow](camera_recognition/README.md#collect-the-alphabet-from-the-revised-brief). It saves clean photos and videos plus a batch label sheet, with separate progress for both signers and each required camera angle.

## Collect three linked resources

| Resource | What to record | What it supports |
| --- | --- | --- |
| Dictionary / isolated signs | One sign per clip; stable sign ID, meaning, usage example, language variety and signer; multiple signers and repetitions | Dictionary, isolated recognition and vocabulary reference |
| Natural sentences / phrases | Complete naturally signed utterances paired with fluent written translations, full clip boundaries and signer/session IDs | Continuous recognition, sign-to-text translation and future text-to-sign generation |
| Speech evaluation set | Consented audio and accurate transcripts for the accents, languages, devices and noise conditions intended for the product | Checking and adapting the speech input component |

Dictionary clips alone are not sufficient supervision for fluent sentence generation. Word labels and sentence translations are different kinds of annotation; keep them separate. If collecting glosses, have qualified NSL annotators define them rather than assuming English word order.

## Capture

- Record fingers clearly while keeping both hands, face and upper body in frame throughout the signing. Avoid cropped fingertips, motion blur, backlighting and camera movement.
- Preserve the original resolution and frame rate. A practical capture target is 1080p at 30 fps, testing 60 fps where finger detail requires it and storage allows. This is a collection starting point, not a model requirement.
- Include different signers, skin tones, handedness, clothing, recording devices, backgrounds and lighting. Record signer and session identifiers so these factors can be audited without using names in training manifests.
- Label the intended language variety and retain valid variants. Keep unrelated sign languages or signing systems identifiable instead of silently pooling them as NSL.
- Capture natural sentence speed and transitions. Include pauses, ordinary movement and no-sign examples for the live-camera path.
- Work with Deaf NSL contributors on prompts, meanings and reviews. Record clear permission for the intended training, redistribution and product use separately; retain provenance and usage restrictions with the asset records.

## Annotation files

Two empty templates are provided in `data/`:

- `dictionary.example.csv`: one reviewed entry per sign variant; link to the original video and optional motion representation.
- `sentences.example.csv`: one row per sentence segment, with time bounds, written translation, signer/session and split.

Use relative video paths where possible. Do not enter fabricated samples as training data. Leave motion paths empty until extracted. Keep restricted asset metadata in an access-controlled annotation store; the templates do not authorize any public sharing.

At minimum, validate that every referenced video exists, time bounds fall within the clip, translations are reviewed, required labels are populated, and duplicate footage does not cross splits. These templates are collection schemas, not input files already supported by the upstream Uni-Sign trainer.

## Split and evaluate

Plan train/validation/test assignment by signer before training. Keep a recording session and its cropped/augmented derivatives in the same split. Reserve unseen signers for validation and final testing. Choose hyperparameters using validation only and keep final test results separate.

Recognition evaluation should include per-class accuracy, unseen-signer performance, fingerspelling, no-sign false positives and camera latency. Sentence output needs translation evaluation and direct intelligibility/meaning assessments from fluent NSL signers. A generated person that looks realistic may still sign incorrectly.

Start with a reviewed pilot of a limited vocabulary plus complete phrases, test the collection and annotation workflow, then scale it. No sample count can guarantee coverage or model quality in advance; use pilot learning curves and error analysis to decide what additional data to record.
