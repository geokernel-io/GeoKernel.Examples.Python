# Find similar — Python

Pick a solar park, a lake, a town centre or a field (or click a place, or drag a box) and every
80 m cell of Flevoland is ranked by how much it looks like it, using AlphaEarth satellite
embeddings (64 values per cell). Python port of the Qt
[`SimilaritySearch`](https://github.com/geokernel-io/GeoKernel.Examples.Qt/tree/main/SimilaritySearch)
example on top of `geokernel.similarity` (`SimilaritySearch`, C ABI `GeoKernelSimilarity_*`).

## Run

The find-similar API ships after geokernel **1.5.40**. Until the next release, run against the
GeoKernel.Python sources and a native runtime with the API:

```powershell
$env:PYTHONPATH = "D:\projects\GeoKernel.Python\src"
$env:GEOKERNEL_BIN = "D:\projects\GeoKernel\outputs\build\Release"
python similarity_search.py
```

At startup the example downloads `flevoland_alphaearth_2024_80m_v1.zip` from GeoKernel.SampleData
v1 (31 MB, SHA-256 checked, cached in `%LOCALAPPDATA%\GeoKernel\Examples\GeoAI`). `--smoke`
searches the solar park, prints the result and exits.

## Workflow

1. The map shows the embedding grid as muted false colour (its first three dimensions).
2. **Look for places like…**: **Solar park** searches the mean embedding of Zonnepark Zuyderzon
   (Almere); **Open water**, **Town centre** and **Farmland** search one cell. The view zooms to
   the query and its ten best matches.
3. **Find similar on the map**: click a place (its cell) or drag a box (the mean of its cells).
   The list follows interactive searches too (`SimilaritySearch.revision`).
4. The slider sets the heat-map threshold; click a match to zoom to it.

The AlphaEarth Foundations Satellite Embedding dataset is produced by Google and Google DeepMind
(CC BY 4.0).
