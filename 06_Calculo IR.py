# -*- coding: utf-8 -*-
# =============================================================================
# SCRIPT: Cálculo del Índice de Recuperación (IR) con capping al 200%
# =============================================================================
# Este script compara rásteres de distintos años contra un AÑO DE REFERENCIA
# (año base) para medir cuánto ha "recuperado" la vegetación respecto a ese
# momento. Se trabaja con cinco métricas forestales distintas:
#
#   - CHM : Canopy Height Model (altura del dosel).
#   - CVH : Canopy Volume Height (volumen del dosel).
#   - MH  : Mean Height (altura media).
#   - TC  : Tree Cover (cobertura arbórea).
#   - VC  : Vegetation Cover (cobertura vegetal).
#
# Para cada métrica y cada año distinto del base, el cálculo es:
#
#     IR (%) = (valor_año_X / valor_año_base) * 100
#
# Un IR del 100 % significa que ese año está igual que el de referencia;
# valores menores indican pérdida y valores mayores indican crecimiento.
#
# Como a veces salen valores muy extremos (por ejemplo 5000 %, debido a píxeles
# casi vacíos en el año base que amplifican el ratio artificialmente), el script
# aplica un "CAPPING" al 200 %: cualquier valor por encima se fuerza a 200. Esto
# hace que los mapas resultantes sean legibles y estadísticamente más estables.

# --- 1. Importación de librerías necesarias -----------------------------------
import arcpy    # Librería de ArcGIS Pro para poner mensajes y saber el progreso
import os       # Librería para trabajar rutas de carpetas y archivos del sistema

def main():


    # --- 1. PARÁMETROS del script ---

    RF_output = arcpy.GetParameterAsText(0)      # Carpeta con los rásters PRED_...
    base_year = arcpy.GetParameterAsText(1)      # Año base (ej. 1997)
    IR_out_folder = arcpy.GetParameterAsText(2)  # Geodatabase o Carpeta de salida

# -----------------------------------------------------------------------------
# MENSAJES INFORMATIVOS EN LA VENTANA DE VSCODE
# -----------------------------------------------------------------------------

    arcpy.AddMessage("======================================================")
    arcpy.AddMessage(f"   ANÁLISIS DE RATIO DE RECUPERACIÓN CON CAPPING 200%")
    arcpy.AddMessage(f"   AÑO DE REFERENCIA: {base_year}")
    arcpy.AddMessage("======================================================")

# -------------------------------------------------------------------------
# DETECCIÓN DEL TIPO DE DESTINO (carpeta o geodatabase)
# -------------------------------------------------------------------------
# El usuario puede guardar los resultados en dos sitios muy distintos:
#   - Una CARPETA normal del disco → los rásteres se guardan como ".tif".
#   - Una GEODATABASE (.gdb)       → los rásteres se guardan SIN extensión

# Detecta si la salida es una Geodatabase para el formato de nombre
    desc_out = arcpy.Describe(IR_out_folder)
    is_gdb = hasattr(desc_out, "workspaceType") and desc_out.workspaceType in ["LocalDatabase", "RemoteDatabase"]


# -------------------------------------------------------------------------
# LISTA DE MÉTRICAS A PROCESAR Y CONTENIDO DE LA CARPETA DE ENTRADA
# -------------------------------------------------------------------------
    metricas = ["CHM", "CVH", "MH", "TC", "VC"]
    lista_archivos = os.listdir(RF_output)


# -------------------------------------------------------------------------
# BUCLE PRINCIPAL: UNA VUELTA POR CADA MÉTRICA
# -------------------------------------------------------------------------
# "for metrica in metricas:" recorre la lista y, en cada vuelta, la variable
# "metrica" toma uno de los valores ("CHM", luego "CVH", luego "MH"...).
# Todo el código debajo se ejecuta una vez por métrica.
# -------------------------------------------------------------------------

    for metrica in metricas:
        arcpy.AddMessage(f"\n> Procesando métrica: {metrica}")

        # localiza el raster del año para esta métrica
        nombre_base = f"PRED_{base_year}_{metrica}.tif"
        ruta_base = os.path.join(RF_output, nombre_base)
        
        # comprueba si ese ráster de referencia existe
        if not os.path.exists(ruta_base):
            arcpy.AddWarning(f"  [!] No se encontró {nombre_base}. Saltando...")
            continue

        try:
            raster_base = arcpy.sa.Raster(ruta_base)
            
            # recorre todos los archivos de la carpeta
            for archivo in lista_archivos:
                # Buscamos archivos de la misma métrica excluyendo el año base
                if archivo.startswith("PRED_") and archivo.endswith(f"_{metrica}.tif") and base_year not in archivo:
                    
                    anio_target = archivo.split("_")[1]
                    ruta_target = os.path.join(RF_output, archivo)
                    
                    arcpy.AddMessage(f"  - Calculando IR para el año {anio_target}...")

                    raster_target = arcpy.sa.Raster(ruta_target)

                    # --- ÁLGEBRA DE MAPAS CON CONTROL DE OUTLIERS ---
                    # 1. Calculamos el ratio bruto (evitando división por cero)
                    ratio_raw = arcpy.sa.Con(raster_base > 0, (raster_target / raster_base) * 100)

                    # 2. Aplicamos CAPPING: Si el valor supera el 200%, lo limitamos a 200
                    # Esto estabiliza la desviación estándar y hace el mapa legible
                    ratio_capped = arcpy.sa.Con(ratio_raw > 200, 200, ratio_raw)
                    
                    # 3. Limpieza extra: nos aseguramos que no haya valores negativos (por ruido)
                    ratio_final = arcpy.sa.Con(ratio_capped < 0, 0, ratio_capped)

                    # Definimos nombre de salida (sin .tif si es GDB)
                    if is_gdb:
                        nombre_salida = f"RECUP_{anio_target}_{metrica}"
                    else:
                        nombre_salida = f"RECUP_{anio_target}_{metrica}.tif"
                    
                    ruta_salida = os.path.join(IR_out_folder, nombre_salida)
                    
                    # Guardamos el resultado
                    ratio_final.save(ruta_salida)
                    arcpy.AddMessage(f"  [OK] Guardado: {nombre_salida}")

        except Exception as e:
            arcpy.AddError(f"  [!] Error crítico en métrica {metrica}: {e}")

    # -------------------------------------------------------------------------
    # MENSAJE FINAL DE CIERRE
    # -------------------------------------------------------------------------
    arcpy.AddMessage("\n======================================================")
    arcpy.AddMessage("✅ PROCESO FINALIZADO: Valores normalizados (0-200%)")
    arcpy.AddMessage("======================================================")

if __name__ == "__main__":
    try:
        # Requerido para usar álgebra de mapas (Con, divisiones, etc.)
        if arcpy.CheckExtension("Spatial") == "Available":
            arcpy.CheckOutExtension("Spatial")
            main()
            arcpy.CheckInExtension("Spatial")
        else:
            arcpy.AddError("❌ Error: Licencia de Spatial Analyst no disponible.")
    except Exception as e:
        arcpy.AddError(str(e))