# -*- coding: utf-8 -*-
# =============================================================================
# SCRIPT: Exportar las estadísticas de los rasters
# =============================================================================
# Este script calcula la distribución de píxeles por clase de recuperación
# para uno o varios rasters IR y exporta los resultados a CSV individuales
# listos para publicar en ArcGIS Online / Dashboard.
#
# Cada raster de entrada genera un CSV con el sufijo _stat.csv

# -----------------------------------------------------------------------------
# BLOQUE 1 — Importación de librerías
# -----------------------------------------------------------------------------
# - arcpy:  librería ESRI para geoprocesamiento y acceso a rasters desde Python
# - numpy:  cálculo numérico (histograma de píxeles)
# - csv:    escritura de archivos CSV con control de encoding
# - os:     operaciones sobre rutas de archivo y carpetas
# -----------------------------------------------------------------------------
import arcpy        # Librería de ArcGIS Pro para poner mensajes y saber el progreso
import numpy as np  # Librería para cálculo numérico (histograma de píxeles)
import csv          # Librería para escritura de archivos CSV
import os           # Librería para trabajar rutas de carpetas y archivos del sistema

# -----------------------------------------------------------------------------
# BLOQUE 2 — Constantes globales de clasificación
# -----------------------------------------------------------------------------
# LIMITES define los rangos de cada clase en la escala IR (0–200).
# -----------------------------------------------------------------------------
LIMITES = [0, 75, 100, 125, 200]
 
ETIQUETAS = [
    "Recuperacion deficiente (0-75)",
    "Recuperacion en curso (75-100)",
    "Recuperacion completa (100-125)",
    "Crecimiento superior (125-200)",
]
 
# -----------------------------------------------------------------------------
# BLOQUE 3 — Cabecera del CSV de salida
# -----------------------------------------------------------------------------
# Define el orden de las columnas en el archivo CSV.
# -----------------------------------------------------------------------------
CAMPOS = [
    "Raster",           # Nombre completo del raster (RECUP_1997_CHM)
    "Anio",             # Anno extraido del nombre (1997, 2000, 2005...)
    "Indice",           # Metrica extraida del nombre (CHM, CVH, MH, TC, VC)
    "Clase",            # Numero de clase (1 a 4)
    "Etiqueta_Clase",   # Descripcion textual de la clase
    "Rango_Min",        # Valor minimo del intervalo IR
    "Rango_Max",        # Valor maximo del intervalo IR
    "Num_Pixeles",      # Pixeles en esta clase
    "Total_Pixeles",    # Total de pixeles validos del raster
    "Porcentaje",       # Porcentaje de pixeles de esta clase sobre el total
    "Area_ha",          # Superficie de esta clase en hectareas
    "Area_Total_ha",    # Superficie total del raster en hectareas
]
 
# -----------------------------------------------------------------------------
# BLOQUE 4 - Extraccion de datos desde el nombre del raster
# -----------------------------------------------------------------------------
def extraer_metadatos(nombre_raster):

    # Division del nombre por guion bajo: RECUP_1997_CHM -> ['RECUP', '1997', 'CHM']
    # No usa libreria re para evitar problemas en scripts embebidos en .atbx
    partes = nombre_raster.split("_")

    # Mensaje de diagnostico para verificar el nombre recibido
    arcpy.AddMessage("  Partes del nombre: " + str(partes))

    # Valida que el nombre siga el patron esperado: 3 partes, primera = RECUP
    if len(partes) >= 3 and partes[0].upper() == "RECUP":
        anio   = partes[1]   # Segunda parte: el ano (1997, 2000...)
        indice = partes[2]   # Tercera parte: la metrica (CHM, CVH...)
    else:
        arcpy.AddWarning("  [AVISO] Nombre no sigue patron RECUP_ANIO_INDICE: " + nombre_raster)
        anio   = ""
        indice = ""

    return anio, indice

# -----------------------------------------------------------------------------
# BLOQUE 5 — Procesamiento por raster
# -----------------------------------------------------------------------------
# Ejecuta el análisis estadístico y escribe el CSV individual.
# -----------------------------------------------------------------------------
def procesar_raster(raster_path, output_folder):

    nombre_raster = os.path.splitext(os.path.basename(raster_path))[0]
    nombre_csv = nombre_raster + "_stat.csv"
    output_csv = os.path.join(output_folder, nombre_csv)

    arcpy.AddMessage("  Procesando: " + nombre_raster)
 
    # Extraccion directa sin funcion auxiliar ni libreria re
    anio = ""
    indice = ""
    partes = str(nombre_raster).split("_")

    if len(partes) >= 3:
        anio = partes[1]
        indice = partes[2]


    try:
        arr = arcpy.RasterToNumPyArray(raster_path, nodata_to_value=-9999).astype(float)
        arr_valid = arr[(arr >= 0) & (arr <= 200)]

        if arr_valid.size == 0:
            arcpy.AddWarning("  [SKIP] Sin pixeles validos: " + nombre_raster)
            return False

        desc = arcpy.Describe(raster_path)
        cell_size = desc.meanCellWidth
        area_pixel_ha = (cell_size ** 2) / 10000
        total_px = int(arr_valid.size)
        area_total_ha = round(total_px * area_pixel_ha, 4)

        conteos, _ = np.histogram(arr_valid, bins=LIMITES)

        filas = []
        for i, (conteo, etiqueta) in enumerate(zip(conteos, ETIQUETAS)):
            filas.append({
                "Raster":         nombre_raster,
                "Anio":           anio,
                "Indice":         indice,
                "Clase":          i + 1,
                "Etiqueta_Clase": etiqueta,
                "Rango_Min":      LIMITES[i],
                "Rango_Max":      LIMITES[i + 1],
                "Num_Pixeles":    int(conteo),
                "Total_Pixeles":  total_px,
                "Porcentaje":     round((int(conteo) / total_px) * 100, 4),
                "Area_ha":        round(int(conteo) * area_pixel_ha, 4),
                "Area_Total_ha":  area_total_ha,
            })

        with open(output_csv, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=CAMPOS)
            writer.writeheader()
            writer.writerows(filas)

        arcpy.AddMessage("  [OK] " + nombre_csv)
        return True

    except Exception as e:
        arcpy.AddWarning("  [ERROR] " + nombre_raster + ": " + str(e))
        return False

# -----------------------------------------------------------------------------
# BLOQUE 6 - Funcion de consolidacion (opcional)
# -----------------------------------------------------------------------------
# Fusiona todos los CSV individuales en un unico archivo consolidado.
# Para publicar una sola capa en AGOL y filtrar por campo "Raster"
# en el Dashboard, en lugar de gestionar multiples Feature Layers.
# -----------------------------------------------------------------------------
def consolidar_csvs(output_folder, nombre_consolidado="SIMRA_IR_Consolidado.csv"):

    # Import local para garantizar disponibilidad en scripts embebidos en .atbx
    import glob

    consolidado = os.path.join(output_folder, nombre_consolidado)
    csvs = sorted(glob.glob(os.path.join(output_folder, "*_stat.csv")))

    if not csvs:
        arcpy.AddWarning("No se encontraron archivos *_stat.csv para consolidar.")
        return

    with open(consolidado, "w", newline="", encoding="utf-8-sig") as f_out:
        writer = None
        for csv_path in csvs:
            with open(csv_path, "r", encoding="utf-8-sig") as f_in:
                reader = csv.DictReader(f_in)
                if writer is None:
                    writer = csv.DictWriter(f_out, fieldnames=reader.fieldnames)
                    writer.writeheader()
                writer.writerows(reader)

    arcpy.AddMessage("  [CONSOLIDADO] " + nombre_consolidado + " (" + str(len(csvs)) + " archivos)")
 
 
 # -----------------------------------------------------------------------------
# BLOQUE 7 — Función principal
# -----------------------------------------------------------------------------

def main():
 
    # -- Lectura de parámetros ------------------------------------------------
    rasters_input = arcpy.GetParameterAsText(0)
    output_folder = arcpy.GetParameterAsText(1)
    generar_consolid = arcpy.GetParameter(2)
 
    # -- Preparación de la carpeta de salida ----------------------------------
    # Crea la carpeta si no existe. Permite al usuario introducir rutas nuevas
    # sin necesidad de crearlas manualmente antes de ejecutar la herramienta.

    if not os.path.exists(output_folder):
        os.makedirs(output_folder)
 
    rasters_lista = [r.strip().strip("'") for r in rasters_input.split(";") if r.strip()]
 
    if not rasters_lista:
        arcpy.AddError("No se han seleccionado rasters de entrada.")
        return
 
    # -- Resumen de inicio ----------------------------------------------------
    arcpy.AddMessage("=" * 50)
    arcpy.AddMessage("Rasters seleccionados: " + str(len(rasters_lista)))
    arcpy.AddMessage("Carpeta de salida:     " + output_folder)
    arcpy.AddMessage("CSV consolidado:       " + ("Si" if generar_consolid else "No"))
    arcpy.AddMessage("=" * 50)
 
    # -- Bucle principal de procesamiento -------------------------------------
    # Procesa cada raster de forma independiente. Los errores en un raster
    # no detienen el procesamiento de los siguientes.
    ok = 0
    err = 0
    for ruta in rasters_lista:
        if procesar_raster(ruta, output_folder):
            ok += 1
        else:
            err += 1
 
    # -- Consolidación opcional -----------------------------------------------
    # Solo se ejecuta si el parámetro Boolean está marcado como True.
    if generar_consolid:
        consolidar_csvs(output_folder)
 
    # -- Resumen final --------------------------------------------------------
    arcpy.AddMessage("=" * 50)
    arcpy.AddMessage("Procesados correctamente: " + str(ok))
    arcpy.AddMessage("Con error o sin datos:    " + str(err))
    arcpy.AddMessage("Archivos CSV en:          " + output_folder)
    arcpy.AddMessage("=" * 50)
 
 
if __name__ == "__main__":
    main()
 