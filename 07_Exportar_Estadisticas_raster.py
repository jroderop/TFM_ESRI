# -*- coding: utf-8 -*-
# =============================================================================
# SCRIPT: Exportar estadísticas de rásters IR a CSV
# Versión: 1.1 (corregida para Script Tool .atbx)
# =============================================================================
# Este script calcula la distribución de píxeles por clase de recuperación
# para uno o varios rasters IR y exporta los resultados a CSV individuales
# listos para publicar en ArcGIS Online / Dashboard.
#
# Cada raster de entrada genera un CSV con el sufijo _stat.csv. Opcionalmente
# se puede generar un único CSV consolidado (SIMRA_IR_Consolidado.csv) que
# fusiona todos los individuales en una sola tabla, útil para publicar como
# una única capa filtrable por el campo "Raster" en el Dashboard.
#
# Cambios respecto a la versión 1.0:
#  - Eliminado el parsing duplicado del nombre (ahora solo extraer_metadatos)
#  - Añadida validación de CRS (rechaza rasters geográficos)
#  - Añadido reporte de píxeles fuera de rango [0, 200]
#  - Añadido derived output (SetParameterAsText) para el CSV consolidado
#  - arcpy.env.overwriteOutput=True para permitir re-ejecución
# =============================================================================
 
# -----------------------------------------------------------------------------
# BLOQUE 1 — Importación de librerías
# -----------------------------------------------------------------------------
# - arcpy:  librería ESRI para geoprocesamiento y acceso a rasters desde Python
# - numpy:  cálculo numérico (histograma de píxeles)
# - csv:    escritura de archivos CSV con control de encoding
# - os:     operaciones sobre rutas de archivo y carpetas
# -----------------------------------------------------------------------------
import arcpy        # Librería de ArcGIS Pro para mensajes, parámetros y rasters
import numpy as np  # Librería para cálculo numérico (histograma de píxeles)
import csv          # Librería para escritura de archivos CSV
import os           # Librería para trabajar rutas de carpetas y archivos del sistema
 
# -----------------------------------------------------------------------------
# BLOQUE 2 — Constantes globales de clasificación
# -----------------------------------------------------------------------------
# LIMITES define los rangos de cada clase en la escala IR (0–200).
# La línea base prefuego es 100 (valor del año 1997). Valores por debajo
# indican degradación; por encima, recuperación o crecimiento superior.
#
# ETIQUETAS describe cada clase en texto legible, listo para Dashboard.
# El orden DEBE coincidir con los intervalos definidos en LIMITES.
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
# Define el orden de las columnas en el archivo CSV. Este orden es el que
# verá el usuario al abrir el CSV en Excel y el que respetará Pandas/AGOL.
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
# BLOQUE 4 — Extracción de metadatos desde el nombre del ráster
# -----------------------------------------------------------------------------
# Patrón esperado: RECUP_AAAA_INDICE  (ej: RECUP_2020_CHM)
#
# No se usa la librería 're' para evitar problemas en scripts embebidos
# en .atbx que ejecuta el toolbox en entornos donde la importación de
# módulos estándar a veces falla. Un split() simple es suficiente.
#
# Si el nombre no sigue el patrón, devuelve cadenas vacías para no
# bloquear el procesamiento del ráster (los campos Anio/Indice quedarán
# vacíos en el CSV, pero el resto de estadísticas son válidas).
# -----------------------------------------------------------------------------
def extraer_metadatos(nombre_raster):
 
    # Division del nombre por guion bajo: RECUP_1997_CHM -> ['RECUP', '1997', 'CHM']
    partes = str(nombre_raster).split("_")
 
    # Valida que el nombre siga el patron esperado: 3 partes y prefijo RECUP
    if len(partes) >= 3 and partes[0].upper() == "RECUP":
        return partes[1], partes[2]   # (anio, indice)
 
    # Si no cumple el patrón, emite aviso pero no aborta
    arcpy.AddWarning(
        "  [AVISO] Nombre fuera de patron RECUP_ANIO_INDICE: " + nombre_raster
    )
    return "", ""
 
# -----------------------------------------------------------------------------
# BLOQUE 5 — Validación del sistema de referencia
# -----------------------------------------------------------------------------
# El cálculo de hectáreas depende de que el tamaño de píxel esté en metros.
# Si el ráster está en CRS geográfico (grados), meanCellWidth devuelve grados
# y el área resultante carece de sentido (sin que el usuario se entere).
#
# Esta función rechaza explícitamente:
#  - Rasters sin SR definido (Unknown / vacío)
#  - Rasters en CRS geográfico (Geographic Coordinate System)
#  - Rasters proyectados con unidad distinta de "Meter" (ej: pies)
#
# Para el proyecto SIMRA, el CRS de referencia es EPSG:25830 (ETRS89/UTM 30N).
# -----------------------------------------------------------------------------
def validar_crs(raster_path):
 
    desc = arcpy.Describe(raster_path)
    sr = desc.spatialReference
 
    # SR no definido o desconocido
    if sr is None or sr.name in ("Unknown", ""):
        return False, "Sin sistema de referencia definido"
 
    # CRS geográfico (en grados): el cálculo de hectáreas sería incorrecto
    if sr.type != "Projected":
        return False, "CRS geografico (" + sr.name + "); se requiere proyectado"
 
    # CRS proyectado pero en unidad distinta de metros (ej: US Feet)
    if sr.linearUnitName.lower() != "meter":
        return False, "Unidad lineal '" + sr.linearUnitName + "'; se requieren metros"
 
    return True, ""
 
# -----------------------------------------------------------------------------
# BLOQUE 6 — Procesamiento por ráster
# -----------------------------------------------------------------------------
# Para cada raster:
#   1. Valida que el CRS sea proyectado en metros (si no, salta el raster).
#   2. Extrae el año y el índice del nombre.
#   3. Lee el raster a un array de NumPy con NoData → -9999.
#   4. Separa píxeles válidos (rango IR [0, 200]) de NoData y fuera de rango.
#   5. Calcula el histograma sobre los intervalos LIMITES.
#   6. Convierte conteos a hectáreas usando el tamaño de píxel.
#   7. Escribe el CSV individual con sufijo _stat.csv.
#
# Devuelve True si el CSV se generó correctamente, False si se descartó.
# -----------------------------------------------------------------------------
def procesar_raster(raster_path, output_folder):
 
    # Construcción de nombres de salida basada en el nombre del raster origen
    nombre_raster = os.path.splitext(os.path.basename(raster_path))[0]
    nombre_csv = nombre_raster + "_stat.csv"
    output_csv = os.path.join(output_folder, nombre_csv)
 
    arcpy.AddMessage("  Procesando: " + nombre_raster)
 
    # -- Validación de CRS antes de cualquier cálculo costoso --------------
    crs_ok, motivo = validar_crs(raster_path)
    if not crs_ok:
        arcpy.AddWarning("  [SKIP CRS] " + nombre_raster + ": " + motivo)
        return False
 
    # -- Extracción de metadatos del nombre --------------------------------
    anio, indice = extraer_metadatos(nombre_raster)
 
    try:
        # -- Lectura del raster como array NumPy ---------------------------
        # nodata_to_value=-9999 reemplaza los NoData por un valor centinela
        # que luego es fácil de filtrar (queda fuera del rango [0, 200]).
        arr = arcpy.RasterToNumPyArray(raster_path, nodata_to_value=-9999).astype(float)
 
        # -- Clasificación de píxeles por tipo -----------------------------
        # Tres categorías mutuamente excluyentes que deben sumar n_total:
        #   - NoData (centinela -9999)
        #   - Válidos: dentro del rango IR [0, 200]
        #   - Fuera de rango: ni NoData ni válidos (artefactos del cálculo)
        mask_nodata = (arr == -9999)
        mask_valid = (arr >= 0) & (arr <= 200)
        arr_valid = arr[mask_valid]
 
        n_total = int(arr.size)
        n_nodata = int(mask_nodata.sum())
        n_valid = int(arr_valid.size)
        n_fuera_rango = n_total - n_valid - n_nodata
 
        # Sin píxeles válidos: el raster está vacío o todo NoData
        if n_valid == 0:
            arcpy.AddWarning("  [SKIP] Sin pixeles validos: " + nombre_raster)
            return False
 
        # Aviso si hay artefactos fuera del rango esperado del IR
        # (valores negativos no NoData, o > 200 por errores de cálculo)
        if n_fuera_rango > 0:
            arcpy.AddWarning(
                "  [INFO] Pixeles fuera de rango [0,200] descartados: "
                + str(n_fuera_rango)
            )
 
        # -- Cálculo de superficies en hectáreas ---------------------------
        # cell_size en metros (validado en validar_crs) → área en m²
        # División por 10000 para pasar de m² a hectáreas
        desc = arcpy.Describe(raster_path)
        cell_size = desc.meanCellWidth
        area_pixel_ha = (cell_size ** 2) / 10000
        total_px = n_valid
        area_total_ha = round(total_px * area_pixel_ha, 4)
 
        # -- Histograma sobre los intervalos definidos en LIMITES ----------
        # np.histogram con bins=LIMITES devuelve 4 conteos (uno por intervalo).
        # El límite inferior es inclusivo y el superior exclusivo en bins
        # intermedios; el último intervalo incluye el extremo superior.
        conteos, _ = np.histogram(arr_valid, bins=LIMITES)
 
        # -- Construcción de filas para el CSV -----------------------------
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
 
        # -- Escritura del CSV ---------------------------------------------
        # encoding='utf-8-sig' añade BOM para que Excel reconozca las tildes.
        # newline='' evita líneas en blanco extra en Windows.
        with open(output_csv, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=CAMPOS)
            writer.writeheader()
            writer.writerows(filas)
 
        arcpy.AddMessage("  [OK] " + nombre_csv)
        return True
 
    except Exception as e:
        # Captura genérica: cualquier error en un raster no debe detener
        # el procesamiento del resto. Se reporta como WARNING (no ERROR)
        # para que la herramienta termine con éxito si los demás van bien.
        arcpy.AddWarning("  [ERROR] " + nombre_raster + ": " + str(e))
        return False
 
# -----------------------------------------------------------------------------
# BLOQUE 7 — Consolidación de CSV individuales (opcional)
# -----------------------------------------------------------------------------
# Fusiona todos los CSV individuales *_stat.csv en un único archivo
# consolidado. Útil para publicar una sola capa en AGOL y filtrar por
# el campo "Raster" en el Dashboard, en lugar de gestionar múltiples
# Feature Layers.
#
# Devuelve la ruta del archivo consolidado generado (para usar como
# derived output) o None si no había CSVs que consolidar.
# -----------------------------------------------------------------------------
def consolidar_csvs(output_folder, nombre_consolidado="SIMRA_IR_Consolidado.csv"):
 
    # Import local para garantizar disponibilidad en scripts embebidos en .atbx
    import glob
 
    consolidado = os.path.join(output_folder, nombre_consolidado)
    csvs = sorted(glob.glob(os.path.join(output_folder, "*_stat.csv")))
 
    if not csvs:
        arcpy.AddWarning("No se encontraron archivos *_stat.csv para consolidar.")
        return None
 
    # Lectura secuencial y escritura sobre un único writer.
    # La cabecera se escribe una sola vez (en la primera iteración).
    with open(consolidado, "w", newline="", encoding="utf-8-sig") as f_out:
        writer = None
        for csv_path in csvs:
            with open(csv_path, "r", encoding="utf-8-sig") as f_in:
                reader = csv.DictReader(f_in)
                if writer is None:
                    writer = csv.DictWriter(f_out, fieldnames=reader.fieldnames)
                    writer.writeheader()
                writer.writerows(reader)
 
    arcpy.AddMessage(
        "  [CONSOLIDADO] " + nombre_consolidado + " (" + str(len(csvs)) + " archivos)"
    )
    return consolidado
 
# -----------------------------------------------------------------------------
# BLOQUE 8 — Función principal
# -----------------------------------------------------------------------------
# Punto de entrada de la herramienta de geoprocesamiento.
#
# Parámetros esperados desde el .atbx:
#   [0] rasters_input    (Raster Layer, Multivalue) - Lista de rasters
#   [1] output_folder    (Folder)                    - Carpeta destino
#   [2] generar_consolid (Boolean)                   - Activar consolidación
#   [3] (Derived File)   - CSV consolidado generado (solo si [2]=True)
# -----------------------------------------------------------------------------
def main():
 
    # Permite re-ejecutar la herramienta sin tener que borrar CSVs antiguos
    arcpy.env.overwriteOutput = True
 
    # -- Lectura de parámetros ------------------------------------------------
    # GetParameterAsText devuelve cadena; GetParameter mantiene el tipo
    # original (necesario para el Boolean del parámetro 2).
    rasters_input    = arcpy.GetParameterAsText(0)
    output_folder    = arcpy.GetParameterAsText(1)
    generar_consolid = arcpy.GetParameter(2)
 
    # -- Preparación de la carpeta de salida ----------------------------------
    # Crea la carpeta si no existe. Permite al usuario introducir rutas nuevas
    # sin necesidad de crearlas manualmente antes de ejecutar la herramienta.
    if not os.path.exists(output_folder):
        os.makedirs(output_folder)
 
    # -- Parsing del parámetro multivalue -------------------------------------
    # Los parámetros Multivalue llegan como "ruta1;ruta2;ruta3".
    # Si una ruta contiene espacios, ArcGIS la envuelve en comillas simples
    # ('C:/Mi Carpeta/raster.tif'), que strip("'") elimina.
    rasters_lista = [
        r.strip().strip("'") for r in rasters_input.split(";") if r.strip()
    ]
 
    # Salida controlada si el parámetro vino vacío (no debería ocurrir si
    # el parámetro está marcado como Required en el .atbx, pero por si acaso)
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
    # no detienen el procesamiento de los siguientes (return False en
    # procesar_raster solo incrementa el contador de errores).
    ok = 0
    err = 0
    for ruta in rasters_lista:
        if procesar_raster(ruta, output_folder):
            ok += 1
        else:
            err += 1
 
    # -- Consolidación opcional -----------------------------------------------
    # Solo se ejecuta si el parámetro Boolean está marcado como True.
    # Se captura la ruta resultante para usarla como derived output.
    ruta_consolidado = None
    if generar_consolid:
        ruta_consolidado = consolidar_csvs(output_folder)
 
    # -- Derived output (parámetro 3) -----------------------------------------
    # Solo se informa si efectivamente se generó el CSV consolidado.
    # Esto hace que el archivo aparezca en el panel Contents tras la ejecución.
    if ruta_consolidado:
        arcpy.SetParameterAsText(3, ruta_consolidado)
 
    # -- Resumen final --------------------------------------------------------
    arcpy.AddMessage("=" * 50)
    arcpy.AddMessage("Procesados correctamente: " + str(ok))
    arcpy.AddMessage("Con error o sin datos:    " + str(err))
    arcpy.AddMessage("Archivos CSV en:          " + output_folder)
    arcpy.AddMessage("=" * 50)
 
 
if __name__ == "__main__":
    main()