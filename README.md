# Snowflake DXF Generator

A lightweight desktop application built with **PyQt6**, **Shapely**, and **ezdxf** for procedurally generating closed, CAD-ready snowflake contours in metric `.dxf` format.

Unlike decorative SVG/line-art generators, every generated snowflake is boolean-merged into a single topologically clean polygon with zero self-intersections, making it ready for direct **3D extrusion** in CAD software, 3D printing, CNC milling, or laser cutting.

![Application Preview](docs/preview.jpg)

## Features

- **CAD-Ready Topology:** All arms, branches, crystal hubs, and mounting bosses are unified via boolean operations (`unary_union`), cleaned of microscopic sliver cutouts, simplified (`0.01 mm` tolerance), and properly oriented.
- **Metric DXF Export (`R2010`):** Saves closed `LWPOLYLINE` entities (outer contour + inner cutouts) on the `CONTOUR` layer with explicit millimeter units (`$INSUNITS = 4`, `$MEASUREMENT = 1`).
- **Parametric Controls:**
  - **Outer Diameter (`Ø`):** `15 – 500 mm`
  - **Beam Width:** `0.8 – 25 mm`
  - **Complexity (Branch Tiers):** `2 – 7`
  - **Deterministic Seed:** Reproducible patterns — adjust dimensions or add a hanging hole while keeping the exact same snowflake design.
  - **Optional Hanging Hole:** Adds a reinforced circular boss inscribed within the specified outer diameter (`1.2 – 15 mm` hole diameter).
- **Interactive Metric Viewport:**
  - Adaptive millimeter grid with X/Y rulers and bounding diameter circle.
  - Mouse wheel zoom, click-and-drag panning, double-click to reset view, and live cursor coordinates (`mm`).
- **Real-Time Geometry Check:** Displays bounding box dimensions, surface area (`mm²`), cutout count, vertex count, and contour validity status before export.

## Installation

Requires **Python 3.10+**.

```bash
git clone [https://github.com/](https://github.com/)<YOUR_USERNAME>/snowflake-dxf-generator.git
cd snowflake-dxf-generator

python -m venv .venv
# Windows:
.venv\Scripts\activate
# Linux / macOS:
source .venv/bin/activate

pip install -r requirements.txt
```

## Usage

Run the application:

```bash
python snowflake_dxf_generator.py
```

1. Set the target **Diameter**, **Beam Width**, and **Complexity**.
2. Click **Generate** to explore random crystal patterns, or enter a specific **Seed** to reproduce a previous design.
3. Optionally enable the **Hanging Hole** and specify its diameter.
4. Click **Save DXF...** to export the contour.

### Viewport Controls

| Action | Control |
|---|---|
| Zoom in / out | Mouse Wheel |
| Pan canvas | Left / Middle Mouse Button + Drag |
| Fit to view | Double-click canvas or **Reset Zoom** button |

## CAD Compatibility

Exported `.dxf` files use standard closed `LWPOLYLINE` primitives in millimeters and import cleanly for direct sketch extrusion in:

- **SolidWorks**
- **FreeCAD**
- **KOMPAS-3D**
- **Autodesk Fusion / AutoCAD**
- Laser cutter & CNC CAM tools (LightBurn, RDWorks, etc.)

## Building a Standalone Executable (Optional)

You can package the tool into a single executable using PyInstaller:

```bash
pip install pyinstaller
pyinstaller --onefile --windowed snowflake_dxf_generator.py
```

## License

This project is licensed under the MIT License — see the [LICENSE](LICENSE) file for details.