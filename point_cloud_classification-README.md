# Point cloud classification — Python

Classify every point of an aerial LiDAR cloud with a GeoKernel AI model and compare the result with
the provider's own classes in the native 3D viewer. Python port of the Qt
[`PointCloudClassification`](https://github.com/geokernel-io/GeoKernel.Examples.Qt/tree/main/PointCloudClassification)
example on top of `geokernel.ai.AI.classify_point_cloud` (C ABI `GeoKernelAI_ClassifyPointCloud`) and
the Viewer3D point preview (`GeoKernel3D_LoadPointCloud`, `GeoKernel3D_SetPointCloudStyle`).

## Run

The point cloud classifier ships after geokernel **1.5.40**. Until the next release, run against the
GeoKernel.Python sources and a native runtime that contains it:

```powershell
$env:PYTHONPATH = "<GeoKernel.Python>\src"
$env:GEOKERNEL_BIN = "<GeoKernel runtime folder>"
python point_cloud_classification.py
```

Options: `--sample-archive <zip>` and `--model-archive <zip>` use local copies of the two archives
instead of downloading them; the SHA-256 pins still apply.

## Workflow

1. At startup the sample and the model package are downloaded into `data/`, checked against
   [point_cloud_classification-sample-assets.json](point_cloud_classification-sample-assets.json) and
   [point_cloud_classification-model-assets.json](point_cloud_classification-model-assets.json),
   extracted, and every file is checked again. Later starts reuse the verified folders.
2. The viewer shows the provider's classes (250,000 evenly sampled points).
3. **Classify with AI** (CPU, or CUDA with fallback to the CPU) labels every point on a worker thread,
   window by window (50 m windows every 25 m), and writes
   `data/zurich-pointcloud-classification-v1/classified/zurich_2677_1251_crop_ai.las`; the input file is
   not changed.
4. The table lists the points of each AI class (other, ground, vegetation, building, water, bridge,
   permanent structure) and, against the provider's classes (3/4/5 count as vegetation, 1 as other),
   the reference points and IoU; the summary gives the overall agreement and the mean IoU over the
   classes the source contains.
5. **Display** switches between AI classes, source classes, height and intensity. The AI and source
   previews use the same sampled points.

## Data and model

- Sample: `zurich_pointcloud_classification_v1.zip` (6.4 MB), a 300 x 300 m crop of swisstopo
  swissSURFACE3D tile 2677-1251 (2018), 1,476,009 points with intensity, returns and the provider's
  classes (no RGB), LV95 / LN02. Free geodata of swisstopo; attribution required (`ATTRIBUTION.txt`).
- Model: `geokernel-fractal-pointcloud-7cl-onnx-v1.zip` (`geokernel.pointcloud-classifier/1` with
  `MODEL_CARD.md`), trained by GeoKernel on IGN FRACTAL (Etalab Open Licence 2.0).

Requires Windows x64, Python 3.11+, PySide6 and a valid GeoKernel license. The classification itself
cannot be cancelled from Python (the C ABI has no cancel); it takes a few seconds on the CPU for this
sample.
