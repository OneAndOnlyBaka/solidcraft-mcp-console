# Guide: tools for your own calculations

Besides the MCP servers, this container has a few command-line tools and Python libraries for
checks and calculations that no server covers: measuring a mesh, a quick hand calculation with
units, a chart. The AI uses them in the terminal of the web console; you can too.

**Nothing can be installed later.** There is no `pip` and no root in the container. If a library
is not listed here, it is not there: say so instead of trying to install it.

## What is there

| Tool | Use it for |
|---|---|
| `git` | Version history of a project; how it is used here is in the skill `new-project` |
| `unzip`, `zip` | Looking into a 3MF file (it is a ZIP archive): `unzip -l part.3mf` |
| `admesh` | Checking and repairing an STL: holes, flipped normals, number of parts, volume |
| `trimesh` | Measuring a mesh in Python: size, volume, centre of mass, sections, wall thickness |
| `shapely` | 2D areas: the outline of a section, its area and centroid |
| `numpy`, `scipy` | Numerics: linear algebra, optimisation, integration |
| `sympy` | Formulas: solving and rearranging equations symbolically |
| `pint` | Calculating with units, so that N, mm and MPa do not get mixed up |
| `uncertainties` | Carrying a tolerance through a calculation |
| `lmfit` | Fitting a curve to measured values |
| `meshio` | Reading and converting mesh files, e.g. `result.vtk` of the `fem` server |
| `matplotlib` | Charts, saved as PNG into the workspace |
| `PIL` (Pillow) | Reading and editing pictures |

Run Python as `python3`. Models and results belong in `/config/workspace`.

## Examples

Check an STL before slicing, and write a repaired copy:

```bash
admesh part.stl                          # report only
admesh --write-binary-stl=fixed.stl part.stl
```

Area of a cross-section, and the stress a pulling force causes there:

```python
import trimesh, pint

mesh = trimesh.load("part.stl")
section = mesh.section(plane_origin=mesh.centroid, plane_normal=[1, 0, 0])
flat, _ = section.to_planar()            # section is None if the plane misses the part

u = pint.UnitRegistry()
stress = (40 * u.N / (flat.area * u.mm**2)).to("MPa")
print(flat.area, stress)
```

Wall thickness along a line (a ray through the part; the hits come unsorted):

```python
import numpy as np

hits, _, _ = mesh.ray.intersects_location([[0, 0, 50]], [[0, 0, -1]])
z = np.sort(hits[:, 2])
print(z[1] - z[0])
```

A dimension with its tolerance:

```python
from uncertainties import ufloat

area = ufloat(10, 0.1) * ufloat(20, 0.2)   # 200.0+/-2.8
```

A chart (there is no window: save it and open the PNG in the web console):

```python
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

plt.plot(loads, deflections)
plt.xlabel("Load in N"); plt.ylabel("Deflection in mm")
plt.savefig("deflection.png", dpi=150)
```

## What they do not do

- **Strength and warping of a whole part:** use the `fem` server (`analyze_part`,
  `simulate_warping`) if it is built in. A hand calculation on one section is a plausibility
  check, not a replacement.
- **Does it print:** use the `crealityprint` or `bambustudio` server.
- **Changing the model:** do that in SolidCraft, through its MCP server. `trimesh` here cannot
  cut one body out of another (boolean operations), and an STL is no CAD model anyway.
- **STEP files:** `trimesh` reads meshes (STL, 3MF, OBJ). Export an STL from SolidCraft to
  measure a part.
- **Units:** an STL has none. SolidCraft exports millimetres; say so in what you report.
