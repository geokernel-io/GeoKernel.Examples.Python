# Find similar — Python

Pick a solar park, a lake, a town centre or a field (or click a place, or drag a box) and every
80 m cell of Flevoland is ranked by how much it looks like it, using AlphaEarth satellite
embeddings (64 values per cell). Python port of the Qt
[`SimilaritySearch`](https://github.com/geokernel-io/GeoKernel.Examples.Qt/tree/main/SimilaritySearch)
example on top of `geokernel.similarity` (`SimilaritySearch`, C ABI `GeoKernelSimilarity_*`).

## Run

Requires Windows x64, a valid GeoKernel license and the published geokernel **1.5.41**
package with PySide6 6.11 ([requirements-agents-and-ai.txt](requirements-agents-and-ai.txt)):

```powershell
python -m pip install -r requirements-agents-and-ai.txt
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
