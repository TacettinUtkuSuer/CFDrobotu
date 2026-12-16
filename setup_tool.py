#!/usr/bin/env python3
"""CFD_ENGINE kurulum aracı.

Kurar:
  * master_template/   : Sabit OpenFOAM ESI v2406 sözlükleri ({{PLACEHOLDER}} yer tutuculu)
  * geometries/        : 3 doğrulama geometrisi (.step) - build123d ile üretilir
  * ROUTER.md, docs/   : Düşük tokenli AI rehberleri

Kullanım:
  python setup_tool.py                 # hepsini kur (var olan şablonları günceller)
  python setup_tool.py --no-geometry   # yalnızca şablon + rehberler
  python setup_tool.py --check         # şablonlarda bozuk yer tutucu var mi kontrol et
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
    // Giris/cikis BC'si secilen sinir kosulu moduna gore doldurulur (hiz | debi | basinc farki)
    "inlet.*"
    {
{{U_INLET_BC}}
    }
    "outlet.*"
    {
{{U_OUTLET_BC}}
    }
    "(wall|body).*"
    {
        type            {{U_WALL}};
    }
    "(tunnel|background).*"
    {
        type            slip;
    }
{{U_PATCH_BC}}
}
""" + END

TEMPLATES["0.orig/p"] = foam_header("volScalarField", "p", "0") + """// Sikistirilamaz: kinematik basinc (p/rho) [m2/s2], raporda rho ile carpilir.
// Sikistirilabilir: mutlak basinc [Pa].
dimensions      {{P_DIMS}};

internalField   uniform {{P_INIT}};

boundaryField
{
    "inlet.*"
    {
{{P_INLET_BC}}
    }
    "outlet.*"
    {
{{P_OUTLET_BC}}
    }
    "(wall|body).*"
    {
        type            zeroGradient;
    }
    "(tunnel|background).*"
    {
        type            slip;
    }
{{P_PATCH_BC}}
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
TEMPLATES["system/controlDict"] = foam_header("dictionary", "controlDict", "system") + """application     {{APPLICATION}};

startFrom       latestTime;
startTime       0;
stopAt          endTime;
endTime         {{END_TIME}};
deltaT          {{DELTA_T}};
{{TIME_CONTROLS}}
writeControl    {{WRITE_CONTROL}};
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
    // Kutle agirlikli toplam basinc icin alan [Pa]:
    //   sikistirilamaz total(p) = rhoInf*p + 0.5*rhoInf*|U|^2 ; sikistirilabilir total(p) = p + 0.5*rho*|U|^2
    totalPressure
    {
        type            pressure;
        libs            (fieldFunctionObjects);
        mode            total;
{{PRESSURE_RHO}}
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
        fields          ({{MINMAX_FIELDS}});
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
        fields          (p total(p){{PATCH_EXTRA_FIELDS}});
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
{{FORCE_RHO}}
        pRef            {{P_REF}};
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
{{SURFACE_ZONE}}            regions
            {
{{SURFACE_REGIONS}}
            }
        }
{{EXTRA_SURFACES}}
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
    'ROUTER.md': '# ROUTER — CFD_ENGINE AI yönlendirici (önce bunu oku, sonra YALNIZCA ilgili rehberi aç)\n\nKural: OpenFOAM sözlüğü YAZMA. Yalnızca (a) kısa build123d betiği, (b) tek satır CLI komutu üret.\nKomutlar proje kökünden çalışır. Windows: `cfd.bat <komut>` | Docker içi: `python cfd_tool.py <komut>`.\n\n| Kullanıcı isteği                                   | Aç                        | Üret                          |\n|----------------------------------------------------|---------------------------|-------------------------------|\n| "Parça/boru/dirsek/manifold çiz", parametrik model | docs/01_CAD_BUILDER.md    | geometries/<ad>.py            |\n| "Analiz et", "basınç kaybı", "Cd", "tara", "optimize" | docs/02_CFD_RUNNER.md  | tek satır cfd komutu          |\n| "Sonuç ne diyor", uyarı/hata yorumu, ERROR_DIGEST  | docs/03_REPORT_READER.md  | kısa mühendislik yorumu       |\n| "Doğrula", "güvenilir mi", ağ bağımsızlığı, GCI    | docs/04_VALIDATION.md     | `validate` / `--mesh-study`   |\n\nKullanıcı CFD bilmiyor / ayar vermeden derdini anlatıyorsa: arayüzde **Asistan** sekmesini önerin veya\n`cfd.bat ask "<kullanıcının cümlesi>" -g <dosya>` çalıştırın; eksik bilgiyi o sorar, modeli gerekçeyle seçer\n(`--yes`: bilinmeyenlere varsayılan, `--dry-run` / `--run`). Asistanın yazdığı eşdeğer `run` komutu düzenlenebilir.\n\nHızlı karar:\n1. Dosya .step ve içinden akış geçiyorsa  -> `--flow internal` (varsayılan). Cisim etrafından akış -> `--flow external`.\n   Cidarlı (içi boş) gerçek parça da olur: iç hacim otomatik çıkarılır (`--extract-fluid auto`, kapatmak: `off`).\n2. Birim mm ise hiçbir şey ekleme (`--scale 0.001` varsayılan). Metre: `--scale 1`. İnç: `--scale 0.0254`.\n3. Giriş/çıkış otomatik bulunamazsa: `--inlet-dir -x --outlet-dir +x` (çoklu: `+y,-y`).\n4. Önce `--dry-run` ile 2 sn ön kontrol; `PREFLIGHT OK` görünce asıl komutu çalıştır.\n   Kullanıcı geometriyi görmek isterse: arayüzde "3B Önizleme" ya da `--preview-out x.npz` + `export3d x.npz`.\n5. Hedef metrik: iç akış `delta_p_total_pa` (küçük iyi), dış akış `cd` (küçük iyi).\n6. Dişli/vidalı, radyuslu, pahlı gerçek CAD: sadeleştirme varsayılan açıktır (`--simplify auto`); küçük delikleri de\n   kapatmak için `--simplify full`, hiç dokunmamak için `--simplify off`.\n7. Sınır koşulu: kullanıcı debi verdiyse `--flow-rate 12lpm` (kg/s, m3/h da olur), basınç farkı verdiyse\n   `--dp 250`, aksi halde `--vel`. Çıkışlar farklı basınçtaysa `--outlet-p outlet_1=300,outlet_2=0`.\n8. Fizik: Ma > 0.3, sıcaklık/ısı, gaz yoğunluğu değişiyorsa `--model compressible` (ideal gaz, `--fluid co2|he|...`,\n   `--t-in`, `--p-op`, `--wall-t`/`--wall-q`). Transonik/süpersonik (Ma > 0.7, şok): `--model highmach --mach 2`.\n   Emin değilsen `--model auto`.\n9. Girdap kopması / salınım / başlangıç süreci: `--transient` (uzun silindir/kanat için `--quasi-2d`).\n   Fan, pervane, karıştırıcı, dönen mil: `--rpm 3000 --rot-axis x` (MRF; tork ve mil gücü raporlanır).\n9b. Kapalı kutu/oda, sıcak-soğuk duvar, doğal taşınım: `--flow closed --gravity -z --wall-t "-x=310,+x=290"`.\n   Isıtılan katı (çip, soğutucu) dış akışta: `--solid aluminum --solid-q 15`. Su/hava serbest yüzey: `--vof "box=..."`\n   (+ `--gravity -z --transient`). Rotor-stator etkileşimi: `--rot-mode ami`. Fan eğrisi: `--fan-curve "0:300,40:0"`.\n   Filtre/ızgara: `--porous "box=...;dp=50@1,180@2"`. Pürüzlü boru: `--roughness 0.045 --turb kEpsilon`.\n   Uygulama türü belliyse `--preset <ad>` (`cfd.bat presets`). Çok vaka: `batch vakalar.csv`. Rapor dosyası: `export <vaka>`.\n10. Sonuç kritikse: `--mesh-study` (3 ağ + GCI). Kurulum şüphesinde: `validate --quick`.\n11. Optimizasyon/tarama paralel çalışır (`--parallel auto`); büyük ağda snappyHexMesh de paraleldir (`--mesh-parallel auto`).\n\nÖrnek (iç akış):   cfd.bat run geometries/test_pipe_internal.step --vel 2\nÖrnek (manifold):  cfd.bat run geometries/test_manifold_2outlet.step --vel 2 --inlet-dir -x --outlet-dir +y,-y\nÖrnek (dişli):     cfd.bat run geometries/test_pipe_threaded.step --vel 2\nÖrnek (dış akış):  cfd.bat run geometries/test_body_external.step --vel 10 --flow external\nÖrnek (debi):      cfd.bat run geometries/test_manifold_2outlet.step --flow-rate 20lpm --outlet-p outlet_1=50,outlet_2=0 --inlet-dir -x --outlet-dir +y,-y\nÖrnek (ΔP):        cfd.bat run geometries/test_pipe_internal.step --dp 250\nÖrnek (ısı/gaz):   cfd.bat run parca.step --vel 20 --model compressible --t-in 300 --wall-t 400\nÖrnek (süpersonik):cfd.bat run geometries/test_body_external.step --mach 2 --flow external --model highmach --turb inviscid\nÖrnek (transient): cfd.bat run silindir.step --vel 0.15 --flow external --transient --quasi-2d --turb laminar\nÖrnek (fan, MRF):  cfd.bat run fan.step --vel 5 --rpm 3000 --rot-axis x\nÖrnek (kavite):    cfd.bat run kutu.step --flow closed --gravity -z --wall-t "-x=310,+x=290" --turb laminar --iter 3000\nÖrnek (CHT):       cfd.bat run sogutucu.step --flow external --vel 2 --solid aluminum --solid-q 15 --iter 2500\nÖrnek (VOF):       cfd.bat run tank.step --flow closed --gravity -z --vof "box=-50,-50,-50,50,50,0" --transient --end-time 1\nÖrnek (Pareto):    cfd.bat opt --script geometries/parametric_elbow.py --min 15,16 --max 60,24 --vel 2 --inlet-dir -x --outlet-dir +y --objectives "dp:min,q:max"\nÖrnek (doğrula):   cfd.bat validate --quick\nÖrnek (optimize):  cfd.bat opt --script geometries/parametric_elbow.py --min 15,16 --max 60,24 --vel 2 --inlet-dir -x --outlet-dir +y\n\nSonuçlar: runs/<vaka>/report.html (tek dosya), runs/<vaka>/summary.json, results.csv (tüm geçmiş).\n3B etkileşimli sonuç: arayüz "3B Sonuç" sekmesi veya `cfd.bat export3d <vaka>` -> runs/<vaka>/view3d_U.html.\nHata olursa terminalde 5 satırlık ERROR_DIGEST çıkar: FIX_HINT satırını uygula, tekrar dene.\n',
    'docs/01_CAD_BUILDER.md': '# 01 — CAD BUILDER (build123d parametrik geometri)\n\nAmaç: `cfd_tool.py opt/sweep` için `build_geometry(*params) -> str` fonksiyonlu kısa betik yazmak.\nBetik `geometries/<ad>.py` olarak kaydedilir. Fonksiyon STEP yazar ve **dosya yolunu (str)** döndürür.\n\n## Zorunlu kurallar\n1. Birim **mm**. Araç `--scale 0.001` ile metreye çevirir.\n2. İç akışta model **akışkan hacmidir** (borunun içi dolu katı). Et kalınlığı ÇİZME.\n3. Dış akışta model **katı cisimdir**. Tünel ÇİZME (blockMesh üretir).\n4. Giriş/çıkış ağızları **düzlemsel** ve bir eksene dik olmalı; en uç noktada bulunmalı.\n5. Tek kapalı katı (Solid). Birden fazla parça varsa `+` ile birleştir.\n6. Çıktı yolu: `os.environ.get("CFD_GEOM_OUT", "geometries/_gen")` altında, parametreleri içeren ad.\n7. Geçersiz parametrede `raise ValueError("...")` (optimizer bunu FAILED + ceza olarak atlar).\n8. Çıkış kanalini çıkış çapının en az 3 katı uzun tut (geri akış uyarısını önler).\n\n## Beyaz liste (yalnızca bunları kullan)\n`BuildPart, BuildSketch, BuildLine, Box, Cylinder, Sphere, Cone, Torus, Circle, Rectangle, RectangleRounded,\nLine, Polyline, TangentArc, ThreePointArc, Spline, Plane, Pos, Rot, Axis, Locations, extrude, revolve, sweep,\nloft, fillet, chamfer, Mode, export_step`\n\n## Şablon A — tek parametre (difüzör açısı)\n```python\nimport math, os\nfrom build123d import Cone, Cylinder, Pos, Rot, export_step\n\ndef build_geometry(half_angle_deg: float) -> str:\n    d_in, d_out, l_in, l_out = 20.0, 40.0, 40.0, 120.0\n    if not 2 <= half_angle_deg <= 30:\n        raise ValueError("açı 2-30 derece olmalı")\n    l_cone = (d_out - d_in) / 2 / math.tan(math.radians(half_angle_deg))\n    inlet = Pos(l_in / 2, 0, 0) * Rot(0, 90, 0) * Cylinder(d_in / 2, l_in)\n    cone = Pos(l_in + l_cone / 2, 0, 0) * Rot(0, 90, 0) * Cone(d_in / 2, d_out / 2, l_cone)\n    outlet = Pos(l_in + l_cone + l_out / 2, 0, 0) * Rot(0, 90, 0) * Cylinder(d_out / 2, l_out)\n    part = inlet + cone + outlet\n    out = os.path.join(os.environ.get("CFD_GEOM_OUT", "geometries/_gen"), f"diffuser_a{half_angle_deg:g}.step")\n    os.makedirs(os.path.dirname(out), exist_ok=True)\n    export_step(part, out)\n    return out\n```\nÇalıştır: `cfd.bat opt --script geometries/diffuser.py --min 3 --max 25 --vel 5 --evals 10`\n\n## Şablon B — iki parametre (90 derece dirsek)\nHazır dosya: `geometries/parametric_elbow.py` -> `build_geometry(bend_radius, diameter)`.\nGiriş -x, çıkış +y: `--inlet-dir -x --outlet-dir +y`.\n\n## Şablon C — çoklu çıkış (T-manifold, iki parametre)\n```python\nimport os\nfrom build123d import Cylinder, Pos, Rot, export_step\n\ndef build_geometry(d_main: float, d_branch: float) -> str:\n    if not 0.5 * d_main <= d_branch <= 1.5 * d_main:\n        raise ValueError("kol çapı ana çapın 0.5-1.5 katı olmalı")\n    main = Pos(50, 0, 0) * Rot(0, 90, 0) * Cylinder(d_main / 2, 100)\n    cross = Pos(100, 0, 0) * Rot(90, 0, 0) * Cylinder(d_branch / 2, 140)\n    part = main + cross\n    out = os.path.join(os.environ.get("CFD_GEOM_OUT", "geometries/_gen"), f"tee_{d_main:g}_{d_branch:g}.step")\n    os.makedirs(os.path.dirname(out), exist_ok=True)\n    export_step(part, out)\n    return out\n```\nÇalıştır: `cfd.bat sweep --script geometries/tee.py --values "16,16;16,20;16,24" --vel 2 --inlet-dir -x --outlet-dir +y,-y`\nAynı düzlemdeki kopuk ağızlar otomatik `outlet_1`, `outlet_2`... olur.\n\n## Kontrol\nBetiği yazdiktan sonra: `python geometries/<ad>.py` (varsa `__main__`) veya tek noktalı `sweep` + `--dry-run` yerine\n`cfd.bat run geometries/_gen/<dosya>.step --vel 2 --dry-run` -> `PREFLIGHT OK` beklenir.\n',
    'docs/02_CFD_RUNNER.md': '# 02 — CFD RUNNER (komut şablonları)\n\nWindows: `cfd.bat ...`  |  Docker içi / Linux: `python cfd_tool.py ...`  |  Yol: proje köküne göre.\n\n## ask — asistan (Türkçe anlatım -> sorular -> gerekçeli ayarlar)\n```\ncfd.bat ask "<serbest Türkçe metin>" -g <dosya> [-a id=değer ...] [--yes] [--dry-run | --run] [--name ad]\n```\nSoru kimlikleri: flow, flow_conflict, scale, fluid, custom_rho, custom_nu (cSt|cP|m2/s), inlet_dir, inflow\n(`"30 lpm"`, `"2 m/s"`, `"250 Pa"`, `"1 bar"`), speed_ext (`m/s|km/h|mach`), mach, flow_dir, closed_drive\n(thermal|vof), hot_wall / cold_wall (`"-x 40 C"`), vof_frac (%), heat_src (t|q|solid), wall_t, heat_w (`W|kW|W/m2`),\nmaterial, t_in, rpm, goal. `id=?` = bilmiyorum (varsayılan, "varsayıldı" etiketiyle). Çıktıdaki eşdeğer `run`\nkomutu ayarların tamamıdır.\n\n## run — tekli analiz (varsayılan kalite: medium)\n```\ncfd.bat run <dosya.step|klasör> (--vel <m/s> | --mach M | --flow-rate Q | --dp Pa) [--outlet-p ...]\n        [--flow internal|external] [--flow-dir +x] [--fluid air|water|n2|co2|he|...] [--model auto|...]\n        [--rho R] [--nu NU] [--scale 0.001] [--force-scale] [--quality fast|medium|fine]\n        [--turb kOmegaSST|kEpsilon|laminar|inviscid] [--iter 500] [--cores auto] [--timeout 300]\n        [--inlet-dir -x] [--outlet-dir +x|+y,-y] [--name ad] [--dry-run] [--force] [--wait sn]\n        [--extract-fluid auto|on|off] [--preview-out onizleme.npz]\n        [--simplify off|auto|full] [--simplify-size mm] [--mesh-parallel auto|on|off]\n        [--t-in K] [--p-op Pa] [--wall-t K | --wall-q W/m2] [--transient] [--end-time s] [--max-co C]\n        [--rpm N --rot-axis x] [--quasi-2d] [--mesh-study [--metric m]]\n```\n- `--dry-run`: ~2 sn ön kontrol (kapalı katı, birim, yamalar, locationInMesh, OpenFOAM) -> `PREFLIGHT OK`.\n- Aynı geometri + aynı parametre daha önce `OK` çözüldüyse sonuç önbellekten gelir (`--force` ezer).\n- Klasör girdisi: `inlet.stl`, `outlet.stl` (veya `outlet_1.stl`...), `wall.stl` (ortak kenarli, kapalı).\n- `--extract-fluid` (yalnızca STEP + iç akış): `auto` (varsayılan) delikli düzlemsel uç yüzeyi olan cidarlı parçada\n  ağızları tapalayıp iç boşluğu akışkan hacmi yapar; akışkan hacmi STEP\'lerinde hiçbir şey değiştirmez.\n  `on` zorlar (ağız/boşluk yoksa NO_OPENING / NO_CAVITY), `off` kapatır.\n- `--simplify` (yalnızca STEP, varsayılan `auto`): CFD için anlamsız ayrıntıyı ağdan önce kaldırır.\n  `auto`: diş/vida yüzeyleri (dış diş -> anma çapı silindiri, iç diş -> düz delik), köşegenin %1\'inden küçük\n  radyus ve pahlar. `full`: ek olarak köşegenin %2\'sinden küçük çaplı delikler kapanır. `off`: dokunma.\n  `--simplify-size 0.5` eşiği model biriminde (mm) ezer. Kaldırılanlar `[INFO] SIMPLIFIED:` satırında ve\n  önizlemede (orijinal parça yarı saydam) görünür; her işlem doğrulanır, bozulursa geri alınır.\n  Sadeleştirme akışkan hacmi çıkarmadan önce yapılır: dişli ağızlı cidarlı boru doğrudan çözülebilir.\n- `--mesh-parallel`: `auto` (varsayılan) >60k hücre tahmini ve >1 çekirdekte snappyHexMesh\'i MPI ile paralel\n  çalıştırır (decomposePar -> snappyHexMesh -parallel -> reconstructParMesh). Hata olursa seri ağa düşer\n  (`MESH_MPI_FALLBACK`). `on` zorlar, `off` kapatır.\n- `--cores auto`: ağ tahminine göre ~20k hücre/çekirdek, en fazla (fiziksel çekirdek - 1), üst sınır 32\n  (`CFD_MAX_CORES` ortam değişkeniyle değiştirilir). Küçük ağda fazla çekirdek MPI yüküyle yavaşlatır.\n- `--preview-out X.npz`: kilitsiz ön kontrol + 3B önizleme verisi (çalışan analizi beklemez).\n- Her başarılı koşum `runs/<vaka>/view3d.npz` yazar (duvar basıncı, 3 merkez kesit, akım çizgileri).\n\n## Sınır koşulu (tam olarak BİRİ zorunlu)\n| bayrak | anlamı | örnek |\n|--------|--------|-------|\n| `--vel 2` | giriş / serbest akış hızı [m/s] | iç ve dış akış |\n| `--mach 2` | Ma x ses hızı(T_in) | dış akış, yüksek hız |\n| `--flow-rate 12lpm` | giriş debisi; birden çok girişte alanla bölünür. Birim: `lpm`, `lps`, `m3/s`, `m3/h`, `kg/s`, `kg/h` (birimsiz = m3/s) | yalnızca iç akış |\n| `--dp 250` | giriş TOPLAM basıncı - çıkış basıncı [Pa] (`--dp-type static`: statik basınç farkı); debi sonuçtur | yalnızca iç akış |\n- `--outlet-p outlet_1=300,outlet_2=0` (veya tek değer `--outlet-p 500`): çıkış gösterge basınçları [Pa]. Verilmeyen çıkış 0.\n  Farklı çıkış basınçlarında ters akış olabilir (BACKFLOW uyarısı) — bu gerçek fiziktir.\n- Sıkıştırılabilirde basınçlar gösterge (gauge) verilir, çözücüye `--p-op` (mutlak çalışma basıncı, varsayılan 101325) eklenir.\n\n## Fizik modeli (`--model`)\n| model | çözücü (kararlı / zamana bağlı) | ne zaman |\n|-------|----------------------------------|----------|\n| `incompressible` (varsayılan) | simpleFoam / pimpleFoam | Ma < 0.3, sıvılar, ısı yok |\n| `compressible` | rhoSimpleFoam / rhoPimpleFoam (ideal gaz; su için rhoConst) | 0.3 < Ma < 0.7, ısı transferi, yoğunluk değişimi |\n| `highmach` | rhoCentralFoam (Kurganov, daima zamana bağlı) | transonik / süpersonik, şok |\n| `auto` | Mach\'a göre seçer; duvar ısıl koşulu -> compressible (`MODEL_AUTO` notu) | emin değilseniz |\n- Gazlar: `--fluid air|n2|o2|co2|he|h2|ch4|ar|water`; özel gaz `--gas-mw --gas-cp --gas-mu --gas-pr`.\n- `--t-in 293.15` giriş sıcaklığı [K], `--p-op 101325` çalışma basıncı [Pa].\n- Isı: `--wall-t 350` (sabit duvar sıcaklığı) veya `--wall-q 2000` (W/m2, pozitif = akışkana). Rapor: T_out,\n  duvar ısısı ve enerji dengesi (ṁ·cp·ΔT, `ENERGY_BALANCE`).\n- `--turb inviscid`: sürtünmesiz (Euler) — şok/sıkıştırılabilirlik doğrulamasında.\n\n## Zamana bağlı (`--transient`)\n`--end-time` (varsayılan: dış akış 100·Lref/U, iç akış 5 geçiş süresi), `--max-co 0.9` (uyarlanır Δt).\nRaporlanan değerler son yarının ortalamasıdır (fieldAverage); Cl salınımından Strouhal sayısı (FFT) ve Cl rms.\n`--quasi-2d`: dış akışta silindir/kanat gibi uzun cisim için ince açıklıklı (0.5·D) kayma duvarlı tünel;\nAref = D·açıklık (`QUASI_2D` notu). Girdap kopması (Re 50-200) için laminer + transient önerilir.\n\n## Dönen parça (MRF, `--rpm`)\n`--rpm 3000 [--rot-axis x] [--rot-origin 0,0,0] [--rot-radius 25] [--rot-length 40]` (model birimi, mm).\nVarsayılan eksen = akış yönü, merkez = sınır kutusu merkezi, yarıçap parçayı kapsar. Dönen silindir içindeki\nduvarlar `body_rotor` olur: tork [N·m] ve mil gücü [W] raporlanır. highmach ile kullanılamaz (BAD_OPTION).\nYön sağ el kuralıdır (eksen yönünde başparmak).\n\n## Kapalı hacim, kaldırma kuvveti (`--flow closed`, `--gravity`)\n`--flow closed --gravity -z --wall-t "-x=310,+x=290"`: giriş/çıkışsız hacim; düz duvarlar yönlerine göre\n`wall_px/mx/py/my/pz/mz`. buoyantSimpleFoam/PimpleFoam (p_rgh; gazda ideal gaz, suda Boussinesq). Rapor: Nusselt\n(sıcak/soğuk duvar), Rayleigh, duvar başına ısı ve ortalama basınç. İç akışta `--gravity` = karışık taşınım.\n\n## Eşlenik ısı (`--solid`, yalnızca dış akış, kararlı)\n`--solid aluminum|copper|steel|plastic|"k=..,rho=..,cp=.." --solid-q <W>`: cisim katı bölge olur\n(chtMultiRegionSimpleFoam; snappy cellZone `solid` -> topoSet `fluid` -> splitMeshRegions). Rapor: katı T_max/T_ort,\nyüzey T, arayüz ısısı (= kaynak, CHT_BALANCE), h, Nu. En az 2000-3000 iter; çözüm tek çekirdek.\n\n## İki faz (`--vof`, interFoam, zamana bağlı)\n`--vof "box=x0,y0,z0,x1,y1,z1[;inlet=water|air]"` + `--gravity -z`: başlangıç su kutusu (model birimi), giriş fazı.\nİç akış veya kapalı hacim. Rapor: sıvı hacmi ve değişimi, kapalı hacimde duvar ortalama basınçları. maxCo = maxAlphaCo 0.5.\nSuda tek fazlı çözümlerde kavitasyon göstergesi otomatik: p_min mutlak, buhar basıncı, σ, CAVITATION uyarısı.\n\n## Diğer bölge/sınır seçenekleri\n- `--fan-curve "0:300,20:200,40:0"` (L/dk:Pa) giriş fan eğrisi (iç akış). `--inlet-table "rampa:0.5"` | `"0:0,1:1"` |\n  `"puls:0.2,5"` zamanla değişen giriş çarpanı (transient).\n- `--porous "box=...;d=1e7;f=100"` veya `"box=...;dp=50@1,180@2[;len=20][;dir=x]"` Darcy-Forchheimer bölgesi.\n- `--roughness 0.045` [mm] duvar kum pürüzü (kEpsilon önerilir). `--rot-mode ami` kayan ağ (MRF yerine).\n- `--preset <ad>` akıllı varsayılanlar (`cfd.bat presets`); açık bayrak her zaman ezer.\n- `--resume` aynı vakanın son çözümünden devam; `--init-from <vaka>` mapFields ile başlangıç alanı.\n\n## batch / export / sens\n```\ncfd.bat batch vakalar.csv [--parallel auto] [--force]        (name,source,+CLI sütunları; ; veya , ayırıcı)\ncfd.bat export <vaka> [--pdf] [--xlsx]  |  cfd.bat export --results\ncfd.bat sens --script geometries/x.py --base 30,20 [--delta 10] [--names a,b] [--objective dp] <fizik bayrakları>\n```\n\n## Ağ bağımsızlığı (`run ... --mesh-study`)\nAynı ayarlarla kaba/orta/ince (taban hücre ölçeği 1.96/1.4/1.0) üç ağ çözülür; Celik (2008) GCI ile gözlenen\nmertebe p, Richardson ekstrapolasyonu ve GCI_ince [%] hesaplanır. `--metric delta_p_total_pa|cd|...` izlenen\nmetrik. Çıktı: `runs/<vaka>_mesh_study.html` + `.json`. GCI < %5 -> ağdan bağımsız kabul edilir.\n\n## validate — çözücü doğrulama paketi\n```\ncfd.bat validate --quick            (~3 dk: laminer boru, debi BC, basınç BC, ısı dengesi)\ncfd.bat validate                    (tam: + türbülanslı/pürüzlü boru, küre Cd, Mach 2 koni, lüle, silindir Re100,\n                                     dönen küre MRF/AMI, kavite Ra1e5, VOF hidrostatik, CHT küre)\ncfd.bat validate --cases sphere_cd,cone_mach2 [--force] [--cores 4]\n```\nHer vaka analitik/deneysel referansla kıyaslanır, sapma ve tolerans `runs/validation_report.html` (+ `.json`)\niçinde verilir. Ayrıntı: docs/04_VALIDATION.md.\n\n## opt — hibrit optimizasyon (varsayılan kalite: fast)\n```\ncfd.bat opt --script geometries/x.py --min a1[,a2] --max u1[,u2] --vel <m/s> [--evals 12] [--step auto]\n        [--flow ...] [--inlet-dir ...] [--outlet-dir ...] [--keep-mesh] [--name seri] [--parallel auto|N]\n```\n- `--parallel` (opt ve sweep): keşif (LHS) noktaları ve tarama setleri **aynı anda** çözülür.\n  `auto`: fast kalitede çekirdek başına bir vaka, medium/fine\'da 2 çekirdeklik vakalar; boş bellekle sınırlanır.\n  Vaka başına çekirdek = kullanılabilir çekirdek / eşzamanlı vaka (`--cores N` ezer). `1`: eski sıralı davranış.\n  Yerel arama (Powell/Brent) doğası gereği sıralıdır ve tüm çekirdekleri kullanır.\n  Paralel çıktıda her satırın başında vaka etiketi bulunur: `[e003]   [MESH] ...`.\n- Hedef: iç akış `delta_p_total_pa`, dış akış `cd` -> minimize. `--objective q:max | t_out:target=320 |\n  share:outlet_1:target=50` (target = ters tasarım). `--objectives "dp:min,q:max"` -> LHS + Pareto cephesi + diz\n  noktası (`runs/<seri>_pareto.html`).\n- Aşama 1: Latin Hypercube (bütçenin yarısı, evals >= 6). Aşama 2: en iyi noktadan yerel arama\n  (1 parametre: bounded Brent, 2-4 parametre: Powell, sınırlı).\n- Kuantizasyon: aday değerler `--step` adımına yuvarlanır (auto: aralık %1, en az 0.05) -> tekrarlar 0 sn.\n- Plato: yerel aşamada son 4 geçerli değerlendirmede iyileşme < %0.5 ise erken biter.\n- Geçersiz CAD / ağ / çözücü hatası = FAILED + 1e12 ceza; döngü çökmez.\n- Çıktılar: `runs/<seri>_report.html` (geçmiş), `runs/<seri>_comparison.html` (en iyi 6), `runs/<seri>_eNNN/`.\n\n## sweep — parametre taraması\n```\ncfd.bat sweep --script geometries/x.py --values "10,20,30" --vel 2        (tek parametre)\ncfd.bat sweep --script geometries/x.py --values "10,5;20,10" --vel 2      (çoklu: ; ile ayrılır)\n```\nTüm setler `--parallel auto` ile eşzamanlı çözülür (`--parallel 1`: sıralı).\n\n## compare — kıyaslama (ağ silinmis olsa bile summary.json\'dan)\n`cfd.bat compare vaka_a vaka_b [vaka_c ...]` -> `runs/comparison_report.html`\n\n## export3d — etkileşimli 3B HTML (çevrimdışı, paylaşılabilir)\n```\ncfd.bat export3d <vaka>                 -> runs/<vaka>/view3d_U.html ve view3d_p.html\ncfd.bat export3d <vaka> --field p --out sunum.html\ncfd.bat export3d runs/_ui/onizleme.npz  -> geometri önizleme HTML\n```\n\n## clean — disk\n`cfd.bat clean [--days 7] [--temp-only] [--purge-failed]`  (report.html ve summary.json\'a dokunmaz)\n\n## Kalite secimi\n| kalite | kullanım | tipik hücre | katman | süre (4 çekirdek) |\n|--------|----------|-------------|--------|-------------------|\n| fast   | opt/sweep, eskiz | ~10k-60k | yok | 10-30 sn |\n| medium | run varsayılanı  | ~60k-150k | yok | 1-2 dk |\n| fine   | son doğrulama    | ~150k-350k | 3 katman (kötüyse otomatik kaldırılır) | 3-8 dk |\n',
    'docs/03_REPORT_READER.md': '# 03 — REPORT READER (sonuç yorumlama)\n\n## results.csv sütunları\n`timestamp, run_hash, case_name, flow_type, param_value, fluid, quality, turb_model, velocity_ms,\ndelta_p_total_pa, delta_p_static_pa, cd, fd_n, u_max_ms, flow_lpm, mass_err_pct, reynolds, y_plus_avg,\noutlet_splits, mesh_cells, warnings, status, model, bc, mass_flow_kgs, t_out_k, heat_w, mach_max, strouhal,\ncl_rms, torque_nm, shaft_power_w, confidence`\n- `delta_p_total_pa`: ANA METRIK. Kütle ağırlıklı toplam basınç kaybı (giriş P0 - çıkış P0). Daima >= 0 olmalı.\n- `delta_p_static_pa`: yardımcı. Difüzörde negatif olabilir (basınç geri kazanımı) — bu kayıp değildir.\n- `outlet_splits`: `outlet_1:49.8%;outlet_2:50.2%` — toplam debideki paylar. Çıkışlar varsayılan olarak aynı ortam basıncına (p=0) açılır (`--outlet-p` ile değişir).\n- `cd`, `fd_n`: dış akış sürükleme katsayısı ve kuvveti (Aref = akışa dik izdüşüm alanı).\n- `warnings`: sağlık uyarı kodları; `status`: OK | FAILED.\n- `model`: incompressible | compressible | highmach; `bc`: velocity (hız/Mach) | flow_rate | pressure.\n- `mass_flow_kgs`, `t_out_k`, `heat_w`: kütle debisi, kütle ağırlıklı çıkış sıcaklığı, duvar ısısı (+ akışkana).\n- `mach_max`: alandaki en büyük Mach. `strouhal`, `cl_rms`: zamana bağlı dış akışta girdap kopması.\n- `torque_nm`, `shaft_power_w`: MRF dönen duvarın eksen etrafındaki torku ve mil gücü (-T·ω; pozitif = milden\n  akışkana verilen güç / pompa-fan, negatif = akışkan rotoru döndürür / türbin).\n- Sıkıştırılabilirde tüm basınçlar gösterge (p - p_op) Pa\'dır; debi (`flow_lpm`) çıkış koşullarında hacimseldir.\n- Zamana bağlı koşumda değerler son yarının zaman ortalamasıdır (highmach: son %10).\n- `confidence`: 0-100 güven puanı (uyarı, ağ kalitesi, doğrulama, GCI cezaları; Yüksek >= 75, Orta >= 50).\n- summary.json ek metrikleri: kapalı hacim `nusselt`, `nusselt_cold`, `wall_heat_w`, `wall_p_avg_pa`; CHT\n  `solid_t_max_k`, `solid_t_avg_k`, `solid_surface_t_k`, `heat_interface_w`, `nusselt_body`, `h_body_w_m2k`;\n  VOF `liquid_volume_m3`, `liquid_volume_change_pct`; su `p_min_abs_pa`, `p_vapor_pa`, `cavitation_sigma`;\n  fan eğrisinde çalışma noktası = (`flow_lpm`, `delta_p_total_pa`); `advice` ([TAVSİYE] satırları).\n\n## Sağlık uyarıları\n| kod | anlamı | ne yapmalı |\n|-----|--------|------------|\n| CONVERGENCE | son 50 iterde hedef > %1 oynuyor veya artık > 1e-3 | `--iter` artır; kaliteyi değiştir |\n| MASS_BALANCE | giriş/çıkış debi farkı > %1 | yakınsama yetersiz veya ağ sorunlu; fine dene |\n| MACH | sıkıştırılamazda max hız > 100 m/s; compressible\'da max Ma > 0.8 | `--model compressible` / `--model highmach` |\n| BACKFLOW | bir çıkışta > %0.5 ters akış | çıkış kanalini uzat (en az 3-5 çap) |\n| YPLUS | y+ 5-30 (tampon) veya > 300; kEpsilon için < 30 | fine (katman) dene; göreli kıyasta tolere edilebilir |\n| STEADY_STATE | zamana bağlıda son %20 sürede metrik hâlâ kayıyor | `--end-time` artır |\n| END_TIME | zaman aşımı, bitiş zamanına ulaşılmadı (sonuç kısmi) | `--timeout` artır, `--quality fast` |\n| ENERGY_BALANCE | duvar ısısı ile ṁ·cp·ΔT farkı > %5 | yakınsama yetersiz; `--iter` artır |\n| LAMINAR_RE | `--turb laminar` ama iç akış Re > 2300 | `--turb kOmegaSST` |\n| CAVITATION | su: p_min mutlak < buhar basıncı (veya pay < 0.2 p_op) | `--p-op` artır, köşeleri yumuşat, hızı düşür |\n| CHT_BALANCE | arayüz ısısı katı kaynağından > %5 farklı | `--iter` artır / `--resume` |\n\nBilgi notları: `MODEL_AUTO` (auto modelin seçimi ve gerekçesi), `QUASI_2D` (açıklık ekseni ve kalınlığı),\n`ROTOR_NO_WALL` (dönen bölgede duvar yok, tork yok).\nEk bilgi kodları: `MESH_RESOLUTION` (hedef çözünürlük tutmadi), `FAST_QUALITY` (Cd göreli), `LAYERS_DROPPED`\n(katmanlı ağ kötü, katmansız kullanıldı), `MPI_FALLBACK` (tek çekirdeğe düşüldü), `MESH_MPI_FALLBACK` (paralel ağ başarısız, seri ağ kullanıldı;\nsonuç geçerli), `SIMPLIFY_SKIPPED` (STL girdisi sadeleştirilemez), `POTENTIAL_SKIPPED`.\n`[INFO] FLUID_EXTRACTED`: cidarlı parçadan iç hacim çıkarıldı (hacimler yazılır; hata değildir).\n  Dikkat: akışkanın kendisi halka biçimliyse (eş eksenli boru arası) uçlar delikli göründüğü için iç boşluk\n  akışkan sanılabilir; hacim değerleri beklenenle uyuşmuyorsa `--extract-fluid off` ile tekrar koşun.\n`[INFO] SIMPLIFIED`: diş/radyus/pah/delik sadeleştirildi; eşik, yüzey sayısı ve hacim değişimi yazılır. Hacim\ndeğişimi dış dişte (+%10-20, diş boşlukları dolar) beklenir; küçük özelliklerde <%1 olmalı. Akışın o ayrıntıya\nduyarlı olduğu düşünülüyorsa (ör. sızdırmazlık boşluğu) `--simplify off` ile tekrar koşup kıyaslayın.\n\n## ERROR_DIGEST (5 satır)\n```\nSTAGE     : PREFLIGHT | CAD | MESH | SOLVER | REPORT | LOCK\nCASE      : vaka adı\nREASON    : KOD: açıklama\nLAST_LINES: en kritik 3 log satırı\nFIX_HINT  : önerilen çözüm\n```\n| KOD | neden | çözüm |\n|-----|-------|-------|\n| UNIT_SANITY_CHECK | ölçek sonrası boy < 1 mm veya > 50 m | FIX_HINT\'teki `--scale` değerini kullan |\n| NOT_WATERTIGHT / NOT_SOLID | kapalı katı değil | CAD\'de boşlukları kapat, katı olarak dışa aktar |\n| PORT_NOT_FOUND | verilen yönde düzlemsel ağız yok | FIX_HINT\'teki yön listesinden sec |\n| INLET_DIR_FAIL / LOCATION_FAIL | hacim içi nokta bulunamadı | cidarlı parçaysa `--extract-fluid on`; yoksa STEP\'in akışkan hacmi olduğunu kontrol et |\n| NO_OPENING / NO_CAVITY / EXTRACT_FAIL | `--extract-fluid on` ağız/boşluk bulamadı | ağızlar düz ve delikli olmalı; olmuyorsa iç hacmi CAD\'de çıkar |\n| MESH_LEAK | ağ dışarı taştı | geometri sızdırıyor; CAD\'i onar |\n| PATCH_MISSING | ağız ağda kayboldu | `--quality fine` veya ağzı büyüt |\n| BAD_MESH | checkMesh başarısız | geometriyi sadeleştir |\n| DIVERGED | NaN / FPE / süreklilik patlaması | hızı düşür, çıkış kanalini uzat, fine dene |\n| TIMEOUT | sert süre sınırı | `--timeout` artır veya `--quality fast` |\n| BUSY | başka analiz çalışıyor | bekle, `--wait 600` ya da arayüzden durdur |\n| BAD_OPTION | çelişen / eksik seçenek (ör. iki sınır koşulu, dış akışta --dp, highmach + --rpm) | REASON satırına göre düzelt |\n| ROTOR_EMPTY | MRF silindiri hiç hücre içermiyor | `--rot-origin/--rot-radius` kontrol et |\n| NO_OPENFOAM | Docker dışında çalıştırıldı | `cfd.bat` kullan |\n\n## Yorum şablonu (AI cevabı)\n"<vaka>: dP_total = X Pa (Re = Y, Z hücre). Sağlık: <uyarı yok | uyarılar>. Karşılaştırma: <en iyi tasarım>.\nÖneri: <tek cümle>."\n',
    'docs/04_VALIDATION.md': "# 04 — VALIDATION (çözücü doğrulama paketi)\n\n`cfd.bat validate [--quick] [--cases a,b] [--force] [--cores N]` -> `runs/validation_report.html` + `.json`.\nDoğrulama geometrileri ilk çalıştırmada `geometries/_validation/` altına üretilir (build123d alt süreci).\nHer satır: CFD değeri, referans, sapma % ve tolerans; |sapma| <= tolerans -> PASS.\n\n## Vakalar\n| vaka | paket | kurulum | referans | tolerans |\n|------|-------|---------|----------|----------|\n| pipe_laminar | hızlı | D10 L200 boru, hava 0.75 m/s (Re 500), laminer | Shah (1978) gelişen laminer akış ΔP | %10 |\n| bc_flow_rate | hızlı | aynı boru, `--flow-rate 2.5lpm --outlet-p 50` | verilen debi ve çıkış basıncı | %1 / %0.5 |\n| bc_pressure | hızlı | aynı boru, `--dp` (Shah ΔP + ½ρU²) | P0 tam tutmalı; debi ΔP(U) denkleminin kökü | %0.5 / %10 |\n| heat_balance | hızlı | compressible hava 2 m/s, `--wall-q 500` | q·A, ṁ·cp·ΔT (1. yasa), ṁ = p/(RT)·U·A | %2 |\n| pipe_turbulent | tam | D20 L800 boru 15 m/s (Re 20000), kOmegaSST | Colebrook (pürüzsüz), tam gelişmiş | %15 |\n| sphere_cd | tam | D50 küre, Re 100, laminer dış akış | Schiller-Naumann Cd = 1.09 (deneyle uyumlu) | %10 |\n| cone_mach2 | tam | 15° yarı açılı koni, Mach 2, highmach, inviscid | Taylor-Maccoll ODE (şok 33.9°, yüzey Ma 1.71) | %5 |\n| cylinder_re100 | tam | D10 silindir Re 100, quasi-2D, transient, laminer | Williamson (1989) St = 0.165; Henderson (1995) Cd = 1.33 | %10 / %15 |\n| rotating_sphere | tam | D50 küre, ν = 1e-3, z ekseni etrafında MRF ile döner (Re_dönme 0.1) | Stokes torku T = 8πμR³Ω | %8 |\n| porous_plug | hızlı | laminer boru + Darcy-Forchheimer tapa (`--porous`) | Shah ΔP + d·μ·U·L + f·½ρU²·L | %10 |\n| fan_curve | hızlı | laminer boru, `--fan-curve` | fan eğrisi ile boru direnci kesişimi (çalışma noktası) | %5 |\n| inlet_ramp | hızlı | `--inlet-table rampa:0.1`, transient | rampa ortasında yarım, sonra tam debi | %1 |\n| pipe_rough | tam | D20 boru 15 m/s, ks = 0.2 mm, kEpsilon | Colebrook (pürüzlü) | %15 |\n| nozzle_ma2 | tam | Ae/At = 2 yakınsak-ıraksak lüle, highmach, inviscid | izantropik çıkış Ma 2.2 ve kısılmış debi | %5 |\n| cavity_ra1e5 | tam | 50 mm kübik kavite, `--flow closed`, Ra 1e5, laminer | Tric (2000) Nu = 4.337; Nu_soğuk = Nu_sıcak | %10 / %3 |\n| vof_hydrostatic | tam | 50 mm kutu, alt yarı su, `--vof`, 0.2 s | ΔP_alt-üst = g(ρ_su h + ρ_hava (L-h)); sıvı hacmi sabit | %2 / %0.5 |\n| rotating_sphere_ami | tam | dönen küre, `--rot-mode ami` (kayan ağ), transient | Stokes torku | %8 |\n| cht_sphere | tam | D50 alüminyum küre, 0.25 W iç ısı, Re 100 hava, `--solid` | arayüz ısısı = kaynak; Whitaker (1972) Nu | %3 / %15 |\n\n## Son koşum (medium kalite, 4 çekirdek, tümü PASS)\n| ölçüt | sapma |\n|-------|-------|\n| laminer boru ΔP / debi BC / çıkış p / P0 / dP debisi | +4.56% / 0.00% / 0.00% / +0.01% / -1.70% |\n| ısı q·A / enerji dengesi / ideal gaz ṁ | -0.44% / -0.12% / -0.46% |\n| türbülanslı boru ΔP / küre Cd (Re 100) | -3.70% / -0.10% |\n| Mach 2 koni p_c/p∞ | +0.51% |\n| silindir Re 100 St / Cd | +1.82% / +10.2% (yarı-2B tünel blokajı) |\n| dönen küre torku (MRF) | -3.37% |\n| gözenekli tapa / fan çalışma noktası / rampa giriş | +3.54% / -0.58% / 0.00% |\n| pürüzlü boru (kEpsilon) / lüle çıkış Ma, debi | -8.60% / -1.74%, -0.79% |\n| kavite Nu / enerji dengesi | -0.46% / +0.03% |\n| VOF hidrostatik ΔP / sıvı hacmi | -0.01% / 0.00% |\n| dönen küre torku (AMI kayan ağ) | -4.08% |\n| CHT arayüz ısısı / küre Nu (Whitaker) | 0.00% / +5.14% |\n\n## Yorum\n- Hızlı paket (~3 dk) sınır koşullarının ve enerji denkleminin doğru kurulduğunu kanıtlar; her kurulumdan sonra\n  (Docker imajı güncellemesi, yeni bilgisayar) çalıştırın.\n- Tam paket (~45 dk, 4 çekirdek) türbülans modeli, dış akış, şok yakalama, zamana bağlı ve MRF zincirini\n  test eder. Not: alt-kritik küre (Re ~1e4-1e5) RANS ile ölçülmez; tam türbülanslı modeller ayrılmayı geciktirir\n  ve Cd'yi ~yarı tahmin eder (kOmegaSST, Re 33000: 0.22 / deney 0.47). Bu rejimde Cd için deney/LES kullanın.\n- FAIL durumunda: önce aynı vakayı `--force` ile tekrar koşun; sürüyorsa ağ bağımsızlığına bakın\n  (`run ... --mesh-study`). Sapma ağ inceldikçe azalıyorsa kalite yetersizdir, araç hatası değildir.\n- Kendi probleminiz için güven aralığı: doğrulanmış vakaya en yakın fizik + `--mesh-study` GCI değeri.\n\n## Kapsam dışı (bilinçli)\nYanma, radyasyon, faz değişimli kavitasyon (yalnızca gösterge), CHT'de katı-katı temas ve iç akış katı bölgeleri,\nLES/DES. Bu durumlarda sonuçlar yalnızca eğilim gösterir.\n",
}

# ----------------------------------------------------------------------------- ek fonksiyon nesneleri
# Donen bolge torku: forces FO (moment = tork [N m], CofR = donme merkezi)
TEMPLATES["snippets/forces_rotor.tmpl"] = """    forces_rotor
    {
        type            forces;
        libs            (forces);
        writeControl    timeStep;
        writeInterval   1;
        log             false;
        patches         ({{ROTOR_PATCH}});
{{FORCE_RHO}}
        pRef            {{P_REF}};
        CofR            {{COFR}};
    }
"""

# Duvar isi akisi [W] (sikistirilabilir / isil analiz)
TEMPLATES["snippets/wallheat.tmpl"] = """    wallHeatFlux
    {
        type            wallHeatFlux;
        libs            (fieldFunctionObjects);
        patches         ("(wall|body).*");
        executeControl  timeStep;
        writeControl    writeTime;      // timeStep her adımda alan klasörü yazar
        log             false;
    }
"""

# Mach sayisi alani (Ma) + canli max(Ma)
TEMPLATES["snippets/pmin.tmpl"] = """    pMinMax
    {
        type            fieldMinMax;
        libs            (fieldFunctionObjects);
        mode            component;
        location        no;
        fields          (p);
        executeControl  timeStep;
        writeControl    timeStep;
        log             false;
    }
"""

TEMPLATES["snippets/mach.tmpl"] = """    MachNo
    {
        type            MachNo;
        libs            (fieldFunctionObjects);
        executeControl  timeStep;
        writeControl    writeTime;
        log             false;
    }
    minMaxMa
    {
        type            fieldMinMax;
        libs            (fieldFunctionObjects);
        mode            magnitude;
        fields          (Ma);
        writeControl    timeStep;
        log             true;
    }
"""

# Zamana bagli: ikinci yari zaman ortalamasi (UMean, pMean, ...)
TEMPLATES["snippets/fieldaverage.tmpl"] = """    fieldAverage
    {
        type            fieldAverage;
        libs            (fieldFunctionObjects);
        timeStart       {{AVG_START}};
        writeControl    writeTime;
        fields
        (
{{AVG_FIELDS}}
        );
    }
"""

# ----------------------------------------------------------------------------- sikistirilabilir ortak dosyalar
# variants/<grup>/ dosyalari temel klasorun uzerine kopyalanir (core/cfd.py: solver_profile)
TEMPLATES["extras/system/createBafflesDict"] = foam_header("dictionary", "createBafflesDict", "system") + """// Kayan ağ (AMI): snappy 'rotor' faceZone -> AMI1 / AMI2 cyclicAMI çifti
internalFacesOnly true;

baffles
{
    rotor
    {
        type            faceZone;
        zoneName        rotor;
        patches
        {
            master
            {
                name            AMI1;
                type            cyclicAMI;
                matchTolerance  0.0001;
                neighbourPatch  AMI2;
                transform       noOrdering;
            }
            slave
            {
                name            AMI2;
                type            cyclicAMI;
                matchTolerance  0.0001;
                neighbourPatch  AMI1;
                transform       noOrdering;
            }
        }
    }
}
""" + END

TEMPLATES["extras/constant/dynamicMeshDict"] = foam_header("dictionary", "dynamicMeshDict", "constant") + """// Kayan ağ (AMI): 'rotor' hücre bölgesi katı cisim olarak döner
dynamicFvMesh   dynamicMotionSolverFvMesh;
motionSolverLibs (fvMotionSolvers);
motionSolver    solidBody;

cellZone        rotor;
solidBodyMotionFunction rotatingMotion;
origin          {{ROT_ORIGIN}};
axis            {{ROT_AXIS}};
omega           {{ROT_OMEGA}};
""" + END

TEMPLATES["variants/compressible/0.orig/T"] = foam_header("volScalarField", "T", "0") + """dimensions      [0 0 0 1 0 0 0];

internalField   uniform {{T_INIT}};

boundaryField
{
    "inlet.*"
    {
{{T_INLET_BC}}
    }
    "outlet.*"
    {
        type            inletOutlet;
        inletValue      uniform {{T_IN}};
        value           uniform {{T_INIT}};
    }
    "(wall|body).*"
    {
{{T_WALL_BC}}
    }
    "(tunnel|background).*"
    {
        type            slip;
    }
{{T_PATCH_BC}}
}
""" + END

TEMPLATES["variants/compressible/0.orig/alphat"] = foam_header("volScalarField", "alphat", "0") + """dimensions      [1 -1 -1 0 0 0 0];

internalField   uniform 0;

boundaryField
{
    "(inlet|outlet).*"
    {
        type            calculated;
        value           uniform 0;
    }
    "(wall|body).*"
    {
{{ALPHAT_WALL}}
    }
    "(tunnel|background).*"
    {
        type            calculated;
        value           uniform 0;
    }
}
""" + END

TEMPLATES["variants/compressible/constant/thermophysicalProperties"] = foam_header(
    "dictionary", "thermophysicalProperties", "constant") + """// Gaz/sivi: {{GAS_LABEL}}
thermoType
{
    type            {{THERMO_TYPE}};
    mixture         pureMixture;
    transport       const;
    thermo          hConst;
    equationOfState {{EOS}};
    specie          specie;
    energy          {{ENERGY}};
}

mixture
{
    specie
    {
        molWeight       {{MOL_WEIGHT}};
    }
{{EOS_DICT}}
    thermodynamics
    {
        Cp              {{CP}};
        Hf              0;
    }
    transport
    {
        mu              {{MU}};
        Pr              {{PR}};
    }
}
""" + END

# ----------------------------------------------------------------------------- rhoSimpleFoam (sikistirilabilir, kararli)
TEMPLATES["variants/rhoSimpleFoam/system/fvSchemes"] = foam_header("dictionary", "fvSchemes", "system") + """ddtSchemes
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
    energy          bounded Gauss linearUpwind limited;
    div(phi,h)      $energy;
    div(phi,e)      $energy;
    div(phi,K)      $energy;
    div(phi,Ekp)    $energy;
    div(phi,k)      bounded Gauss upwind;
    div(phi,omega)  bounded Gauss upwind;
    div(phi,epsilon) bounded Gauss upwind;
    div(phid,p)     Gauss upwind;
    div((phi|interpolate(rho)),p) bounded Gauss upwind;
    div(((rho*nuEff)*dev2(T(grad(U))))) Gauss linear;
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

TEMPLATES["variants/rhoSimpleFoam/system/fvSolution"] = foam_header("dictionary", "fvSolution", "system") + """solvers
{
    p
    {
        solver          GAMG;
        smoother        GaussSeidel;
        tolerance       1e-8;
        relTol          0.05;
    }

    "(U|h|e|k|omega|epsilon)"
    {
        solver          smoothSolver;
        smoother        symGaussSeidel;
        tolerance       1e-9;
        relTol          0.1;
    }
}

SIMPLE
{
    nNonOrthogonalCorrectors 1;
    pMinFactor      0.1;
    pMaxFactor      2;
    transonic       no;
    consistent      no;

    residualControl
    {
        p               {{RESIDUAL_P}};
        U               {{RESIDUAL_U}};
        "(h|e)"         {{RESIDUAL_U}};
        "(k|omega|epsilon)" {{RESIDUAL_U}};
    }
}

relaxationFactors
{
    fields
    {
        p               0.3;
        rho             0.05;
    }
    equations
    {
        U               0.7;
        "(h|e)"         0.7;
        "(k|omega|epsilon)" 0.5;
    }
}
""" + END

# ----------------------------------------------------------------------------- rhoPimpleFoam (sikistirilabilir, zamana bagli)
TEMPLATES["variants/rhoPimpleFoam/system/fvSchemes"] = foam_header("dictionary", "fvSchemes", "system") + """ddtSchemes
{
    default         {{DDT_SCHEME}};
}

gradSchemes
{
    default         Gauss linear;
    limited         cellLimited Gauss linear 1;
    grad(U)         $limited;
    grad(h)         $limited;
    grad(e)         $limited;
    grad(k)         $limited;
    grad(omega)     $limited;
    grad(epsilon)   $limited;
}

divSchemes
{
    default         none;
    div(phi,U)      Gauss linearUpwind limited;
    energy          Gauss linearUpwind limited;
    div(phi,h)      $energy;
    div(phi,e)      $energy;
    div(phi,K)      $energy;
    div(phi,Ekp)    $energy;
    turbulence      Gauss upwind;
    div(phi,k)      $turbulence;
    div(phi,omega)  $turbulence;
    div(phi,epsilon) $turbulence;
    div(phiv,p)     Gauss upwind;
    div((phi|interpolate(rho)),p) Gauss upwind;
    div(((rho*nuEff)*dev2(T(grad(U))))) Gauss linear;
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

# ----------------------------------------------------------------------------- çok fazlı VOF (interFoam)
TEMPLATES["variants/interFoam/constant/g"] = foam_header("uniformDimensionedVectorField", "g", "constant") + """dimensions      [0 1 -2 0 0 0 0];
value           {{GRAVITY}};
""" + END

TEMPLATES["variants/interFoam/constant/transportProperties"] = foam_header("dictionary", "transportProperties", "constant") + """// İki fazlı VOF: sıvı (alpha.water = 1) + gaz
phases          (water air);

water
{
    transportModel  Newtonian;
    nu              {{VOF_NU_L}};
    rho             {{VOF_RHO_L}};
}

air
{
    transportModel  Newtonian;
    nu              {{VOF_NU_G}};
    rho             {{VOF_RHO_G}};
}

sigma           {{VOF_SIGMA}};
""" + END

TEMPLATES["variants/interFoam/0.orig/alpha.water"] = foam_header("volScalarField", "alpha.water", "0") + """dimensions      [0 0 0 0 0 0 0];

internalField   uniform 0;

boundaryField
{
    "inlet.*"
    {
        type            fixedValue;
        value           uniform {{VOF_ALPHA_IN}};
    }
    "outlet.*"
    {
        type            inletOutlet;
        inletValue      uniform 0;
        value           uniform 0;
    }
    "(wall|body|tunnel|background).*"
    {
        type            zeroGradient;
    }
}
""" + END

TEMPLATES["variants/interFoam/0.orig/p"] = foam_header("volScalarField", "p", "0") + """// VOF: p = p_rgh + rho g h [Pa, gösterge]
dimensions      [1 -1 -2 0 0 0 0];

internalField   uniform 0;

boundaryField
{
    "(inlet|outlet|wall|body|tunnel|background).*"
    {
        type            calculated;
        value           uniform 0;
    }
}
""" + END

TEMPLATES["variants/interFoam/0.orig/p_rgh"] = foam_header("volScalarField", "p_rgh", "0") + """dimensions      [1 -1 -2 0 0 0 0];

internalField   uniform 0;

boundaryField
{
    "inlet.*"
    {
        type            fixedFluxPressure;
        value           uniform 0;
    }
    "outlet.*"
    {
        type            totalPressure;
        p0              uniform {{VOF_P_OUT}};
        value           uniform {{VOF_P_OUT}};
    }
    "(wall|body|tunnel|background).*"
    {
        type            fixedFluxPressure;
        value           uniform 0;
    }
}
""" + END

TEMPLATES["variants/interFoam/system/setFieldsDict"] = foam_header("dictionary", "setFieldsDict", "system") + """defaultFieldValues
(
    volScalarFieldValue alpha.water 0
);

regions
(
    boxToCell
    {
        box {{VOF_MIN}} {{VOF_MAX}};
        fieldValues
        (
            volScalarFieldValue alpha.water 1
        );
    }
);
""" + END

TEMPLATES["variants/interFoam/system/fvSchemes"] = foam_header("dictionary", "fvSchemes", "system") + """ddtSchemes
{
    default         Euler;
}

gradSchemes
{
    default         Gauss linear;
}

divSchemes
{
    div(rhoPhi,U)   Gauss linearUpwind grad(U);
    div(phi,alpha)  Gauss vanLeer;
    div(phirb,alpha) Gauss linear;
    div(phi,k)      Gauss upwind;
    div(phi,omega)  Gauss upwind;
    div(phi,epsilon) Gauss upwind;
    div(((rho*nuEff)*dev2(T(grad(U))))) Gauss linear;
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

TEMPLATES["variants/interFoam/system/fvSolution"] = foam_header("dictionary", "fvSolution", "system") + """solvers
{
    "alpha.water.*"
    {
        nAlphaCorr      2;
        nAlphaSubCycles 1;
        cAlpha          1;
        MULESCorr       yes;
        nLimiterIter    3;
        solver          smoothSolver;
        smoother        symGaussSeidel;
        tolerance       1e-8;
        relTol          0;
    }

    "pcorr.*"
    {
        solver          PCG;
        preconditioner  DIC;
        tolerance       1e-5;
        relTol          0;
    }

    p_rgh
    {
        solver          PCG;
        preconditioner  DIC;
        tolerance       1e-7;
        relTol          0.05;
    }

    p_rghFinal
    {
        $p_rgh;
        relTol          0;
    }

    "(U|k|omega|epsilon).*"
    {
        solver          smoothSolver;
        smoother        symGaussSeidel;
        tolerance       1e-8;
        relTol          0;
    }
}

PIMPLE
{
    momentumPredictor no;
    nOuterCorrectors 1;
    nCorrectors     3;
    nNonOrthogonalCorrectors 0;
    pRefPoint       {{PREF_POINT}};
    pRefValue       0;
}

relaxationFactors
{
    equations
    {
        ".*"            1;
    }
}
""" + END

TEMPLATES["snippets/vof.tmpl"] = """    liquidVolume
    {
        type            volFieldValue;
        libs            (fieldFunctionObjects);
        fields          (alpha.water);
        operation       volIntegrate;
        regionType      all;
        writeFields     false;
        executeControl  timeStep;
        writeControl    timeStep;
        log             false;
    }
"""

TEMPLATES["snippets/wallp.tmpl"] = """    pwall_{{PATCH}}
    {
        type            surfaceFieldValue;
        libs            (fieldFunctionObjects);
        fields          (p);
        operation       areaAverage;
        regionType      patch;
        name            {{PATCH}};
        writeFields     false;
        executeControl  timeStep;
        writeControl    timeStep;
        log             false;
    }
"""

# ----------------------------------------------------------------------------- kaldırma kuvveti (buoyant*)
TEMPLATES["variants/buoyant/constant/g"] = foam_header("uniformDimensionedVectorField", "g", "constant") + """dimensions      [0 1 -2 0 0 0 0];
value           {{GRAVITY}};
""" + END

TEMPLATES["variants/buoyant/0.orig/p"] = foam_header("volScalarField", "p", "0") + """// Kaldırma kuvvetli çözücü: p = p_rgh + rho g h (hesaplanan, mutlak [Pa])
dimensions      [1 -1 -2 0 0 0 0];

internalField   uniform {{P_INIT}};

boundaryField
{
    "(inlet|outlet|wall|body|tunnel|background).*"
    {
        type            calculated;
        value           uniform {{P_INIT}};
    }
}
""" + END

TEMPLATES["variants/buoyant/0.orig/p_rgh"] = foam_header("volScalarField", "p_rgh", "0") + """dimensions      [1 -1 -2 0 0 0 0];

internalField   uniform {{P_INIT}};

boundaryField
{
    "inlet.*"
    {
{{PRGH_INLET_BC}}
    }
    "outlet.*"
    {
{{PRGH_OUTLET_BC}}
    }
    "(wall|body|tunnel|background).*"
    {
        type            fixedFluxPressure;
        value           uniform {{P_INIT}};
    }
{{PRGH_PATCH_BC}}
}
""" + END

_BUOY_SCHEMES = """gradSchemes
{
    default         Gauss linear;
}

divSchemes
{
    default         none;
    div(phi,U)      bounded Gauss linearUpwind grad(U);
    div(phi,h)      bounded Gauss linearUpwind grad(h);
    div(phi,e)      bounded Gauss linearUpwind grad(e);
    div(phi,K)      bounded Gauss linear;
    div(phi,k)      bounded Gauss upwind;
    div(phi,omega)  bounded Gauss upwind;
    div(phi,epsilon) bounded Gauss upwind;
    div(((rho*nuEff)*dev2(T(grad(U))))) Gauss linear;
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
"""

TEMPLATES["variants/buoyantSimpleFoam/system/fvSchemes"] = foam_header("dictionary", "fvSchemes", "system") + """ddtSchemes
{
    default         steadyState;
}

""" + _BUOY_SCHEMES + END

TEMPLATES["variants/buoyantPimpleFoam/system/fvSchemes"] = foam_header("dictionary", "fvSchemes", "system") + """ddtSchemes
{
    default         {{DDT_SCHEME}};
}

""" + _BUOY_SCHEMES + END

TEMPLATES["variants/buoyantSimpleFoam/system/fvSolution"] = foam_header("dictionary", "fvSolution", "system") + """solvers
{
    p_rgh
    {
        // kapalı hacimde sistem tekil (referans noktası): GAMG + GaussSeidel, iterasyon sınırlı
        solver          GAMG;
        smoother        GaussSeidel;
        tolerance       1e-7;
        relTol          0.01;
        maxIter         200;
    }

    "(U|h|e|k|omega|epsilon)"
    {
        solver          PBiCGStab;
        preconditioner  DILU;
        tolerance       1e-9;
        relTol          0.1;
    }
}

SIMPLE
{
    momentumPredictor no;
    nNonOrthogonalCorrectors 0;
    pRefPoint       {{PREF_POINT}};
    pRefValue       {{P_OP}};

    residualControl
    {
        p_rgh           {{RESIDUAL_P}};
        U               {{RESIDUAL_U}};
        h               1e-6;
        "(k|omega|epsilon)" {{RESIDUAL_U}};
    }
}

relaxationFactors
{
    fields
    {
        rho             1.0;
        p_rgh           0.7;
    }
    equations
    {
        U               0.3;
        h               0.3;
        "(k|omega|epsilon)" 0.7;
    }
}
""" + END

TEMPLATES["variants/buoyantPimpleFoam/system/fvSolution"] = foam_header("dictionary", "fvSolution", "system") + """solvers
{
    "rho.*"
    {
        solver          PCG;
        preconditioner  DIC;
        tolerance       0;
        relTol          0;
    }

    p_rgh
    {
        solver          GAMG;
        smoother        GaussSeidel;
        tolerance       1e-7;
        relTol          0.01;
        maxIter         200;
    }

    p_rghFinal
    {
        $p_rgh;
        relTol          0;
    }

    "(U|h|e|k|omega|epsilon)"
    {
        solver          PBiCGStab;
        preconditioner  DILU;
        tolerance       1e-8;
        relTol          0.1;
    }

    "(U|h|e|k|omega|epsilon)Final"
    {
        $U;
        relTol          0;
    }
}

PIMPLE
{
    momentumPredictor yes;
    nOuterCorrectors {{N_OUTER}};
    nCorrectors     2;
    nNonOrthogonalCorrectors 1;
    pRefPoint       {{PREF_POINT}};
    pRefValue       {{P_OP}};
}

relaxationFactors
{
    equations
    {
        ".*"            1;
    }
}
""" + END

TEMPLATES["variants/rhoPimpleFoam/system/fvSolution"] = foam_header("dictionary", "fvSolution", "system") + """solvers
{
    "rho.*"
    {
        solver          diagonal;
    }

    p
    {
        solver          GAMG;
        smoother        GaussSeidel;
        tolerance       1e-7;
        relTol          0.01;
    }

    pFinal
    {
        $p;
        relTol          0;
    }

    "pcorr.*"
    {
        $p;
        tolerance       1e-3;
        relTol          0;
    }

    "(U|h|e|k|omega|epsilon)"
    {
        solver          smoothSolver;
        smoother        symGaussSeidel;
        tolerance       1e-8;
        relTol          0.1;
    }

    "(U|h|e|k|omega|epsilon)Final"
    {
        $U;
        relTol          0;
    }
}

PIMPLE
{
    nOuterCorrectors {{N_OUTER}};
    nCorrectors     2;
    nNonOrthogonalCorrectors 1;
    pMinFactor      0.1;
    pMaxFactor      2;
    transonic       no;
    correctPhi      yes;
    moveMeshOuterCorrectors no;
}

relaxationFactors
{
    equations
    {
        ".*"            1;
    }
}
""" + END

# ----------------------------------------------------------------------------- rhoCentralFoam (yuksek Mach, yogunluk tabanli)
TEMPLATES["variants/rhoCentralFoam/system/fvSchemes"] = foam_header("dictionary", "fvSchemes", "system") + """fluxScheme      Kurganov;

ddtSchemes
{
    default         Euler;
}

// snappy ağında köşe genişlemesi (Prandtl-Meyer) sınırsız gradyanla negatif T üretir: hücre sınırlı gradyan
gradSchemes
{
    default         cellLimited Gauss linear 1;
}

divSchemes
{
    default         none;
    div(tauMC)      Gauss linear;
    div(phi,k)      Gauss upwind;
    div(phi,omega)  Gauss upwind;
    div(phi,epsilon) Gauss upwind;
    div(((rho*nuEff)*dev2(T(grad(U))))) Gauss linear;
}

laplacianSchemes
{
    default         Gauss linear limited corrected 0.5;
}

interpolationSchemes
{
    default         linear;
    reconstruct(rho) vanLeer;
    reconstruct(U)  vanLeerV;
    reconstruct(T)  vanLeer;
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

TEMPLATES["variants/rhoCentralFoam/system/fvSolution"] = foam_header("dictionary", "fvSolution", "system") + """solvers
{
    "(rho|rhoU|rhoE)"
    {
        solver          diagonal;
    }

    U
    {
        solver          smoothSolver;
        smoother        GaussSeidel;
        nSweeps         2;
        tolerance       1e-09;
        relTol          0.01;
    }

    "(e|h|k|omega|epsilon)"
    {
        $U;
        tolerance       1e-10;
        relTol          0;
    }
}
""" + END

# ----------------------------------------------------------------------------- pimpleFoam (sikistirilamaz, zamana bagli)
TEMPLATES["variants/pimpleFoam/system/fvSchemes"] = foam_header("dictionary", "fvSchemes", "system") + """ddtSchemes
{
    default         {{DDT_SCHEME}};
}

gradSchemes
{
    default         Gauss linear;
    limited         cellLimited Gauss linear 1;
    grad(U)         $limited;
    grad(k)         $limited;
    grad(omega)     $limited;
    grad(epsilon)   $limited;
}

divSchemes
{
    default         none;
    div(phi,U)      Gauss linearUpwind grad(U);
    div(phi,k)      Gauss upwind;
    div(phi,omega)  Gauss upwind;
    div(phi,epsilon) Gauss upwind;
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

TEMPLATES["variants/pimpleFoam/system/fvSolution"] = foam_header("dictionary", "fvSolution", "system") + """solvers
{
    p
    {
        solver          GAMG;
        smoother        GaussSeidel;
        tolerance       1e-7;
        relTol          0.01;
    }

    pFinal
    {
        $p;
        relTol          0;
    }

    "pcorr.*"
    {
        $p;
        tolerance       1e-3;
        relTol          0;
    }

    "(U|k|omega|epsilon)"
    {
        solver          smoothSolver;
        smoother        symGaussSeidel;
        tolerance       1e-8;
        relTol          0.1;
    }

    "(U|k|omega|epsilon)Final"
    {
        $U;
        relTol          0;
    }
}

PIMPLE
{
    nOuterCorrectors {{N_OUTER}};
    nCorrectors     2;
    nNonOrthogonalCorrectors 1;
    correctPhi      yes;            // kayan ağ (AMI): ağ hareketinden sonra akı düzeltmesi
    moveMeshOuterCorrectors no;
}

relaxationFactors
{
    equations
    {
        ".*"            1;
    }
}
""" + END

# ----------------------------------------------------------------------------- donen bolge (MRF)
TEMPLATES["extras/constant/MRFProperties"] = foam_header("dictionary", "MRFProperties", "constant") + """// Donen referans cercevesi (MRF): silindirik bolge topoSet ile 'rotor' hucre bolgesi olarak uretilir.
// Bolge icindeki duvar yuzleri ({{ROTOR_PATCH}}) bolgeyle birlikte doner; disindakiler duragandir.
MRF1
{
    cellZone        rotor;
    active          yes;
    nonRotatingPatches ();
    origin          {{ROT_ORIGIN}};
    axis            {{ROT_AXIS}};
    omega           {{ROT_OMEGA}};
}
""" + END

TEMPLATES["extras/system/topoSetDict"] = foam_header("dictionary", "topoSetDict", "system") + """actions
(
{{TOPOSET_ACTIONS}}
);
""" + END

# Donen bolge: snappy'nin urettigi 'rotor' cellZone -> hucre kumesi; bolge icindeki duvar yuzleri -> rotorFaces
TEMPLATES["snippets/toposet_rotor.tmpl"] = """    {
        name    rotor;
        type    cellSet;
        action  new;
        source  {{ROT_CELL_SOURCE}};
{{ROT_CELL_ARGS}}
    }
    {
        name    rotor;
        type    cellZoneSet;
        action  new;
        source  setToCellZone;
        set     rotor;
    }
    {
        name    rotorFaces;
        type    faceSet;
        action  new;
        source  patchToFace;
        patch   "(wall|body).*";
    }
    {
        name    rotorFaces;
        type    faceSet;
        action  subset;
        source  cellToFace;
        set     rotor;
        option  all;
    }"""

# Gozenekli bolge: kutu icindeki hucreler -> cellZone 'porous'
TEMPLATES["snippets/toposet_porous.tmpl"] = """    {
        name    porous;
        type    cellSet;
        action  new;
        source  boxToCell;
        box     {{POR_MIN}} {{POR_MAX}};
    }
    {
        name    porous;
        type    cellZoneSet;
        action  new;
        source  setToCellZone;
        set     porous;
    }"""

TEMPLATES["extras/system/fvOptions"] = foam_header("dictionary", "fvOptions", "system") + """{{FV_OPTIONS}}
""" + END

# Darcy-Forchheimer: kaynak = -(mu d + rho |U| f / 2) U  (kinematik cozucude nu ve 1)
TEMPLATES["snippets/fvoptions_porous.tmpl"] = """porosity1
{
    type            explicitPorositySource;

    explicitPorositySourceCoeffs
    {
        selectionMode   cellZone;
        cellZone        porous;
        type            DarcyForchheimer;
        d               {{POR_D}};
        f               {{POR_F}};

        coordinateSystem
        {
            origin  (0 0 0);
            rotation
            {
                type    axes;
                e1      {{POR_E1}};
                e2      {{POR_E2}};
            }
        }
    }
}"""

TEMPLATES["extras/system/createPatchDict"] = foam_header("dictionary", "createPatchDict", "system") + """pointSync false;

patches
(
    {
        name            {{ROTOR_PATCH}};
        patchInfo
        {
            type        wall;
        }
        constructFrom   set;
        set             rotorFaces;
    }
);
""" + END

# ----------------------------------------------------------------------------- eşlenik ısı (CHT)
# Cisim snappy'de 'solid' hücre bölgesi olarak ağlanır, topoSet geri kalanı 'fluid' yapar, splitMeshRegions
# -cellZonesOnly iki bölgeye ayırır (arayüz: fluid_to_solid / solid_to_fluid, mappedWall). Akışkan sözlükleri
# kaldırma katmanından (buoyantSimpleFoam) gelir ve cfd.py tarafından <bölge>/ altına taşınır.
TEMPLATES["snippets/toposet_cht.tmpl"] = """    {
        name    fluidCells;
        type    cellSet;
        action  new;
        source  zoneToCell;
        zones   (solid);
    }
    {
        name    fluidCells;
        type    cellSet;
        action  invert;
    }
    {
        name    fluid;
        type    cellZoneSet;
        action  new;
        source  setToCellZone;
        set     fluidCells;
    }
"""

TEMPLATES["snippets/cht_interface_t.tmpl"] = """    fluid_to_solid
    {
        type            compressible::turbulentTemperatureCoupledBaffleMixed;
        Tnbr            T;
        kappaMethod     fluidThermo;
        value           $internalField;
    }
"""

TEMPLATES["snippets/cht_functions.tmpl"] = """    solidSurfaceT
    {
        type            surfaceFieldValue;
        libs            (fieldFunctionObjects);
        region          fluid;
        fields          (T);
        operation       areaAverage;
        regionType      patch;
        name            fluid_to_solid;
        writeFields     false;
        executeControl  timeStep;
        writeControl    timeStep;
        log             false;
    }
    solidTmax
    {
        type            volFieldValue;
        libs            (fieldFunctionObjects);
        region          solid;
        fields          (T);
        operation       max;
        regionType      all;
        writeFields     false;
        executeControl  timeStep;
        writeControl    timeStep;
        log             false;
    }
    solidTavg
    {
        type            volFieldValue;
        libs            (fieldFunctionObjects);
        region          solid;
        fields          (T);
        operation       volAverage;
        regionType      all;
        writeFields     false;
        executeControl  timeStep;
        writeControl    timeStep;
        log             false;
    }
"""

TEMPLATES["extras/cht/constant/regionProperties"] = foam_header("dictionary", "regionProperties", "constant") + """regions
(
    fluid   (fluid)
    solid   (solid)
);
""" + END

TEMPLATES["extras/cht/constant/solid/thermophysicalProperties"] = foam_header(
    "dictionary", "thermophysicalProperties", "constant/solid") + """// Katı: {{SOLID_LABEL}}
thermoType
{
    type            heSolidThermo;
    mixture         pureMixture;
    transport       constIso;
    thermo          hConst;
    equationOfState rhoConst;
    specie          specie;
    energy          sensibleEnthalpy;
}

mixture
{
    specie
    {
        molWeight       50;
    }
    transport
    {
        kappa           {{SOLID_K}};
    }
    thermodynamics
    {
        Hf              0;
        Cp              {{SOLID_CP}};
    }
    equationOfState
    {
        rho             {{SOLID_RHO}};
    }
}
""" + END

TEMPLATES["extras/cht/system/solid/fvSchemes"] = foam_header("dictionary", "fvSchemes", "system/solid") + """ddtSchemes
{
    default         steadyState;
}

gradSchemes
{
    default         Gauss linear;
}

divSchemes
{
    default         none;
}

laplacianSchemes
{
    default         Gauss linear limited corrected 0.33;
}

interpolationSchemes
{
    default         linear;
}

snGradSchemes
{
    default         limited corrected 0.33;
}
""" + END

TEMPLATES["extras/cht/system/solid/fvSolution"] = foam_header("dictionary", "fvSolution", "system/solid") + """solvers
{
    h
    {
        solver          PCG;
        preconditioner  DIC;
        tolerance       1e-9;
        relTol          0.05;
    }
}

SIMPLE
{
    nNonOrthogonalCorrectors 0;
}

relaxationFactors
{
    equations
    {
        h               1;
    }
}
""" + END

TEMPLATES["extras/cht/system/solid/fvOptions"] = foam_header("dictionary", "fvOptions", "system/solid") + """// Katıda üretilen toplam ısı [W] (mutlak, hacme yayılı)
heatSource
{
    type            scalarSemiImplicitSource;
    active          true;
    selectionMode   all;
    volumeMode      absolute;
    sources
    {
        h           ({{SOLID_Q}} 0);
    }
}
""" + END

TEMPLATES["extras/cht/system/fvSchemes"] = foam_header("dictionary", "fvSchemes", "system") + """// Bölge şemaları system/<bölge>/ altındadır.
ddtSchemes {}
gradSchemes {}
divSchemes {}
laplacianSchemes {}
interpolationSchemes {}
snGradSchemes {}
""" + END

TEMPLATES["extras/cht/system/fvSolution"] = foam_header("dictionary", "fvSolution", "system") + """// Bölge çözücü ayarları system/<bölge>/ altındadır.
""" + END

TEMPLATES["extras/cht/0.orig/solid/T"] = foam_header("volScalarField", "T", "0/solid") + """dimensions      [0 0 0 1 0 0 0];

internalField   uniform {{T_IN}};

boundaryField
{
    solid_to_fluid
    {
        type            compressible::turbulentTemperatureCoupledBaffleMixed;
        Tnbr            T;
        kappaMethod     solidThermo;
        value           $internalField;
    }
    ".*"
    {
        type            zeroGradient;
    }
}
""" + END

TEMPLATES["extras/cht/0.orig/solid/p"] = foam_header("volScalarField", "p", "0/solid") + """dimensions      [1 -1 -2 0 0 0 0];

internalField   uniform {{P_OP}};

boundaryField
{
    ".*"
    {
        type            calculated;
        value           $internalField;
    }
}
""" + END

# Kısıt yamaları (cyclicAMI, empty, symmetry ...) tüm alanlarda tipine göre otomatik: kayan ağ AMI1/AMI2 için gerekli.
for _k in list(TEMPLATES):
    if "/0.orig/" in f"/{_k}" and "boundaryField\n{\n" in TEMPLATES[_k]:
        TEMPLATES[_k] = TEMPLATES[_k].replace(
            "boundaryField\n{\n", 'boundaryField\n{\n    #includeEtc "caseDicts/setConstraintTypes"\n\n', 1)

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
    """Tüm şablonların dengeli parantez ve geçerli yer tutucu içerdiğini doğrular."""
    errors = 0
    for rel in TEMPLATES:
        path = TEMPLATE_DIR / rel
        if not path.exists():
            print(f"[FAIL] eksik: {rel}")
            errors += 1
            continue
        text = path.read_text(encoding="utf-8")
        if "\r" in text:
            print(f"[FAIL] CRLF içeriyor: {rel}")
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
        print(f"[OK] {len(TEMPLATES)} şablon doğrulandı.")
    return errors


# ----------------------------------------------------------------------------- geometriler
GEOMETRY_SCRIPT = r'''
import sys
from pathlib import Path
from build123d import Cylinder, Pos, Rot, Sphere, export_step

out = Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)

# 1) Düz boru (iç akış hacmi): D=20 mm, L=200 mm, +x boyunca. Giriş -x, çıkış +x.
pipe = Pos(100, 0, 0) * Rot(0, 90, 0) * Cylinder(radius=10, height=200)
export_step(pipe, str(out / "test_pipe_internal.step"))

# 2) T-manifold (iç akış hacmi): ana kol D=16 (x: 0..100), çapraz kol D=20 (y: -60..60).
#    Giriş -x, çıkışlar +y ve -y  ->  --inlet-dir -x --outlet-dir +y,-y
main = Pos(50, 0, 0) * Rot(0, 90, 0) * Cylinder(radius=8, height=100)
cross = Pos(100, 0, 0) * Rot(90, 0, 0) * Cylinder(radius=10, height=120)
manifold = main + cross
export_step(manifold, str(out / "test_manifold_2outlet.step"))

# 3) Cidarlı T-manifold (gerçek parça: metal gövde, içi boş). İç akış hacmi --extract-fluid ile
#    otomatik çıkarılır: ana kol iç D=16 / dış D=20, çapraz kol iç D=20 / dış D=24.
outer = Pos(50, 0, 0) * Rot(0, 90, 0) * Cylinder(radius=10, height=100) + \
    Pos(100, 0, 0) * Rot(90, 0, 0) * Cylinder(radius=12, height=120)
bore = Pos(50, 0, 0) * Rot(0, 90, 0) * Cylinder(radius=8, height=100) + \
    Pos(100, 0, 0) * Rot(90, 0, 0) * Cylinder(radius=10, height=120)
export_step(outer - bore, str(out / "test_manifold_hollow.step"))

# 4) Dış akış katısı: D=60 mm küre (Re~4e4 @ 10 m/s havada, Cd ~ 0.4-0.5 beklenir)
body = Sphere(radius=30)
export_step(body, str(out / "test_body_external.step"))

# 5-6) Dişli parçalar (--simplify testi). Dış profili trapez, helis boyunca süpürülür.
from build123d import Align, Helix, Plane, Polygon, sweep


def thread(r_minor, r_major, pitch, z0, length):
    h = Helix(pitch=pitch, height=length, radius=r_minor - 0.05, center=(0, 0, z0))
    d = r_major - r_minor + 0.05
    prof = Polygon((0, -0.42 * pitch), (d, -0.04 * pitch), (d, 0.04 * pitch), (0, 0.42 * pitch), align=None)
    return sweep(Plane(origin=h.position_at(0), x_dir=(1, 0, 0), z_dir=(0, 1, 0)) * prof, path=h, is_frenet=True)


base = (Align.CENTER, Align.CENTER, Align.MIN)
# 5) M10x1.5 cıvata (dış akış, z ekseni): gövde D8 + dış D10, bas D16x6.  --flow external --flow-dir +x
bolt = Cylinder(4, 30, align=base) + thread(4.0, 5.0, 1.5, 3.0, 24.0) + \
    Cylinder(8, 6, align=(Align.CENTER, Align.CENTER, Align.MAX))
export_step(bolt, str(out / "test_bolt_threaded.step"))
# 6) İki ucu iç dişli cidarlı boru (iç akış, z ekseni): dış D18, delik D12, uclarda 8 mm M14 iç dış.
#    --simplify auto dişleri doldurur, --extract-fluid auto iç hacmi çıkarır.
tp = Cylinder(9, 50, align=base) - Cylinder(6, 50, align=base)
tp = tp - thread(6.0, 7.0, 1.5, 0.5, 8.0) - thread(6.0, 7.0, 1.5, 41.0, 8.0)
export_step(tp, str(out / "test_pipe_threaded.step"))
print("OK")
'''


def build_test_geometries() -> bool:
    GEOM_DIR.mkdir(parents=True, exist_ok=True)
    try:
        res = subprocess.run([sys.executable, "-c", GEOMETRY_SCRIPT, str(GEOM_DIR)],
                             capture_output=True, text=True, timeout=120)
    except subprocess.TimeoutExpired:
        print("[WARN] Test geometrisi üretimi zaman aşımına uğradı (120 sn).")
        return False
    if res.returncode != 0 or "OK" not in res.stdout:
        tail = (res.stderr or res.stdout).strip().splitlines()[-3:]
        print("[WARN] Test geometrileri üretilemedi (build123d kurulu mu?):")
        for line in tail:
            print("       " + line)
        return False
    for name in ("test_pipe_internal.step", "test_manifold_2outlet.step", "test_manifold_hollow.step",
                 "test_body_external.step", "test_bolt_threaded.step", "test_pipe_threaded.step"):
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
    ap = argparse.ArgumentParser(description="CFD_ENGINE kurulum aracı")
    ap.add_argument("--no-geometry", action="store_true", help="Test .step dosyalarını üretme")
    ap.add_argument("--no-docs", action="store_true", help="ROUTER.md ve docs/ yazma")
    ap.add_argument("--keep", action="store_true", help="Var olan şablon ve rehberlerin üzerine yazma")
    ap.add_argument("--check", action="store_true", help="Yalnızca şablonları doğrula")
    args = ap.parse_args()

    if args.check:
        return 1 if check_templates() else 0

    written = write_templates(force=not args.keep)
    print(f"[OK] master_template/: {len(written)} dosya yazıldı.")
    if not args.no_docs and DOCS:
        write_docs(force=not args.keep)
    if not args.no_geometry:
        build_test_geometries()
    return 1 if check_templates() else 0


if __name__ == "__main__":
    os.chdir(ROOT)
    sys.exit(main())
