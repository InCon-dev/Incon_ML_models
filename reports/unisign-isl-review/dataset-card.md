---
license: mit
language:
- he
- en
tags:
- sign-language
- israeli-sign-language
- isl
- computer-vision
- video-classification
- skeleton-extraction
- pose-estimation
- mediapipe
- nlp
pretty_name: UniSign ISL Dataset
---

# UniSign: Israeli Sign Language (ISL) Video & Skeleton Dataset

## Dataset Description

- **Repository:** [Insert your GitHub repo link here]
- **Paper:** [Insert link to your final project documentation/paper if applicable]

### Dataset Summary

The UniSign dataset is a collection of Israeli Sign Language (ISL) gesture videos and their corresponding pre-extracted skeletal keypoints. It is designed to train models for automated, two-way ISL translation. The dual structure of this dataset supports end-to-end computer vision pipelines as well as direct training of spatial-temporal graph convolutional networks (ST-GCN) using the pre-calculated MediaPipe coordinates.

The video data was sourced from the [Institute for the Advancement of Deaf Persons in Israel (Sela)](https://m.youtube.com/user/dpiisela/playlists) and has been segmented into individual words and phrases.

### Languages

- **Hebrew (he):** The primary spoken/written language mapping for the ISL signs.
- **English (en):** Provided as an English translation for each sign.
- **Israeli Sign Language (ISL):** The visual language captured in the videos.

## Dataset Structure

### Data Instances

Each instance in the dataset consists of a paired video clip (`.mp4` or `.mov`) and a corresponding `.json` file containing the extracted skeletal landmarks (via MediaPipe). 

### Data Fields (from `words.xlsx`)

- `id`: The numerical index of the word.
- `Original Hebrew Folder`: The original Hebrew word representing the sign.
- `Suggested ASCII Base`: A filesystem-safe ASCII transliteration (e.g., *aba*, *ach*). This serves as the class label and folder name.
- `English Translation`: The English meaning of the sign.

### Directory Structure

The dataset is organized into parallel directories for videos and skeletons to ensure easy pairing via file names.

```text
dataset/
├── words.xlsx
├── videos/
│   ├── aba/
│   │   ├── aba_var01_p01_t01.mp4
│   │   └── ...
│   └── ach/
│       ├── ach_var01_p01_t01.mp4
│       └── ...
└── skeletons/
    ├── aba/
    │   ├── aba_var01_p01_t01.json
    │   └── ...
    └── ach/
        ├── ach_var01_p01_t01.json
        └── ...
```

### Skeletal Data Format (.json)

The JSON files contain the keypoint coordinates extracted from the videos. 
*(Note: You can add a brief description here of exactly what your JSON contains, e.g., "Contains 33 pose landmarks, 21 left-hand landmarks, and 21 right-hand landmarks extracted using MediaPipe Holistic.")*

## Dataset Creation

### Source Data and Augmentation

The foundational video for each sign was originally sourced and segmented from the official YouTube channel of the Institute for the Advancement of Deaf Persons in Israel (Sela). To ensure robustness, capture natural variations in signing, and increase the volume of training data, the dataset was significantly expanded through custom recordings. 

For every original sign, two additional participants recorded 7 distinct video variations. This augmentation provides multiple angles, execution speeds, and slight personal stylistic differences.

- **Primary Source Channel:** [dpiisela YouTube Playlists](https://m.youtube.com/user/dpiisela/playlists)
- **Custom Recordings:** 14 additional video variations per sign (7 unique takes per participant across 2 distinct participants).

### Annotations

Annotations, indexing, and translations between Hebrew, English, and the ASCII filesystem mappings were structured into the `words.xlsx` index.
## Acknowledgements

Special thanks to the creators of the original video content at the Institute for the Advancement of Deaf Persons in Israel. This dataset is compiled as part of the **UniSign** academic project.
