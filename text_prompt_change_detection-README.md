# Text-prompt change detection — Python

Type what to look for ("building", "greenhouse", "solar panel") and see where it appeared and
disappeared between dates, year by year, with a review queue before anything is saved. SAM 3
segments the concept from text on every date and GeoKernel tracks the objects from date to
date. Python port of the Qt [`TextPromptChangeDetection`](https://github.com/geokernel-io/GeoKernel.Examples.Qt/tree/main/TextPromptChangeDetection)
example on top of `geokernel.change` (`ChangeTasks`, C ABI `GeoKernelChange_*`).

## Run

The change task API ships after geokernel **1.5.40**. Until the next release, run against the
GeoKernel.Python sources and a native runtime with the change API:

```powershell
$env:PYTHONPATH = "D:\projects\GeoKernel.Python\src"
$env:GEOKERNEL_BIN = "D:\projects\GeoKernel\outputs\build\Release"
python text_prompt_change_detection.py
```

At startup the example downloads the 9-date Almere / Oosterwold series (56 MB, SHA-256
checked); the first **Find changes** downloads the SAM 3 text package (3.1 GB). Set
`GEOKERNEL_SAM3_TEXT_PACKAGE` to an installed package folder to skip that. Downloads are cached
in `%LOCALAPPDATA%\GeoKernel\Examples\GeoAI` and shared with the other GeoAI examples.
`--smoke` runs the demo area, prints the result and exits.

## Workflow

1. Enter what to look for and a score threshold; choose **Two dates** (2016 → 2025) or the
   **Series** (9 dates; the provider has no 2021 layer), the **Demo area** (320 m) or the full
   1 km² dataset, and a provider. **Find changes** runs as a native background task.
2. Move the **timeline** or **Play** it: objects present on the date in yellow, new on that
   date in red, gone since the previous date as blue outlines.
3. The table lists the changes of the interval ending at the shown date. Changes scoring 0.75
   or more are accepted automatically, 0.5–0.75 wait for review. Select a row to zoom to it;
   enter your name and **Approve**, **Reject** or **Approve all pending** (recorded in a
   hash-chained audit trail).
4. **Save accepted changes** writes the interval's auto-accepted and approved changes (GeoPackage
   or GeoJSON, EPSG:25831); **Save series GeoPackage** writes every object's lifespan and every
   interval's changes.

Method, measured accuracy and limits are described in the Qt example's README. Results are
predictions, not ground truth.

Imagery: Beeldmateriaal Nederland / PDOK, 2016–2025, CC BY 4.0. Model: Meta SAM 3 (SAM License).
