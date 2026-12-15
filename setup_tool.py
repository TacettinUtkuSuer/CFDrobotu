#!/usr/bin/env python3
"""CFD_ENGINE kurulum araci.

Kurar:
  * master_template/   : Sabit OpenFOAM ESI v2406 sozlukleri ({{PLACEHOLDER}} yer tutuculu)
  * geometries/        : 3 dogrulama geometrisi (.step) - build123d ile uretilir
  * ROUTER.md, docs/   : Dusuk tokenli AI rehberleri

Kullanim:
  python setup_tool.py                 # hepsini kur (var olan sablonlari gunceller)
  python setup_tool.py --no-geometry   # yalnizca sablon + rehberler
  python setup_tool.py --check         # sablonlarda bozuk yer tutucu var mi kontrol et
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TEMPLATE_DIR = ROOT / "master_template"
GEOM_DIR = ROOT / "geometries"
DOCS_DIR = ROOT / "docs"


def foam_header(cls: str, obj: str, location: str | None = None) -> str:
    loc = f'    location    "{location}";\n' if location else ""
    return (
        "/*--------------------------------*- C++ -*----------------------------------*\\\n"
        "| CFD_ENGINE master_template - OpenFOAM ESI v2406                            |\n"
        "| setup_tool.py uretir; yer tutucu alanlari core/cfd.py doldurur           |\n"
        "\\*---------------------------------------------------------------------------*/\n"
        "FoamFile\n{\n    version     2.0;\n    format      ascii;\n"
        f"    class       {cls};\n{loc}    object      {obj};\n}}\n"
        "// * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * //\n\n"
    )


END = "\n// ************************************************************************* //\n"

# Ortak yama gruplari (regex). Tum alan dosyalari ayni gruplari kullanir.
#   inlet.*      : giris (ic akis) / tunel girisi (dis akis)
#   outlet.*     : cikis(lar)
#   (wall|body).*: duvar (ic akis) / cisim (dis akis)
#   tunnel.*     : ruzgar tuneli yan/ust/alt yuzeyleri (slip, blokaj yok)
#   background.* : blockMesh dis kutusu (ic akista snappy sonrasi bos kalir)

TEMPLATES: dict[str, str] = {}

# ----------------------------------------------------------------------------- 0.orig
TEMPLATES["0.orig/U"] = foam_header("volVectorField", "U", "0") + """dimensions      [0 1 -1 0 0 0 0];

internalField   uniform {{U_INIT}};

boundaryField
{
    "inlet.*"
    {
        type            fixedValue;
        value           uniform {{U_INLET}};
    }
    "outlet.*"
    {
        type            inletOutlet;
        inletValue      uniform (0 0 0);
        value           uniform {{U_INIT}};
    }
    "(wall|body).*"
    {
        type            noSlip;
    }
    "(tunnel|background).*"
    {
        type            slip;
    }
}
""" + END

TEMPLATES["0.orig/p"] = foam_header("volScalarField", "p", "0") + """// Kinematik basinc (p/rho) [m2/s2]; raporda rho ile carpilip Pa'ya cevrilir.
dimensions      [0 2 -2 0 0 0 0];

internalField   uniform 0;

boundaryField
{
    "inlet.*"
    {
        type            zeroGradient;
    }
    "outlet.*"
    {
        type            fixedValue;
        value           uniform 0;
    }
    "(wall|body).*"
    {
        type            zeroGradient;
    }
    "(tunnel|background).*"
    {
        type            slip;
    }
}
""" + END

TEMPLATES["0.orig/k"] = foam_header("volScalarField", "k", "0") + """dimensions      [0 2 -2 0 0 0 0];

internalField   uniform {{K_INIT}};

boundaryField
{
    "inlet.*"
    {
        type            turbulentIntensityKineticEnergyInlet;
        intensity       {{TURB_INTENSITY}};
        value           uniform {{K_INIT}};
    }
    "outlet.*"
    {
        type            inletOutlet;
        inletValue      uniform {{K_INIT}};
        value           uniform {{K_INIT}};
    }
    "(wall|body).*"
    {
        type            kqRWallFunction;
        value           uniform {{K_INIT}};
    }
    "(tunnel|background).*"
    {
        type            slip;
    }
}
""" + END

TEMPLATES["0.orig/omega"] = foam_header("volScalarField", "omega", "0") + """dimensions      [0 0 -1 0 0 0 0];

internalField   uniform {{OMEGA_INIT}};

boundaryField
{
    "inlet.*"
    {
        type            turbulentMixingLengthFrequencyInlet;
        mixingLength    {{MIX_LENGTH}};
        value           uniform {{OMEGA_INIT}};
    }
    "outlet.*"
    {
        type            inletOutlet;
        inletValue      uniform {{OMEGA_INIT}};
        value           uniform {{OMEGA_INIT}};
    }
    "(wall|body).*"
    {
        type            omegaWallFunction;
        value           uniform {{OMEGA_INIT}};
    }
    "(tunnel|background).*"
    {
        type            slip;
    }
}
""" + END

TEMPLATES["0.orig/epsilon"] = foam_header("volScalarField", "epsilon", "0") + """dimensions      [0 2 -3 0 0 0 0];

internalField   uniform {{EPSILON_INIT}};

boundaryField
{
    "inlet.*"
    {
        type            turbulentMixingLengthDissipationRateInlet;
        mixingLength    {{MIX_LENGTH}};
        value           uniform {{EPSILON_INIT}};
    }
    "outlet.*"
    {
        type            inletOutlet;
        inletValue      uniform {{EPSILON_INIT}};
        value           uniform {{EPSILON_INIT}};
    }
    "(wall|body).*"
    {
        type            epsilonWallFunction;
        value           uniform {{EPSILON_INIT}};
    }
    "(tunnel|background).*"
    {
        type            slip;
    }
}
""" + END

TEMPLATES["0.orig/nut"] = foam_header("volScalarField", "nut", "0") + """dimensions      [0 2 -1 0 0 0 0];

internalField   uniform 0;

boundaryField
{
    "inlet.*"
    {
        type            calculated;
        value           uniform 0;
    }
    "outlet.*"
    {
        type            calculated;
        value           uniform 0;
    }
    "(wall|body).*"
    {
        type            {{NUT_WALL}};
        value           uniform 0;
    }
    "(tunnel|background).*"
    {
        type            calculated;
        value           uniform 0;
    }
}
""" + END

# ----------------------------------------------------------------------------- constant
TEMPLATES["constant/transportProperties"] = foam_header("dictionary", "transportProperties", "constant") + """transportModel  Newtonian;

nu              {{NU}};

// Raporlama icin yogunluk (simpleFoam kinematik cozer): {{RHO}} kg/m3
""" + END

TEMPLATES["constant/turbulenceProperties"] = foam_header("dictionary", "turbulenceProperties", "constant") + """simulationType  {{SIMULATION_TYPE}};

RAS
{
    RASModel        {{RAS_MODEL}};
    turbulence      on;
    printCoeffs     off;
}
""" + END

# ----------------------------------------------------------------------------- system
TEMPLATES["system/controlDict"] = foam_header("dictionary", "controlDict", "system") + """application     simpleFoam;

startFrom       latestTime;
startTime       0;
stopAt          endTime;
endTime         {{END_TIME}};
deltaT          1;

writeControl    timeStep;
writeInterval   {{WRITE_INTERVAL}};
purgeWrite      2;              // disk tasarrufu: en fazla 2 zaman klasoru

writeFormat     binary;
writePrecision  8;
writeCompression off;
timeFormat      general;
timePrecision   6;
runTimeModifiable false;

functions
{
    // Kutle agirlikli toplam basinc icin alan: total(p) = rho*p + 0.5*rho*|U|^2 [Pa]
    totalPressure
    {
        type            pressure;
        libs            (fieldFunctionObjects);
        mode            total;
        rho             rhoInf;
        rhoInf          {{RHO}};
        pRef            0;
        executeControl  timeStep;
        writeControl    writeTime;
        log             false;
    }

    // Canli izleme + iraksama bekcisi: max|U| log'a basilir
    minMax
    {
        type            fieldMinMax;
        libs            (fieldFunctionObjects);
        mode            magnitude;
        fields          (U p);
        writeControl    timeStep;
        log             true;
    }

{{PATCH_FUNCTIONS}}
{{EXTRA_FUNCTIONS}}
}
""" + END

# Yama basina eklenen fonksiyon nesneleri (cfd.py her inlet/outlet icin cogaltir)
TEMPLATES["snippets/patch_functions.tmpl"] = """    flow_{{PATCH}}
    {
        type            surfaceFieldValue;
        libs            (fieldFunctionObjects);
        writeControl    timeStep;
        writeInterval   1;
        log             false;
        writeFields     false;
        regionType      patch;
        name            {{PATCH}};
        operation       sum;
        fields          (phi);
    }
    flowmag_{{PATCH}}
    {
        type            surfaceFieldValue;
        libs            (fieldFunctionObjects);
        writeControl    timeStep;
        writeInterval   1;
        log             false;
        writeFields     false;
        regionType      patch;
        name            {{PATCH}};
        operation       sumMag;
        fields          (phi);
    }
    press_{{PATCH}}
    {
        type            surfaceFieldValue;
        libs            (fieldFunctionObjects);
        writeControl    timeStep;
        writeInterval   1;
        log             false;
        writeFields     false;
        regionType      patch;
        name            {{PATCH}};
        operation       weightedAverage;
        weightField     phi;
        fields          (p total(p));
    }
"""

TEMPLATES["snippets/yplus.tmpl"] = """    yPlus
    {
        type            yPlus;
        libs            (fieldFunctionObjects);
        writeControl    writeTime;
        log             false;
    }
"""

TEMPLATES["snippets/forcecoeffs.tmpl"] = """    forceCoeffs
    {
        type            forceCoeffs;
        libs            (forces);
        writeControl    timeStep;
        writeInterval   1;
        log             false;
        patches         ("body.*");
        rho             rhoInf;
        rhoInf          {{RHO}};
        magUInf         {{U_MAG}};
        lRef            {{LREF}};
        Aref            {{AREF}};
        CofR            {{COFR}};
        dragDir         {{DRAG_DIR}};
        liftDir         {{LIFT_DIR}};
        pitchAxis       {{PITCH_AXIS}};
    }
"""

TEMPLATES["system/fvSchemes"] = foam_header("dictionary", "fvSchemes", "system") + """ddtSchemes
{
    default         steadyState;
}

gradSchemes
{
    default         cellLimited Gauss linear 1;
}

divSchemes
{
    default         none;
    div(phi,U)      bounded Gauss linearUpwind grad(U);
    div(phi,k)      bounded Gauss upwind;
    div(phi,omega)  bounded Gauss upwind;
    div(phi,epsilon) bounded Gauss upwind;
    div(div(phi,U)) Gauss linear;
    div((nuEff*dev2(T(grad(U))))) Gauss linear;
}

laplacianSchemes
{
    default         Gauss linear limited corrected 0.5;
}

interpolationSchemes
{
    default         linear;
}

snGradSchemes
{
    default         limited corrected 0.5;
}

wallDist
{
    method          meshWave;
}
""" + END

TEMPLATES["system/fvSolution"] = foam_header("dictionary", "fvSolution", "system") + """solvers
{
    p
    {
        solver          GAMG;
        smoother        GaussSeidel;
        tolerance       1e-7;
        relTol          0.05;
    }

    Phi
    {
        solver          GAMG;
        smoother        GaussSeidel;
        tolerance       1e-6;
        relTol          0.01;
    }

    "(U|k|omega|epsilon)"
    {
        solver          smoothSolver;
        smoother        symGaussSeidel;
        tolerance       1e-8;
        relTol          0.1;
    }
}

SIMPLE
{
    nNonOrthogonalCorrectors 2;
    consistent      false;

    residualControl
    {
        p               {{RESIDUAL_P}};
        U               {{RESIDUAL_U}};
        "(k|omega|epsilon)" {{RESIDUAL_U}};
    }
}

potentialFlow
{
    nNonOrthogonalCorrectors 3;
}

relaxationFactors
{
    fields
    {
        p               0.3;
    }
    equations
    {
        U               0.7;
        "(k|omega|epsilon)" 0.5;
    }
}
""" + END

TEMPLATES["system/blockMeshDict"] = foam_header("dictionary", "blockMeshDict", "system") + """scale   1;

vertices
(
    ({{XMIN}} {{YMIN}} {{ZMIN}})
    ({{XMAX}} {{YMIN}} {{ZMIN}})
    ({{XMAX}} {{YMAX}} {{ZMIN}})
    ({{XMIN}} {{YMAX}} {{ZMIN}})
    ({{XMIN}} {{YMIN}} {{ZMAX}})
    ({{XMAX}} {{YMIN}} {{ZMAX}})
    ({{XMAX}} {{YMAX}} {{ZMAX}})
    ({{XMIN}} {{YMAX}} {{ZMAX}})
);

blocks
(
    hex (0 1 2 3 4 5 6 7) ({{NX}} {{NY}} {{NZ}}) simpleGrading (1 1 1)
);

edges
(
);

boundary
(
    {{NAME_XMIN}}
    {
        type patch;
        faces ((0 4 7 3));
    }
    {{NAME_XMAX}}
    {
        type patch;
        faces ((2 6 5 1));
    }
    {{NAME_YMIN}}
    {
        type patch;
        faces ((1 5 4 0));
    }
    {{NAME_YMAX}}
    {
        type patch;
        faces ((3 7 6 2));
    }
    {{NAME_ZMIN}}
    {
        type patch;
        faces ((0 3 2 1));
    }
    {{NAME_ZMAX}}
    {
        type patch;
        faces ((4 5 6 7));
    }
);

mergePatchPairs
(
);
""" + END

TEMPLATES["system/surfaceFeatureExtractDict"] = foam_header("dictionary", "surfaceFeatureExtractDict", "system") + """{{SURFACE_FILE}}
{
    // Keskin kose korumasi: 150 dereceden keskin kenarlar .eMesh'e yazilir
    extractionMethod    extractFromSurface;
    includedAngle       150;

    subsetFeatures
    {
        nonManifoldEdges    no;
        openEdges           yes;
    }

    writeObj            no;
}
""" + END

TEMPLATES["system/snappyHexMeshDict"] = foam_header("dictionary", "snappyHexMeshDict", "system") + """castellatedMesh true;
snap            true;
addLayers       {{ADD_LAYERS}};

geometry
{
    {{SURFACE_FILE}}
    {
        type    triSurfaceMesh;
        name    {{SURFACE_NAME}};
        regions
        {
{{GEOMETRY_REGIONS}}
        }
    }
{{EXTRA_GEOMETRY}}
}

castellatedMeshControls
{
    maxLocalCells       {{MAX_LOCAL_CELLS}};
    maxGlobalCells      {{MAX_GLOBAL_CELLS}};
    minRefinementCells  10;
    maxLoadUnbalance    0.10;
    nCellsBetweenLevels 3;

    features
    (
        {
            file    "{{FEATURE_FILE}}";
            level   {{FEATURE_LEVEL}};
        }
    );

    refinementSurfaces
    {
        {{SURFACE_NAME}}
        {
            level   ({{SURF_MIN}} {{SURF_MAX}});
            regions
            {
{{SURFACE_REGIONS}}
            }
        }
    }

    resolveFeatureAngle 30;

    refinementRegions
    {
{{REFINEMENT_REGIONS}}
    }

    locationInMesh {{LOCATION_IN_MESH}};
    allowFreeStandingZoneFaces true;
}

snapControls
{
    nSmoothPatch            3;
    tolerance               2.0;
    nSolveIter              50;
    nRelaxIter              5;
    nFeatureSnapIter        10;
    implicitFeatureSnap     false;
    explicitFeatureSnap     true;
    multiRegionFeatureSnap  true;
}

addLayersControls
{
    relativeSizes           true;
    layers
    {
        "(wall|body).*"
        {
            nSurfaceLayers  3;
        }
    }
    expansionRatio          1.2;
    finalLayerThickness     0.4;
    minThickness            0.1;
    nGrow                   0;
    featureAngle            130;
    slipFeatureAngle        30;
    nRelaxIter              3;
    nSmoothSurfaceNormals   1;
    nSmoothNormals          3;
    nSmoothThickness        10;
    maxFaceThicknessRatio   0.5;
    maxThicknessToMedialRatio 0.3;
    minMedialAxisAngle      90;
    nBufferCellsNoExtrude   0;
    nLayerIter              50;
}

meshQualityControls
{
    maxNonOrtho         65;
    maxBoundarySkewness 20;
    maxInternalSkewness 4;
    maxConcave          80;
    minVol              1e-13;
    minTetQuality       1e-15;
    minArea             -1;
    minTwist            0.02;
    minDeterminant      0.001;
    minFaceWeight       0.05;
    minVolRatio         0.01;
    minTriangleTwist    -1;
    nSmoothScale        4;
    errorReduction      0.75;
    relaxed
    {
        maxNonOrtho     75;
    }
}

writeFlags
(
);

mergeTolerance 1e-6;
""" + END

TEMPLATES["system/decomposeParDict"] = foam_header("dictionary", "decomposeParDict", "system") + """numberOfSubdomains {{N_CORES}};

method          scotch;
""" + END

# AI rehberleri (ROUTER.md + docs/*.md) - asagida DOCS sozlugunde tanimlidir.
DOCS: dict[str, str] = {}

PLACEHOLDER_RE = re.compile(r"\{\{([A-Z0-9_]+)\}\}")


def write_templates(force: bool = True) -> list[Path]:
    written = []
    for rel, text in TEMPLATES.items():
        path = TEMPLATE_DIR / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and not force:
            continue
        path.write_text(text, encoding="utf-8", newline="\n")
        written.append(path)
    (TEMPLATE_DIR / "constant" / "triSurface").mkdir(parents=True, exist_ok=True)
    keep = TEMPLATE_DIR / "constant" / "triSurface" / ".gitkeep"
    keep.touch()
    return written


def check_templates() -> int:
    """Tum sablonlarin dengeli parantez ve gecerli yer tutucu icerdigini dogrular."""
    errors = 0
    for rel in TEMPLATES:
        path = TEMPLATE_DIR / rel
        if not path.exists():
            print(f"[FAIL] eksik: {rel}")
            errors += 1
            continue
        text = path.read_text(encoding="utf-8")
        if "\r" in text:
            print(f"[FAIL] CRLF iceriyor: {rel}")
            errors += 1
        body = PLACEHOLDER_RE.sub("X", text)
        if "{{" in body or "}}" in body:
            print(f"[FAIL] bozuk yer tutucu: {rel}")
            errors += 1
        stripped = re.sub(r"//.*", "", re.sub(r"/\*.*?\*/", "", body, flags=re.S))
        stripped = re.sub(r'"[^"]*"', '""', stripped)
        for o, c in ("{}", "()"):
            if stripped.count(o) != stripped.count(c):
                print(f"[FAIL] dengesiz '{o}{c}' : {rel}")
                errors += 1
    if errors == 0:
        print(f"[OK] {len(TEMPLATES)} sablon dogrulandi.")
    return errors


# ----------------------------------------------------------------------------- geometriler
GEOMETRY_SCRIPT = r'''
import sys
from pathlib import Path
from build123d import Cylinder, Pos, Rot, Sphere, export_step

out = Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)

# 1) Duz boru (ic akis hacmi): D=20 mm, L=200 mm, +x boyunca. Giris -x, cikis +x.
pipe = Pos(100, 0, 0) * Rot(0, 90, 0) * Cylinder(radius=10, height=200)
export_step(pipe, str(out / "test_pipe_internal.step"))

# 2) T-manifold (ic akis hacmi): ana kol D=16 (x: 0..100), capraz kol D=20 (y: -60..60).
#    Giris -x, cikislar +y ve -y  ->  --inlet-dir -x --outlet-dir +y,-y
main = Pos(50, 0, 0) * Rot(0, 90, 0) * Cylinder(radius=8, height=100)
cross = Pos(100, 0, 0) * Rot(90, 0, 0) * Cylinder(radius=10, height=120)
manifold = main + cross
export_step(manifold, str(out / "test_manifold_2outlet.step"))

# 3) Dis akis katisi: D=60 mm kure (Re~4e4 @ 10 m/s havada, Cd ~ 0.4-0.5 beklenir)
body = Sphere(radius=30)
export_step(body, str(out / "test_body_external.step"))
print("OK")
'''


def build_test_geometries() -> bool:
    GEOM_DIR.mkdir(parents=True, exist_ok=True)
    try:
        res = subprocess.run([sys.executable, "-c", GEOMETRY_SCRIPT, str(GEOM_DIR)],
                             capture_output=True, text=True, timeout=120)
    except subprocess.TimeoutExpired:
        print("[WARN] Test geometrisi uretimi zaman asimina ugradi (120 sn).")
        return False
    if res.returncode != 0 or "OK" not in res.stdout:
        tail = (res.stderr or res.stdout).strip().splitlines()[-3:]
        print("[WARN] Test geometrileri uretilemedi (build123d kurulu mu?):")
        for line in tail:
            print("       " + line)
        return False
    for name in ("test_pipe_internal.step", "test_manifold_2outlet.step", "test_body_external.step"):
        print(f"[OK] geometries/{name}")
    return True


def write_docs() -> None:
    for rel, text in DOCS.items():
        path = ROOT / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text.lstrip("\n"), encoding="utf-8", newline="\n")
        print(f"[OK] {rel}")


def main() -> int:
    ap = argparse.ArgumentParser(description="CFD_ENGINE kurulum araci")
    ap.add_argument("--no-geometry", action="store_true", help="Test .step dosyalarini uretme")
    ap.add_argument("--no-docs", action="store_true", help="ROUTER.md ve docs/ yazma")
    ap.add_argument("--keep", action="store_true", help="Var olan sablonlarin uzerine yazma")
    ap.add_argument("--check", action="store_true", help="Yalnizca sablonlari dogrula")
    args = ap.parse_args()

    if args.check:
        return 1 if check_templates() else 0

    written = write_templates(force=not args.keep)
    print(f"[OK] master_template/: {len(written)} dosya yazildi.")
    if not args.no_docs and DOCS:
        write_docs()
    if not args.no_geometry:
        build_test_geometries()
    return 1 if check_templates() else 0


if __name__ == "__main__":
    os.chdir(ROOT)
    sys.exit(main())
