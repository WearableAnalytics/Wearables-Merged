# Data sets

External data sets that we replay into a development stack, so that the platform can be tested on
realistic recordings instead of synthetic load.

| Data set | Content | How it gets in | Page |
|---|---|---|---|
| OpenMHC-XS (Stanford) | Apple Health / Apple Watch activity, heart rate, sleep and workouts at minute resolution | `scripts/openmhc_replay.py`, through the public import endpoint like the mobile app | [OpenMHC-XS](openmhc-xs.md) |

## Rules for every data set

- **Licences come first.** Each data set has its own terms. Read them before downloading, and make
  sure that everyone who can see the target stack is covered by them.
- **Never commit data.** Data files, generated upload batches and state files stay outside the
  repository. `.gitignore` blocks the known file types, but it is not a safeguard.
- **Never publish data.** No screenshots, exports, slides or papers that show records from these
  data sets unless their licence explicitly allows it.
- **Keep replayed data recognisable.** Replayed patients carry the data set's name (for example
  `OpenMHC-XS v1 …`), so nobody mistakes them for study participants.
