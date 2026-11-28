# What is in this area? — Python

Pick an area of an aerial photo. Florence-2 describes it and marks objects named in plain language
on this computer; a remote vision model answers questions about it. This is a Python port of the
Qt [`VlmImageQA`](https://github.com/geokernel-io/GeoKernel.Examples.Qt/tree/main/VlmImageQA)
example, built on `geokernel.vlm` (`VlmAssistant`, C ABI `GeoKernelVlmAssistant_*`).

## Run

The VLM assistant API ships after geokernel **1.5.40**. Until the next release, run against the
GeoKernel.Python sources and a native runtime with the API:

```powershell
$env:PYTHONPATH = "D:\projects\GeoKernel.Python\src"
$env:GEOKERNEL_BIN = "D:\projects\GeoKernel\outputs\build\Release"
python vlm_image_qa.py
```

**Data and model.** At startup the example downloads
`almere_oosterwold_series_2016_2025_v1.zip` from GeoKernel.SampleData v1 (56 MB; the 2025 photo,
0.5 m, EPSG:25831) and `microsoft-florence-2-base-ft-fp32-geokernel-onnx-v1.zip` (630 MB, Florence-2
package). Both are SHA-256 checked and cached. `GEOKERNEL_FLORENCE2_PACKAGE` (the
`florence2.geokernel.json` of an extracted package) skips the model download.

**Questions** need a remote vision model. Before starting, set `GEOKERNEL_LLM_PROVIDER`
(`anthropic`, `openai` or `ollama`), `GEOKERNEL_LLM_MODEL` and the provider's key
(`ANTHROPIC_API_KEY` / `OPENAI_API_KEY`). The picked area's pixels are then sent to that
provider. Without these settings Ask is off; Describe and Mark always run locally.

## Workflow

1. **Example areas**: **Houses**, **Road crossing** or **Round garden** (512 × 512 pixels of
   Almere Oosterwold, 2025). Or turn on **Pick an area on the map** and drag a box (a click picks
   256 × 256 pixels around it). The area is outlined in yellow.
2. **Describe** (one sentence) or **In detail** (a paragraph): Florence-2-base-ft on this
   computer, 1–2 s per area on CPU.
3. **Mark** objects named in plain language, for example `car`. Florence-2 scans 256-pixel tiles
   and draws the objects as red boxes in the photo's CRS. It finds vehicles reliably but misses
   many of them, and gives no confidence.
4. **Ask** a question in any language, for example "How many houses are in this area?". A remote
   vision model answers; it has no local alternative.

`--smoke` describes the houses, marks cars, asks (when a remote model is set), prints the answers
and exits. Example run (gpt-5.5 as the remote model):

```
describe: An aerial view of a city with lots of buildings. (1.5 s)
find car: 3 objects (21 s)
ask: About 30 houses. (23 s; remote answers vary between runs, 25–40 here)
```

## Credits

Aerial photo: Beeldmateriaal Nederland / PDOK (CC BY 4.0). Florence-2: Microsoft (MIT).
