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

# AI rehberleri (ROUTER.md + docs/*.md). setup_tool.py bu metinleri diske yazar.
DOCS: dict[str, str] = {
    'ROUTER.md': '# ROUTER — CFD_ENGINE AI yonlendirici (once bunu oku, sonra YALNIZCA ilgili rehberi ac)\n\nKural: OpenFOAM sozlugu YAZMA. Yalnizca (a) kisa build123d betigi, (b) tek satir CLI komutu uret.\nKomutlar proje kokunden calisir. Windows: `cfd.bat <komut>` | Docker ici: `python cfd_tool.py <komut>`.\n\n| Kullanici istegi                                   | Ac                        | Uret                          |\n|----------------------------------------------------|---------------------------|-------------------------------|\n| "Parca/boru/dirsek/manifold ciz", parametrik model | docs/01_CAD_BUILDER.md    | geometries/<ad>.py            |\n| "Analiz et", "basinc kaybi", "Cd", "tara", "optimize" | docs/02_CFD_RUNNER.md  | tek satir cfd komutu          |\n| "Sonuc ne diyor", uyari/hata yorumu, ERROR_DIGEST  | docs/03_REPORT_READER.md  | kisa muhendislik yorumu       |\n\nHizli karar:\n1. Dosya .step ve icinden akis geciyorsa  -> `--flow internal` (varsayilan). Cisim etrafindan akis -> `--flow external`.\n   Cidarli (ici bos) gercek parca da olur: ic hacim otomatik cikarilir (`--extract-fluid auto`, kapatmak: `off`).\n2. Birim mm ise hicbir sey ekleme (`--scale 0.001` varsayilan). Metre: `--scale 1`. Inc: `--scale 0.0254`.\n3. Giris/cikis otomatik bulunamazsa: `--inlet-dir -x --outlet-dir +x` (coklu: `+y,-y`).\n4. Once `--dry-run` ile 2 sn on kontrol; `PREFLIGHT OK` gorunce asil komutu calistir.\n   Kullanici geometriyi gormek isterse: arayuzde "3B Onizleme" ya da `--preview-out x.npz` + `export3d x.npz`.\n5. Hedef metrik: ic akis `delta_p_total_pa` (kucuk iyi), dis akis `cd` (kucuk iyi).\n\nOrnek (ic akis):   cfd.bat run geometries/test_pipe_internal.step --vel 2\nOrnek (manifold):  cfd.bat run geometries/test_manifold_2outlet.step --vel 2 --inlet-dir -x --outlet-dir +y,-y\nOrnek (dis akis):  cfd.bat run geometries/test_body_external.step --vel 10 --flow external\nOrnek (optimize):  cfd.bat opt --script geometries/parametric_elbow.py --min 15,16 --max 60,24 --vel 2 --inlet-dir -x --outlet-dir +y\n\nSonuclar: runs/<vaka>/report.html (tek dosya), runs/<vaka>/summary.json, results.csv (tum gecmis).\n3B etkilesimli sonuc: arayuz "3B Sonuc" sekmesi veya `cfd.bat export3d <vaka>` -> runs/<vaka>/view3d_U.html.\nHata olursa terminalde 5 satirlik ERROR_DIGEST cikar: FIX_HINT satirini uygula, tekrar dene.\n',
    'docs/01_CAD_BUILDER.md': '# 01 — CAD BUILDER (build123d parametrik geometri)\n\nAmac: `cfd_tool.py opt/sweep` icin `build_geometry(*params) -> str` fonksiyonlu kisa betik yazmak.\nBetik `geometries/<ad>.py` olarak kaydedilir. Fonksiyon STEP yazar ve **dosya yolunu (str)** dondurur.\n\n## Zorunlu kurallar\n1. Birim **mm**. Arac `--scale 0.001` ile metreye cevirir.\n2. Ic akista model **akiskan hacmidir** (borunun ici dolu kati). Et kalinligi CIZME.\n3. Dis akista model **kati cisimdir**. Tunel CIZME (blockMesh uretir).\n4. Giris/cikis agizlari **duzlemsel** ve bir eksene dik olmali; en uc noktada bulunmali.\n5. Tek kapali kati (Solid). Birden fazla parca varsa `+` ile birlestir.\n6. Cikti yolu: `os.environ.get("CFD_GEOM_OUT", "geometries/_gen")` altinda, parametreleri iceren ad.\n7. Gecersiz parametrede `raise ValueError("...")` (optimizer bunu FAILED + ceza olarak atlar).\n8. Cikis kanalini cikis capinin en az 3 kati uzun tut (geri akis uyarisini onler).\n\n## Beyaz liste (yalnizca bunlari kullan)\n`BuildPart, BuildSketch, BuildLine, Box, Cylinder, Sphere, Cone, Torus, Circle, Rectangle, RectangleRounded,\nLine, Polyline, TangentArc, ThreePointArc, Spline, Plane, Pos, Rot, Axis, Locations, extrude, revolve, sweep,\nloft, fillet, chamfer, Mode, export_step`\n\n## Sablon A — tek parametre (difuzor acisi)\n```python\nimport math, os\nfrom build123d import Cone, Cylinder, Pos, Rot, export_step\n\ndef build_geometry(half_angle_deg: float) -> str:\n    d_in, d_out, l_in, l_out = 20.0, 40.0, 40.0, 120.0\n    if not 2 <= half_angle_deg <= 30:\n        raise ValueError("aci 2-30 derece olmali")\n    l_cone = (d_out - d_in) / 2 / math.tan(math.radians(half_angle_deg))\n    inlet = Pos(l_in / 2, 0, 0) * Rot(0, 90, 0) * Cylinder(d_in / 2, l_in)\n    cone = Pos(l_in + l_cone / 2, 0, 0) * Rot(0, 90, 0) * Cone(d_in / 2, d_out / 2, l_cone)\n    outlet = Pos(l_in + l_cone + l_out / 2, 0, 0) * Rot(0, 90, 0) * Cylinder(d_out / 2, l_out)\n    part = inlet + cone + outlet\n    out = os.path.join(os.environ.get("CFD_GEOM_OUT", "geometries/_gen"), f"diffuser_a{half_angle_deg:g}.step")\n    os.makedirs(os.path.dirname(out), exist_ok=True)\n    export_step(part, out)\n    return out\n```\nCalistir: `cfd.bat opt --script geometries/diffuser.py --min 3 --max 25 --vel 5 --evals 10`\n\n## Sablon B — iki parametre (90 derece dirsek)\nHazir dosya: `geometries/parametric_elbow.py` -> `build_geometry(bend_radius, diameter)`.\nGiris -x, cikis +y: `--inlet-dir -x --outlet-dir +y`.\n\n## Sablon C — coklu cikis (T-manifold, iki parametre)\n```python\nimport os\nfrom build123d import Cylinder, Pos, Rot, export_step\n\ndef build_geometry(d_main: float, d_branch: float) -> str:\n    if not 0.5 * d_main <= d_branch <= 1.5 * d_main:\n        raise ValueError("kol capi ana capin 0.5-1.5 kati olmali")\n    main = Pos(50, 0, 0) * Rot(0, 90, 0) * Cylinder(d_main / 2, 100)\n    cross = Pos(100, 0, 0) * Rot(90, 0, 0) * Cylinder(d_branch / 2, 140)\n    part = main + cross\n    out = os.path.join(os.environ.get("CFD_GEOM_OUT", "geometries/_gen"), f"tee_{d_main:g}_{d_branch:g}.step")\n    os.makedirs(os.path.dirname(out), exist_ok=True)\n    export_step(part, out)\n    return out\n```\nCalistir: `cfd.bat sweep --script geometries/tee.py --values "16,16;16,20;16,24" --vel 2 --inlet-dir -x --outlet-dir +y,-y`\nAyni duzlemdeki kopuk agizlar otomatik `outlet_1`, `outlet_2`... olur.\n\n## Kontrol\nBetigi yazdiktan sonra: `python geometries/<ad>.py` (varsa `__main__`) veya tek noktali `sweep` + `--dry-run` yerine\n`cfd.bat run geometries/_gen/<dosya>.step --vel 2 --dry-run` -> `PREFLIGHT OK` beklenir.\n',
    'docs/02_CFD_RUNNER.md': '# 02 — CFD RUNNER (komut sablonlari)\n\nWindows: `cfd.bat ...`  |  Docker ici / Linux: `python cfd_tool.py ...`  |  Yol: proje kokune gore.\n\n## run — tekli analiz (varsayilan kalite: medium)\n```\ncfd.bat run <dosya.step|klasor> --vel <m/s> [--flow internal|external] [--flow-dir +x] [--fluid air|water]\n        [--rho R] [--nu NU] [--scale 0.001] [--force-scale] [--quality fast|medium|fine]\n        [--turb kOmegaSST|kEpsilon|laminar] [--iter 500] [--cores auto] [--timeout 300]\n        [--inlet-dir -x] [--outlet-dir +x|+y,-y] [--name ad] [--dry-run] [--force] [--wait sn]\n        [--extract-fluid auto|on|off] [--preview-out onizleme.npz]\n```\n- `--dry-run`: ~2 sn on kontrol (kapali kati, birim, yamalar, locationInMesh, OpenFOAM) -> `PREFLIGHT OK`.\n- Ayni geometri + ayni parametre daha once `OK` cozulduyse sonuc onbellekten gelir (`--force` ezer).\n- Klasor girdisi: `inlet.stl`, `outlet.stl` (veya `outlet_1.stl`...), `wall.stl` (ortak kenarli, kapali).\n- `--extract-fluid` (yalnizca STEP + ic akis): `auto` (varsayilan) delikli duzlemsel uc yuzeyi olan cidarli parcada\n  agizlari tapalayip ic boslugu akiskan hacmi yapar; akiskan hacmi STEP\'lerinde hicbir sey degistirmez.\n  `on` zorlar (agiz/bosluk yoksa NO_OPENING / NO_CAVITY), `off` kapatir.\n- `--preview-out X.npz`: kilitsiz on kontrol + 3B onizleme verisi (calisan analizi beklemez).\n- Her basarili kosum `runs/<vaka>/view3d.npz` yazar (duvar basinci, 3 merkez kesit, akim cizgileri).\n\n## opt — hibrit optimizasyon (varsayilan kalite: fast)\n```\ncfd.bat opt --script geometries/x.py --min a1[,a2] --max u1[,u2] --vel <m/s> [--evals 12] [--step auto]\n        [--flow ...] [--inlet-dir ...] [--outlet-dir ...] [--keep-mesh] [--name seri]\n```\n- Hedef: ic akis `delta_p_total_pa`, dis akis `cd` -> minimize.\n- Asama 1: Latin Hypercube (butcenin yarisi, evals >= 6). Asama 2: en iyi noktadan yerel arama\n  (1 parametre: bounded Brent, 2-4 parametre: Powell, sinirli).\n- Kuantizasyon: aday degerler `--step` adimina yuvarlanir (auto: aralik %1, en az 0.05) -> tekrarlar 0 sn.\n- Plato: yerel asamada son 4 gecerli degerlendirmede iyilesme < %0.5 ise erken biter.\n- Gecersiz CAD / ag / cozucu hatasi = FAILED + 1e12 ceza; dongu cokmez.\n- Ciktilar: `runs/<seri>_report.html` (gecmis), `runs/<seri>_comparison.html` (en iyi 6), `runs/<seri>_eNNN/`.\n\n## sweep — parametre taramasi\n```\ncfd.bat sweep --script geometries/x.py --values "10,20,30" --vel 2        (tek parametre)\ncfd.bat sweep --script geometries/x.py --values "10,5;20,10" --vel 2      (coklu: ; ile ayrilir)\n```\n\n## compare — kiyaslama (ag silinmis olsa bile summary.json\'dan)\n`cfd.bat compare vaka_a vaka_b [vaka_c ...]` -> `runs/comparison_report.html`\n\n## export3d — etkilesimli 3B HTML (cevrimdisi, paylasilabilir)\n```\ncfd.bat export3d <vaka>                 -> runs/<vaka>/view3d_U.html ve view3d_p.html\ncfd.bat export3d <vaka> --field p --out sunum.html\ncfd.bat export3d runs/_ui/onizleme.npz  -> geometri onizleme HTML\n```\n\n## clean — disk\n`cfd.bat clean [--days 7] [--temp-only] [--purge-failed]`  (report.html ve summary.json\'a dokunmaz)\n\n## Kalite secimi\n| kalite | kullanim | tipik hucre | katman | sure (4 cekirdek) |\n|--------|----------|-------------|--------|-------------------|\n| fast   | opt/sweep, eskiz | ~10k-60k | yok | 10-30 sn |\n| medium | run varsayilani  | ~60k-150k | yok | 1-2 dk |\n| fine   | son dogrulama    | ~150k-350k | 3 katman (kotuyse otomatik kaldirilir) | 3-8 dk |\n',
    'docs/03_REPORT_READER.md': '# 03 — REPORT READER (sonuc yorumlama)\n\n## results.csv sutunlari\n`timestamp, run_hash, case_name, flow_type, param_value, fluid, quality, turb_model, velocity_ms,\ndelta_p_total_pa, delta_p_static_pa, cd, fd_n, u_max_ms, flow_lpm, mass_err_pct, reynolds, y_plus_avg,\noutlet_splits, mesh_cells, warnings, status`\n- `delta_p_total_pa`: ANA METRIK. Kutle agirlikli toplam basinc kaybi (giris P0 - cikis P0). Daima >= 0 olmali.\n- `delta_p_static_pa`: yardimci. Difuzorde negatif olabilir (basinc geri kazanimi) — bu kayip degildir.\n- `outlet_splits`: `outlet_1:49.8%;outlet_2:50.2%` — toplam debideki paylar. Cikislar ayni ortam basincina (p=0) acilir.\n- `cd`, `fd_n`: dis akis surukleme katsayisi ve kuvveti (Aref = akisa dik izdusum alani).\n- `warnings`: saglik uyari kodlari; `status`: OK | FAILED.\n\n## 5 saglik uyarisi\n| kod | anlami | ne yapmali |\n|-----|--------|------------|\n| CONVERGENCE | son 50 iterde hedef > %1 oynuyor veya artik > 1e-3 | `--iter` artir; kaliteyi degistir |\n| MASS_BALANCE | giris/cikis debi farki > %1 | yakinsama yetersiz veya ag sorunlu; fine dene |\n| MACH | havada max hiz > 100 m/s | sikistirilamaz varsayim gecersiz; sonuc guvenilmez |\n| BACKFLOW | bir cikista > %0.5 ters akis | cikis kanalini uzat (en az 3-5 cap) |\n| YPLUS | y+ 5-30 (tampon) veya > 300; kEpsilon icin < 30 | fine (katman) dene; goreli kiyasta tolere edilebilir |\nEk bilgi kodlari: `MESH_RESOLUTION` (hedef cozunurluk tutmadi), `FAST_QUALITY` (Cd goreli), `LAYERS_DROPPED`\n(katmanli ag kotu, katmansiz kullanildi), `MPI_FALLBACK` (tek cekirdege dusuldu), `POTENTIAL_SKIPPED`.\n`[INFO] FLUID_EXTRACTED`: cidarli parcadan ic hacim cikarildi (hacimler yazilir; hata degildir).\n\n## ERROR_DIGEST (5 satir)\n```\nSTAGE     : PREFLIGHT | CAD | MESH | SOLVER | REPORT | LOCK\nCASE      : vaka adi\nREASON    : KOD: aciklama\nLAST_LINES: en kritik 3 log satiri\nFIX_HINT  : onerilen cozum\n```\n| KOD | neden | cozum |\n|-----|-------|-------|\n| UNIT_SANITY_CHECK | olcek sonrasi boy < 1 mm veya > 50 m | FIX_HINT\'teki `--scale` degerini kullan |\n| NOT_WATERTIGHT / NOT_SOLID | kapali kati degil | CAD\'de bosluklari kapat, kati olarak disa aktar |\n| PORT_NOT_FOUND | verilen yonde duzlemsel agiz yok | FIX_HINT\'teki yon listesinden sec |\n| INLET_DIR_FAIL / LOCATION_FAIL | hacim ici nokta bulunamadi | cidarli parcaysa `--extract-fluid on`; yoksa STEP\'in akiskan hacmi oldugunu kontrol et |\n| NO_OPENING / NO_CAVITY / EXTRACT_FAIL | `--extract-fluid on` agiz/bosluk bulamadi | agizlar duz ve delikli olmali; olmuyorsa ic hacmi CAD\'de cikar |\n| MESH_LEAK | ag disari tasti | geometri sizdiriyor; CAD\'i onar |\n| PATCH_MISSING | agiz agda kayboldu | `--quality fine` veya agzi buyut |\n| BAD_MESH | checkMesh basarisiz | geometriyi sadelestir |\n| DIVERGED | NaN / FPE / sureklilik patlamasi | hizi dusur, cikis kanalini uzat, fine dene |\n| TIMEOUT | sert sure siniri | `--timeout` artir veya `--quality fast` |\n| BUSY | baska analiz calisiyor | bekle, `--wait 600` ya da arayuzden durdur |\n| NO_OPENFOAM | Docker disinda calistirildi | `cfd.bat` kullan |\n\n## Yorum sablonu (AI cevabi)\n"<vaka>: dP_total = X Pa (Re = Y, Z hucre). Saglik: <uyari yok | uyarilar>. Karsilastirma: <en iyi tasarim>.\nOneri: <tek cumle>."\n',
}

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

# 3) Cidarli T-manifold (gercek parca: metal govde, ici bos). Ic akis hacmi --extract-fluid ile
#    otomatik cikarilir: ana kol ic D=16 / dis D=20, capraz kol ic D=20 / dis D=24.
outer = Pos(50, 0, 0) * Rot(0, 90, 0) * Cylinder(radius=10, height=100) + \
    Pos(100, 0, 0) * Rot(90, 0, 0) * Cylinder(radius=12, height=120)
bore = Pos(50, 0, 0) * Rot(0, 90, 0) * Cylinder(radius=8, height=100) + \
    Pos(100, 0, 0) * Rot(90, 0, 0) * Cylinder(radius=10, height=120)
export_step(outer - bore, str(out / "test_manifold_hollow.step"))

# 4) Dis akis katisi: D=60 mm kure (Re~4e4 @ 10 m/s havada, Cd ~ 0.4-0.5 beklenir)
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
    for name in ("test_pipe_internal.step", "test_manifold_2outlet.step", "test_manifold_hollow.step",
                 "test_body_external.step"):
        print(f"[OK] geometries/{name}")
    return True


def write_docs(force: bool = True) -> None:
    for rel, text in DOCS.items():
        path = ROOT / rel
        if path.exists() and not force:
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        print(f"[OK] {rel}")


def main() -> int:
    ap = argparse.ArgumentParser(description="CFD_ENGINE kurulum araci")
    ap.add_argument("--no-geometry", action="store_true", help="Test .step dosyalarini uretme")
    ap.add_argument("--no-docs", action="store_true", help="ROUTER.md ve docs/ yazma")
    ap.add_argument("--keep", action="store_true", help="Var olan sablon ve rehberlerin uzerine yazma")
    ap.add_argument("--check", action="store_true", help="Yalnizca sablonlari dogrula")
    args = ap.parse_args()

    if args.check:
        return 1 if check_templates() else 0

    written = write_templates(force=not args.keep)
    print(f"[OK] master_template/: {len(written)} dosya yazildi.")
    if not args.no_docs and DOCS:
        write_docs(force=not args.keep)
    if not args.no_geometry:
        build_test_geometries()
    return 1 if check_templates() else 0


if __name__ == "__main__":
    os.chdir(ROOT)
    sys.exit(main())
