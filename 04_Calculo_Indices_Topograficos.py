# =============================================================================
# SCRIPT: Cálculo de Índices Topográficos a partir de un LAS Dataset
# =============================================================================
# Este script automatiza el cálculo de cuatro productos topográficos derivados
# de una nube de puntos LIDAR (LAS Dataset):
#
#   1. MDT    → Modelo Digital del Terreno (la "altura" del suelo en cada celda).
#   2. Slope  → Pendiente del terreno en grados (0 = llano, 90 = pared vertical).
#   3. Aspect → Orientación de la ladera (hacia qué punto cardinal "mira").
#   4. TRASP  → Índice que convierte el aspecto (que es circular: 0° = 360°)
#               en un número lineal entre 0 y 1, útil para análisis ecológicos
#               y de radiación solar.
#
# El script está pensado para ejecutarse como una HERRAMIENTA de ArcGIS Pro:
# los parámetros (LAS, prefijo, recorte, GDBs, tamaño de celda) los introduce
# el usuario desde el cuadro de diálogo de la herramienta, no se escriben aquí
# a mano.
# =============================================================================
 
 
# --- 1. Importación de librerías necesarias -----------------------------------
import arcpy  # Librería de ArcGIS Pro para poner mensajes y saber el progreso
import os     # Librería para trabajar rutas de carpetas y archivos del sistema
import math   #librería matemática estándar. Aquí la usamos solo para el número
              #pi (π), necesario al convertir grados a radianes.

# -----------------------------------------------------------------------------
# 1. PARÁMETROS DE ENTRADA
# -----------------------------------------------------------------------------
# Cuando este script se ejecuta como herramienta en ArcGIS Pro, el usuario rellena
# un formulario con varios campos.
#
# La función arcpy.GetParameterAsText(N) lee el valor del campo número N como
# texto (una cadena de caracteres) y lo guarda en una variable de Python.
#
# Guardamos cada valor en una variable con nombre descriptivo para poder usarlo
# cómodamente más abajo.
# -----------------------------------------------------------------------------
las_dataset = arcpy.GetParameterAsText(0)
prefix      = arcpy.GetParameterAsText(1)
clip_fc     = arcpy.GetParameterAsText(2)
work_gdb    = arcpy.GetParameterAsText(3)
scratch_gdb = arcpy.GetParameterAsText(4)
cell_size   = arcpy.GetParameterAsText(5)

# -----------------------------------------------------------------------------
# 2. VALIDACIÓN DE PARÁMETROS
# -----------------------------------------------------------------------------
# Antes de empezar a calcular, comprobamos que el usuario ha rellenado lo
# imprescindible. Si falta algo obligatorio, mostramos un mensaje de error
# ROJO en ArcGIS (con arcpy.AddError) y DETENEMOS el script con "raise SystemExit".
# Esto evita que el script intente trabajar con datos vacíos y falle de forma fea.
#
# "if not variable:" lo traducimos como "si la variable está vacía o no existe...".
# -----------------------------------------------------------------------------
if not las_dataset:
    arcpy.AddError("ERROR: Especifica un LAS Dataset de entrada.")
    raise SystemExit
if not work_gdb:
    arcpy.AddError("ERROR: Especifica la GDB Work (resultados finales).")
    raise SystemExit
if not scratch_gdb:
    arcpy.AddError("ERROR: Especifica la GDB Scratch (temporales).")
    raise SystemExit

# Si el usuario no introduce tamaño de celda (o deja solo espacios en blanco),
# le asignamos "1" por defecto. .strip() quita espacios al principio y al final.
if not cell_size or not cell_size.strip():
    cell_size = "1"

# Limpiamos el prefijo: quitamos espacios laterales y sustituimos los espacios
# internos por guiones bajos. Los nombres de ráster en una geodatabase NO pueden
# contener espacios. Si el usuario no ha puesto prefijo, lo dejamos como cadena
# vacía "" para que no moleste al construir los nombres finales.
prefix = prefix.strip().replace(" ", "_") if prefix else ""

# -----------------------------------------------------------------------------
# MENSAJES INFORMATIVOS EN LA VENTANA DE ARCGIS
# -----------------------------------------------------------------------------
# arcpy.AddMessage muestra mensajes en el panel de "Mensajes" de la herramienta
# (los que aparecen cuando ejecutas una herramienta en ArcGIS Pro). Sirven para
# que el usuario vea qué está pasando y pueda comprobar que los parámetros se han
# leído correctamente.
#
# "{}".format(valor) inserta el valor dentro del texto en la posición de {}.
# Es la forma clásica de construir cadenas en Python.
# -----------------------------------------------------------------------------
arcpy.AddMessage("Prefijo     : '{}'".format(prefix))
arcpy.AddMessage("Celda       : {} m".format(cell_size))
arcpy.AddMessage("GDB Work    : {}".format(work_gdb))
arcpy.AddMessage("GDB Scratch : {}".format(scratch_gdb))
if clip_fc:
    arcpy.AddMessage("Recorte     : {}".format(clip_fc))
else:
    arcpy.AddMessage("Recorte     : (ninguno — extension completa)")

# -----------------------------------------------------------------------------
# 3. ENTORNO DE TRABAJO
# -----------------------------------------------------------------------------
# workspace y scratchWorkspace son las que eleige el usuario

arcpy.env.overwriteOutput        = True
arcpy.env.outputCoordinateSystem = arcpy.SpatialReference(25830)   # ETRS89 UTM 30N
arcpy.env.cellSize               = cell_size
arcpy.env.workspace              = scratch_gdb   # Herramientas usan esta gdb para temporales
arcpy.env.scratchWorkspace       = scratch_gdb   # Temporales internos de Spatial Analyst

# -----------------------------------------------------------------------------
# 4. RUTAS DE RASTERS TEMPORALES (GDB Scratch)
# -----------------------------------------------------------------------------
# Aquí construimos las rutas completas donde se guardarán los rásteres intermedios.
# os.path.join une una carpeta y un nombre de archivo usando el separador correcto
# del sistema operativo (\ en Windows). Es más seguro que escribir
# la ruta a mano.
# Nombres cortos sin espacios ni caracteres especiales.

tmp_mdt    = os.path.join(scratch_gdb, "tmp_mdt")
tmp_slope  = os.path.join(scratch_gdb, "tmp_slope")
tmp_aspect = os.path.join(scratch_gdb, "tmp_aspect")
tmp_trasp  = os.path.join(scratch_gdb, "tmp_trasp")

# -----------------------------------------------------------------------------
# 5. PASO 1 — LAS Dataset → MDT
# -----------------------------------------------------------------------------
# Convertimos la nube de puntos LIDAR en un ráster (cuadrícula con el valor
# de elevación en cada celda). Este ráster es el MDT (Modelo Digital del Terreno).
# Conversión completa sin recorte. El recorte lo aplicamos al final sobre rasters finales.

arcpy.AddMessage("--- Paso 1/4: LAS Dataset a MDT ---")
arcpy.conversion.LasDatasetToRaster(
    in_las_dataset     = las_dataset,
    out_raster         = tmp_mdt,
    value_field        = "ELEVATION",
    interpolation_type = "BINNING AVERAGE LINEAR",
    data_type          = "FLOAT",
    sampling_type      = "CELLSIZE",
    sampling_value     = cell_size,
    z_factor           = 1
)
arcpy.AddMessage("  OK: {}".format(tmp_mdt))

# -----------------------------------------------------------------------------
# 6. PASO 2 — Slope
# -----------------------------------------------------------------------------
# Calculamos la PENDIENTE a partir del MDT. 
# Pendiente maxima en grados (0-90).

arcpy.AddMessage("--- Paso 2/4: Slope ---")
arcpy.sa.Slope(
    in_raster          = tmp_mdt,
    output_measurement = "DEGREE",
    z_factor           = 1,
    method             = "PLANAR",
    z_unit             = "METER"
).save(tmp_slope)
arcpy.AddMessage("  OK: {}".format(tmp_slope))

# -----------------------------------------------------------------------------
# 7. PASO 3 — Aspect 
# -----------------------------------------------------------------------------
# El ASPECT (orientación) indica hacia qué punto cardinal mira cada píxel del
# terreno. Se mide en grados, girando desde el norte en sentido horario:
# Zonas planas → valor -1.

arcpy.AddMessage("--- Paso 3/4: Aspect ---")
arcpy.sa.Aspect(
    in_raster = tmp_mdt,
    method    = "PLANAR",
    z_unit    = "METER"
).save(tmp_aspect)
arcpy.AddMessage("  OK: {}".format(tmp_aspect))

# -----------------------------------------------------------------------------
# 8. PASO 4 — TRASP
# -----------------------------------------------------------------------------
# El índice TRASP (Transformed Aspect, Stage 1976) linealiza el aspecto circular en [0,1].
# TRASP = (1 - cos((pi/180) * (Aspect - 30))) / 2
#   0.0 → NE (~30°): maxima sombra / humedad
#   1.0 → SO (~210°): maxima insolacion / aridez
# Zonas planas (Aspect = -1) → 0.5 (exposicion neutra).
# Interpretación del resultado:
#     0.0 → Orientación NE (~30°):  máxima sombra / humedad (más frío y húmedo).
#     1.0 → Orientación SO (~210°): máxima insolación / aridez (más seco y caliente).

arcpy.AddMessage("--- Paso 4/4: TRASP ---")
aspect_ras = arcpy.Raster(tmp_aspect)
arcpy.sa.Con(
    aspect_ras == -1,
    0.5,
    (1 - arcpy.sa.Cos((math.pi / 180) * (aspect_ras - 30))) / 2
).save(tmp_trasp)
arcpy.AddMessage("  OK: {}".format(tmp_trasp))

# -----------------------------------------------------------------------------
# 9. RECORTE Y GUARDADO EN GDB WORK
# -----------------------------------------------------------------------------
# Hasta ahora todos los resultados están en la GDB Scratch (temporales que se machacan).
# Toca moverlos a la GDB Work (la "buena") con el nombre definitivo que verá
# el usuario: prefijo + nombre del índice (ej. "yr2020_MDT").
# Todos los inputs son ahora rasters GDB con rutas simples (tmp_xxx).

arcpy.AddMessage("--- Guardando en GDB Work ---")

rasters = [
    (tmp_mdt,    "{}MDT".format(prefix)),
    (tmp_slope,  "{}Slope".format(prefix)),
    (tmp_aspect, "{}Aspect".format(prefix)),
    (tmp_trasp,  "{}TRASP".format(prefix)),
]

# Si el usuario proporcionó una capa de recorte (clip_fc) 
# RECORTAMOS cada ráster a esa zona; si no, simplemente
# copiamos el ráster completo.

for tmp_path, out_name in rasters:
# Construimos la ruta completa de salida: GDB Work + nombre final.
    out_path = os.path.join(work_gdb, out_name)
    if clip_fc:
        # Caso 1: hay capa de recorte.
        # ExtractByMask "corta" el ráster dejando solo lo que queda DENTRO
        arcpy.AddMessage("  Recortando {} ...".format(out_name))
        arcpy.sa.ExtractByMask(
            in_raster       = tmp_path,
            in_mask_data    = clip_fc,
            extraction_area = "INSIDE"
        ).save(out_path)
    else:
        # Caso 2: no hay recorte, simplemente COPIAMOS el ráster completo
        arcpy.AddMessage("  Copiando {} ...".format(out_name))
        arcpy.management.CopyRaster(
            in_raster         = tmp_path,
            out_rasterdataset = out_path,
            pixel_type        = "32_BIT_FLOAT"
        )
    arcpy.AddMessage("  -> {}".format(out_path))


# -----------------------------------------------------------------------------
# 10. AÑADIR AL MAPA ACTIVO
# -----------------------------------------------------------------------------
# Si el usuario está ejecutando la herramienta desde un proyecto abierto de
# ArcGIS Pro, intentamos añadir automáticamente los 4 rásteres finales al mapa
# que esté activo en ese momento. Así no tiene que arrastrarlos a mano.

try:
    m = arcpy.mp.ArcGISProject("CURRENT").activeMap
    if m:
        for _, out_name in rasters:
            m.addDataFromPath(os.path.join(work_gdb, out_name))
        arcpy.AddMessage("Capas añadidas al mapa activo.")
except Exception:
    arcpy.AddMessage("Modo batch: capas no añadidas al mapa.")

# -----------------------------------------------------------------------------
# 11. LIMPIEZA DE TEMPORALES
# -----------------------------------------------------------------------------
# Ya tenemos los resultados finales en la GDB Work. Los 4 rásteres temporales
# de la GDB Scratch ya no hacen falta: los BORRAMOS para no llenar el disco
# de basura cuando el script se ejecute muchas veces.
# Elimina los 4 rasters intermedios de la GDB Scratch.

arcpy.AddMessage("Limpiando GDB Scratch...")
for tmp_path in [tmp_mdt, tmp_slope, tmp_aspect, tmp_trasp]:
    try:
        if arcpy.Exists(tmp_path):
            arcpy.management.Delete(tmp_path)
    except Exception:
        pass


# -----------------------------------------------------------------------------
# 12. RESUMEN
# -----------------------------------------------------------------------------
# Mostramos en pantalla un resumen final con los nombres de los rásteres creados,
# dónde se han guardado, el sistema de referencia y el tamaño de celda usado.
# Es útil para que quede constancia en el log de la herramienta de qué se ha
# producido exactamente.

arcpy.AddMessage("=" * 55)
arcpy.AddMessage("COMPLETADO:")
for _, out_name in rasters:
    arcpy.AddMessage("  -> {}".format(out_name))
arcpy.AddMessage("GDB Work    : {}".format(work_gdb))
arcpy.AddMessage("CRS         : EPSG:25830 | Celda: {} m".format(cell_size))
arcpy.AddMessage("=" * 55)