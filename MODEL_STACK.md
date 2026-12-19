# Model recommendation for the complete NSL product

Updated 17 December 2026 after the product scope and preference for a 3D signing avatar were clarified. Data collection is in progress. This is a development recommendation; no checkpoint has been validated on the project's NSL data.

## Decision

Develop a system with separate recognition, speech and sign-output components. Keep the downloaded Uni-Sign weights as a recognition/translation research baseline, and use Whisper large-v3-turbo as the initial speech transcription candidate. SignSparK is now downloaded and locally execution-checked as the generation research candidate. Build an NSL dictionary and parallel sentence corpus before adapting the text-to-gloss, retrieval and motion components. See [GENERATION_SETUP.md](GENERATION_SETUP.md) for precise ready/pending status.

There is not enough evidence to name a single best NSL model before data collection and evaluation. I have not verified a downloadable checkpoint that already provides all the requested capabilities in NSL. New unified-model research does not establish that it can be fine-tuned, licensed and deployed for this product.

| Product feature | Recommended development approach | Status |
| --- | --- | --- |
| Camera recognition | Capture short temporal windows, extract body/hand/face motion, adapt Uni-Sign, then add a live inference loop | Uni-Sign and required mT5 files downloaded; adapter, capture loop and environment not implemented |
| Sign recognition | Share the visual encoder with the camera path; evaluate isolated sign classification and continuous sign-to-text separately | Research baseline selected; no NSL accuracy or latency measurement |
| Text-to-sign | SignSparK text/retrieval-conditioned 3D motion plus an avatar renderer | The local SMPL-X renderer produced a research preview. NSL adaptation, evaluation and app integration remain |
| Speech-to-sign | Whisper transcription → NSL translation/output component used by text-to-sign | Whisper checkpoint and processor/tokenizer downloaded; end-to-end pipeline not implemented |
| Sign dictionary | Searchable curated entries with stable sign IDs, definitions, regional variants and verified signer videos; optionally add recognition-based lookup later | Collection templates supplied; no dictionary populated |

```mermaid
flowchart LR
    S[Speech] --> W[Whisper transcription]
    T[Typed text] --> O[NSL translation and output]
    W --> O
    D[Verified NSL dictionary and phrases] --> O
    O --> V[Reviewed signing videos for supported content]
    O -. Later research .-> G[Learned sign motion or video generation]
    C[Camera video] --> P[Temporal body, hand and face features]
    P --> U[NSL-adapted recognition model]
    U --> R[Sign labels or translated text]
    U -. Optional sign lookup .-> D
```

## What this choice means

**Recognition and generation are different tasks.** Uni-Sign maps signing to labels/text. It does not generate signing from text. Camera recognition also needs temporal sampling, start/end detection, a no-sign state, latency control and confidence handling; an offline trained checkpoint alone does not supply these.

**Speech-to-sign does not need its own large sign model.** Speech recognition produces text, which goes through the same NSL output path as typed input. Whisper large-v3-turbo is the initial ASR candidate because it offers a useful speed/accuracy tradeoff. Test Nigerian accents, intended spoken languages, noise and silence before adopting it. It is not a sign-language model and does not translate audio into signing by itself.

**An NSL dictionary is a curated resource.** Its essential assets are verified signing examples and accurate entries, rather than a large generative model. Search can start with ordinary database indexes. Retain regional variants and context rather than forcing each English word into one universal sign.

**A phrase library is a limited first output system.** A verified whole-phrase NSL clip can show a supported message. Replaying a list of dictionary signs in English word order is not reliable NSL sentence translation. Mark supported coverage and unsupported requests explicitly. Human-reviewed phrase selection must preserve meaning, and an LLM must not invent sign sequences outside the reviewed inventory.

**Learned output needs parallel sentence data.** For fluent generated signing, collect natural NSL sentences paired with meaning-preserving text translations, including fingers, facial expressions and body movement. A text-to-motion model also needs a compatible representation and a renderer for an avatar. A generic video generator is not evidence that the fingers and grammar are correct. Evaluation must include fluent Deaf NSL signers.

## Alternatives checked

| Candidate | Published capability / release evidence | Decision for this project |
| --- | --- | --- |
| [Uni-Sign](https://github.com/ZechengLi19/Uni-Sign) | Official code and checkpoints for sign understanding; isolated recognition and sign-to-text fine-tuning | Selected as a research baseline. CC BY-NC 4.0 weights do not establish commercial deployment rights |
| [Whisper large-v3-turbo](https://huggingface.co/openai/whisper-large-v3-turbo) | Speech transcription weights and processor; MIT model-card licence | Selected speech-input candidate; not evaluated on project audio |
| [SignSparK](https://github.com/JianHe0628/SignSparK) | Hand/body/face motion checkpoints, training code and text-to-gloss/retrieval companion | Selected generation research candidate with non-commercial weights. Local execution and SMPL-X rendering passed. NSL signing quality remains untested |
| [SignLLM](https://signllm.github.io/) | Multilingual text-to-sign-pose research; official page says the model will not be open-sourced | Cannot serve as our downloadable training foundation |
| [SignViP](https://github.com/umnooob/signvip/) | Sign-video generation code; RWTH-T weights linked; How2Sign weights listed as coming soon in the checked README | Generation research reference. A complete commercial licensing route and NSL transfer performance have not been established |
| [SignGPT, 2026 paper](https://arxiv.org/abs/2609.21709) | Bidirectional pose-based sign translation/generation research on ASL and DGS | Relevant research to track. A usable official checkpoint release and its licence were not verified in this review |

The broader multilingual translation results in [Google DeepMind's SL2T announcement](https://deepmind.google/blog/putting-sign-language-ai-into-users-hands/) are useful research context. The announcement describes product integration, not a local NSL fine-tuning checkpoint verified for this project. ASL/DGS/Chinese benchmark scores cannot be read as Nigerian Sign Language accuracy.

## Development order

1. Define the first vocabulary and supported phrases with Deaf NSL contributors. Collect the dictionary entries, isolated signs and sentence pairs described in [DATA_COLLECTION.md](DATA_COLLECTION.md).
2. Build the dictionary and phrase-output baseline. Connect the downloaded Whisper model to that limited output path after installing and testing its environment.
3. Implement an NSL dataset adapter and train a recognition pilot. Evaluate on unseen signers and compare a lightweight baseline before committing to a model architecture.
4. Add camera inference and measure accuracy, no-sign false positives, latency and target-device memory.
5. Train and evaluate sentence translation and generated signing. Choose the output representation and rendering approach from actual data and signer evaluations.

Production model selection remains open until both held-out NSL evaluation and deployment licensing are resolved. Own NSL training data does not remove a starting checkpoint's non-commercial restriction.

## Compute

The current Mac has an Apple M5 and 24 GiB unified memory. Use it for dataset review, dictionary development and appropriately sized local experiments. The upstream Uni-Sign trainer is CUDA/DeepSpeed-based and requires changes to run on MPS. Docker Desktop on the Mac does not add NVIDIA CUDA capability.

Use a Linux NVIDIA GPU environment for substantial training with that upstream code. Profile a small run before deciding GPU memory and batch size. A larger dataset often requires more storage and preprocessing time, not necessarily a larger model. Keep raw footage on external storage or a training server; preserve split boundaries and cache reusable features.

## What is actually ready

Downloaded assets, checksum verification, upstream source, the local generation environment and collection documents are ready. SignSparK strict loading and short MPS forward passes passed for all streams. The retrieval component's 21 synthetic tests passed with recorded NumPy warnings. The local renderer produced a 96-frame SMPL-X avatar preview from experimental SignSparK motion. NSL fine-tuning, signing-quality validation, the live application pipeline and an NSL dataset adapter remain pending. See [the generation setup](GENERATION_SETUP.md) for the current checks and outputs.
