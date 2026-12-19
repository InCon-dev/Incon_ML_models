# SignSparK-Retrieval

Text → glosses → retrieved signs → **stitched SignSparK LMDB** → [SignSparK](https://github.com/JianHe0628/SignSparK).

1. **Text-to-gloss**: a fine-tuned mBART turns a sentence into glosses.
2. **Stitch**: each gloss is replaced by an isolated sign segmented from the SignSparK
   data, and the signs are concatenated into one sequence in the SignSparK LMDB
   format. The frames between two signs are naively interpolated to serve as placeholders, while the sign frames are real motion (`segment` 1/2).
3. **Generate**: SignSparK keeps the sign frames as keyframes and generates the
   placeholders, giving natural transitions.

Datasets: **CSL-Daily** and **PHOENIX-2014T**.

## Setup

```bash
conda env create -f environment.yml && conda activate signspark-retrieval
python tools/download_models.py      # T2G models + isolated-sign annotations
```

Data, checkpoints and visualisation come from the
[SignSparK repo](https://github.com/JianHe0628/SignSparK). Follow its README, then point this repo at it:

```bash
export DATA_ROOT=/path/to/SignSparK/data                 # its lmdb/{train,dev,test}
export SIGNSPARK_DIR=/path/to/SignSparK
export SIGNSPARK_CKPT_DIR=/path/to/signspark_checkpoints  # {hand,body,face}/ema_0.9999_200000.pt
export SIGNSPARK_PYTHON=/path/to/envs/signspark/bin/python
```

## Run

```bash
# 1. spoken text -> glosses -> retrieve -> stitched LMDB
signspark-retrieval stitch --dataset CSL-Daily --mode train --t2g checkpoints/t2g/CSL-Daily --out outputs/csl

# 2. SignSparK regenerates each sign from keyframes (sparse) or keeps the signs and fills the transitions (dense)
signspark-retrieval generate outputs/csl --keyframes sparse
```

Produced outputs are all in the SignSparK LMDB format as follows:

```
outputs/csl/lmdb/test/CSL-Daily_stitch-train_test.lmdb                          # stitched
outputs/csl/signspark/sparse/lmdb/test/CSL-Daily_signspark-train-sparse_test.lmdb # after SignSparK (or dense/)
outputs/csl/{glosses.tsv,metadata.csv,summary.json}                             # glosses and retrieval stats
```

Each LMDB record holds one pose sequence per sentence, keyed by the dataset's clip id:

| LMDB | poses in each record |
|---|---|
| `$DATA_ROOT/lmdb/test/<dataset>_reopt_test.lmdb` (SignSparK data) | the real recording |
| `..._stitch-<mode>_test.lmdb` | the retrieved sign clips, joined by blended placeholder frames (`segment == 0`); `gloss` holds the retrieved glosses |
| `..._signspark-<mode>-<keyframes>_test.lmdb` | These outputs replace the interpolated frames and motion between keyframes with SignSparK's generated motion  |

To evaluate, compare the outputs with the real recordings (the `*_reopt_test.lmdb` from the SignSparK data), matching records by clip id, and score them with [SOKE](https://github.com/2000ZRL/SOKE)'s evaluation code (DTW-JPE / DTW-PA-JPE). Also note that SignSparK's `tools/visualize.py` labels the stitched input "Ground Truth" here, not the real recording.

`--glosses gt` uses the ground-truth glosses instead of T2G,
`--glosses checkpoints/predictions/<dataset>/test_pres.txt` the paper's T2G outputs, and
`--text-file` your own sentences (one per line). Glosses missing from the dictionary are mapped to the closest
dictionary gloss.

### Modes

As the dictionary's isolated signs are derived from
[Spoken2Sign](https://github.com/FangyunWei/SLRT/tree/main/Spoken2Sign), each gloss entry is made up of multiple examples,
signed by different people. The mode thus decides which example a gloss is retrieved as:

- **`train`**: examples from the train split only. The same gloss looks quite different from
  one signer to the next, so each gloss is taken from the test sentence's specified signer when the
  train split has an example of them, otherwise we retrieve the gloss's most typical example overall.
- **`best_case`**: examples from the test split. A gloss that occurs in the sentence uses that
  sentence's own example, so this is an upper bound retrieval result.

## Results

Updated numbers with the released T2G models, SignSparK checkpoint and data. Test sets, T2G glosses, DTW-PA-JPE / DTW-JPE
against the real recordings, computed with the evaluation code of
[SOKE](https://github.com/2000ZRL/SOKE) (lower is better; hand = mean of both hands).

| dataset | `--mode` | SignSparK keyframes | PA body | PA hand | JPE body | JPE hand |
|---|---|---|---|---|---|---|
| CSL-Daily | `train` | sparse | 6.77 | 1.22 | 6.09 | 6.24 |
| | `train` | dense | 6.76 | 1.22 | 6.08 | 6.23 |
| | `best_case` | sparse | 4.39 | 0.84 | 3.76 | 4.34 |
| | `best_case` | dense | 4.15 | 0.78 | 3.58 | 4.04 |
| PHOENIX-2014T* | `train` | sparse | 5.52 | 1.08 | 4.87 | 5.14 |
| | `train` | dense | 5.50 | 1.08 | 4.86 | 5.12 |
| | `best_case` | sparse | 3.37 | 0.72 | 2.94 | 3.38 |
| | `best_case` | dense | 3.12 | 0.66 | 2.74 | 3.09 |

The values above differ from the paper because of the updated checkpoint and data. Note that the original paper
reports `--mode train` with sparse keyframes. We find that on CSL-Daily, body is worse than in the paper, but the hands are better. This is a known characteristic which we describe in
[SignSparK#5](https://github.com/JianHe0628/SignSparK/issues/5#issuecomment-5662577196).

\* Also note that our released SignSparK checkpoint was not trained on PHOENIX-2014T, so these are not its best achievable PHOENIX-2014T numbers.

### Text-to-gloss

Gloss-level sacreBLEU and WER (%) against the raw LMDB glosses.

| Model | dev BLEU-4 | dev WER | test BLEU-4 | test WER |
|---|---|---|---|---|
| `t2g/PHOENIX-2014T` | 24.53 | 55.02 | 21.01 | 58.92 |
| `t2g/CSL-Daily` | 30.05 | 49.18 | 29.48 | 49.49 |

The released T2G models were retrained and score close to the paper's.

Train and score your own: `signspark-retrieval t2g-train configs/t2g/csl_daily.yaml --out runs/t2g_csl`,
then `signspark-retrieval t2g-test runs/t2g_csl/best` (`python tools/download_models.py --base`
fetches the trimmed mBART it starts from).

---

## Tests

```bash
pytest -q
```

The tests run on small synthetic LMDBs, so they need no data or GPU.

---

## Citation

```bibtex
@inproceedings{low2026signspark,
  title={SignSparK: Efficient Multilingual Sign Language Production via Sparse Keyframe Learning},
  author={Low, Jianhe and Symeonidis-Herzig, Alexandre and Ivashechkin, Maksym and Sincan, Ozge Mercanoglu and Bowden, Richard},
  booktitle={European Conference on Computer Vision},
  pages={648--670},
  year={2026},
  organization={Springer}
}
```

## License

The **code** is released under the [Apache License 2.0](LICENSE).

The T2G models are fine-tuned from [mbart-large-cc25](https://huggingface.co/facebook/mbart-large-cc25)
(vocabulary-trimmed as in [GFSLT-VLP](https://github.com/zhoubenjia/GFSLT-VLP)).
The released **models, annotations and predictions** are derived from
PHOENIX-2014T and CSL-Daily. They are provided for **non-commercial research use
only**, under the terms of those source datasets.
