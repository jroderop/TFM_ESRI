# =============================================================================
# SCRIPT: Predicción temporal de métricas LiDAR con Random Forest
# =============================================================================
# Este script es la parte ANALÍTICA del TFM. Lo que hace, en pocas palabras:
#
#   1. Toma datos de 2020 donde tenemos TRES bloques de información por píxel:
#        - Variables ESPECTRALES  (NDVI, NBR, EVI...): de satélite Landsat.
#        - Variables TOPOGRÁFICAS (MDT, Slope, Aspect, TRASP): del LIDAR.
#        - Métricas LIDAR         (CHM, CVH, MH, TC, VC): medidas reales de
#                                                         la vegetación.
#
#   2. ENTRENA un modelo de Random Forest (machine learning) que aprende:
#         "Dadas las variables espectrales y topográficas, ¿cuánto vale
#          la métrica LiDAR?"
#
#   3. APLICA ese modelo a años HISTÓRICOS (ej. 1997, 2005...) donde SOLO
#      tenemos datos espectrales Landsat, sin vuelos LIDAR. Así obtenemos
#      mapas "sintéticos" de altura de vegetación, cobertura, etc. de años
#      en los que esa medición directa no existía.
#
#   4. Guarda métricas de calidad (R², RMSE, OOB) para saber cuánto podemos
#      confiar en cada modelo.
#
# Idea clave es intentar reconstruir cómo estaba la
# vegetación antes de que existieran los vuelos LiDAR, usando los satélites
# (que llevan funcionando desde los 80) como fuente de información indirecta.
# =============================================================================

# --- 1. Importación de librerías necesarias -----------------------------------
import os               # Librería para trabajar rutas de carpetas y archivos del sistema
import numpy as np      # Cálculo numérico con matrices gigantes
import rasterio         # lee y escribe rásteres GeoTIFF (.tif) conservando toda su información espacial (coordenadas, sistema de referencia).
import pandas as pd     # Trabajp con tablas
from rasterio.warp import reproject, Resampling     # para convertir sistema de coordenadas
from sklearn.ensemble import RandomForestRegressor  # Modelo de machine learning que usaremos para entrenar
from sklearn.metrics import r2_score    # Función para calcular R² (calidad del ajuste).
from pathlib import Path    # Para manejar rutas y carpetas

# -----------------------------------------------------------------------------
# FUNCIÓN AUXILIAR: align_and_read
# -----------------------------------------------------------------------------
# Para asegurarnos de que los raster están alineados.

def align_and_read(target_path, reference_meta):
    """
    Sincronización espacial:
    Lee un ráster y lo proyecta/remuestrea para que coincida exactamente
    con el 'molde' del MDT (misma extensión, resolución y píxeles).
    """
    # -------------------------------------------------------------------------
    # COMPROBACIÓN DE EXISTENCIA DEL ARCHIVO
    # -------------------------------------------------------------------------
    if not os.path.exists(target_path):
        raise FileNotFoundError(f"No existe: {target_path}")
    
    with rasterio.open(target_path) as src:
        # Creamos matriz vacía con dimensiones de la referencia
        data = np.empty((reference_meta['height'], reference_meta['width']), dtype=np.float32)
        
        # Reproyección bilineal para asegurar alineación perfecta de píxeles
        reproject(
            source=rasterio.band(src, 1),
            destination=data,
            src_transform=src.transform,
            src_crs=src.crs,
            dst_transform=reference_meta['transform'],
            dst_crs=reference_meta['crs'],
            resampling=Resampling.bilinear
        )
        
        # --- Limpieza de seguridad ---
        # Convertimos errores técnicos o valores 'infinitos' en NoData (-9999)
        data[~np.isfinite(data)] = -9999
        data[data > 1e10] = -9999
        data[data < -1e10] = -9999
        return data

def main():
    print("--- 📂 PROCESAMIENTO FINAL CON VALIDACIÓN BLINDADA ---")
    
    # -------------------------------------------------------------------------
    # 1. ENTRADA DE RUTAS Y CONFIGURACIÓN
    # -------------------------------------------------------------------------
    
    path_lidar = input("1. Carpeta LiDAR (2020): ").strip()
    path_esp = input("2. Carpeta Espectral: ").strip()
    path_topo = input("3. Carpeta Topo: ").strip()
    path_out = input("4. Carpeta Salida: ").strip()
    p_input = input("\n% de muestra (100 para final): ")
    porcentaje = float(p_input) / 100

    if not os.path.exists(path_out):
        os.makedirs(path_out)

    # -------------------------------------------------------------------------
    # Definición de variables predictoras (X) y objetivos LiDAR (Y)
    # -------------------------------------------------------------------------
    # En machine learning se distinguen dos tipos de variables:
    #   - X (predictoras o features): lo que se usa para HACER la predicción.
    #   - Y (objetivo o target):      lo que se quiere PREDECIR.
    # Aquí las X son los índices espectrales + los topográficos (12 variables
    # en total) y las Y son las 5 métricas LiDAR (una Y diferente por modelo).

    indices_esp = ["BRIGHTNESS", "EVI", "GREENNESS", "NBR", "NDVI", "NDWI", "WETNESS"]
    indices_topo = ["MDT", "Slope", "Aspect", "TRASP"]
    indices_lidar = ["CHM", "CVH", "MH", "TC", "VC"] 
    
        # -------------------------------------------------------------------------
    # LECTURA DE LOS AÑOS A PREDECIR
    # -------------------------------------------------------------------------
    # El usuario escribe los años separados por punto y coma, p. ej. "1997;2005;2024".
    # .split(";") parte el texto en trozos usando ";" como separador y devuelve
    # una lista: ["1997", "2005", "2024"].

    anios_input = input("\nAños a procesar (ej: 1997;2005;2024): ")
    anios_pred = [a.strip() for a in anios_input.split(";")]

    # 2. CARGA DE LA REFERENCIA ESPACIAL
    # Usamos el MDT de 2020 como referencia para toda la serie temporal
    ref_file = Path(path_topo) / "yr2020_30_MDT.tif"
    with rasterio.open(ref_file) as ref:
        meta_ref = ref.meta.copy()
        meta_ref.update(dtype=np.float32, nodata=-9999)

    # -------------------------------------------------------------------------
    # 3. FASE DE ENTRENAMIENTO (DATOS DE 2020)
    # -------------------------------------------------------------------------
    # El proceso es: cargar todas las X de 2020 → cargar cada Y de 2020 
    # entrenar un modelo Random Forest por cada métrica LiDAR.
    

    print("\n--- 🧠 FASE 1: ENTRENAMIENTO ---")
    X_list = []
    # BUCLE: cargar TODOS los índices espectrales de 2020.
    for idx in indices_esp:
        print(f"Cargando predictor espectral: {idx}")
        d = align_and_read(Path(path_esp) / f"yr2020_{idx}.tif", meta_ref)
        # Forzamos rangos biofísicos para eliminar ruido en índices normalizados
        if idx not in ["BRIGHTNESS", "GREENNESS", "WETNESS"]:
            d[(d < -1.1) | (d > 1.1)] = -9999
        X_list.append(d.flatten())

     # CARGA DE LOS ÍNDICES TOPOGRÁFICOS (MDT, Slope, Aspect, TRASP).    
    for idx in indices_topo:
        X_list.append(align_and_read(Path(path_topo) / f"yr2020_30_{idx}.tif", meta_ref).flatten())
    
    # Matriz de entrenamiento (filas: píxeles, columnas: variables)
    X_train_full = np.stack(X_list, axis=1)

    stats_validacion = [] # Almacenará R2, RMSE y OOB para el CSV
    modelos = {} # Diccionario para guardar los modelos entrenados por métrica

    # -------------------------------------------------------------------------
    # BUCLE DE ENTRENAMIENTO: UN MODELO POR CADA MÉTRICA LiDAR
    # -------------------------------------------------------------------------

    for lid_idx in indices_lidar:
        y_path = Path(path_lidar) / f"yr2020_{lid_idx}_30m.tif"
        if not y_path.exists():
            continue
            
        print(f"\nEntrenando y validando {lid_idx}...")
        y_train_full = align_and_read(y_path, meta_ref).flatten()
        
        # Filtro de entrenamiento: solo píxeles válidos en X y en Y (Y >= 0)
        mask = (np.isfinite(X_train_full).all(axis=1)) & (X_train_full != -9999).all(axis=1) & \
               (np.isfinite(y_train_full)) & (y_train_full != -9999) & (y_train_full >= 0)
        
        # MUESTREO ALEATORIO PARA NO SATURAR LA MEMORIA
        indices_v = np.where(mask)[0]
        n_m = int(len(indices_v) * porcentaje)
        idx_m = np.random.choice(indices_v, n_m, replace=False)
        
        # Configuración del modelo: 100 árboles, oob_score para validación interna
        rf = RandomForestRegressor(n_estimators=100, random_state=42, n_jobs=-1, oob_score=True)
        rf.fit(X_train_full[idx_m], y_train_full[idx_m])
        modelos[lid_idx] = rf

        # ---------------------------------------------------------------------
        # --- CÁLCULO DE MÉTRICAS DE CALIDAD ---
        # ---------------------------------------------------------------------
        # Para saber cómo de bueno es el modelo, le pedimos que prediga los
        # mismos píxeles con los que se entrenó y comparamos predicción vs real.
        # (NOTA: esto es una validación "optimista" porque son
        # los mismos datos de entrenamiento. La métrica OOB que calculamos
        # después es la que DE VERDAD mide la capacidad de generalización.)

        y_pred_val = rf.predict(X_train_full[idx_m])
        y_real_val = y_train_full[idx_m]

        # ---------------------------------------------------------------------
        # Limpieza para el cálculo de métricas (evita errores astronómicos en RMSE)
        # ---------------------------------------------------------------------
        # Antes de calcular R² y RMSE filtramos una última vez para asegurar
        # que no hay NoData ni valores raros que harían los resultados poco
        # fiables (un solo -9999 infiltrado dispararía el RMSE por las nubes).
        
        val_mask = (np.isfinite(y_real_val)) & (y_real_val != -9999) & (np.isfinite(y_pred_val))
        y_real_clean = y_real_val[val_mask]
        y_pred_clean = y_pred_val[val_mask]

        # ---------------------------------------------------------------------
        # R²  : coeficiente de determinación. Va de -∞ a 1.
        #        1     = predicción PERFECTA.
        #        0     = el modelo predice igual que dar siempre la media.
        #        < 0   = peor que la media (mal modelo).
        # ---------------------------------------------------------------------

        r2 = r2_score(y_real_clean, y_pred_clean)

        # ---------------------------------------------------------------------
        # RMSE : raíz del error cuadrático medio. Se expresa en las MISMAS
        #        unidades que la variable (metros, porcentaje, etc.) y mide
        #        el tamaño típico del error de predicción. Cuanto MENOR, mejor.
        #        Formula: √(media( (real - predicho)² ))
        # ---------------------------------------------------------------------       
        rmse = np.sqrt(np.mean(np.square(y_real_clean - y_pred_clean)))

        # ---------------------------------------------------------------------
        # OOB score : el que calcula Random Forest internamente con los píxeles
        #             que NO vio durante el entrenamiento. Equivale a un R²
        #             pero real (no sobreoptimista). Es la métrica más
        #             fiable para saber cuánto puedes confiar en el modelo.
        # ---------------------------------------------------------------------        
        oob_res = rf.oob_score_
        
        print(f"   > R²: {r2:.4f} | RMSE: {rmse:.4f} | OOB: {oob_res:.4f}")
        
        stats_validacion.append({
            'Variable': lid_idx,
            'R2': round(r2, 4),
            'RMSE': round(rmse, 4),
            'OOB': round(oob_res, 4),
            'n_pixels': n_m
        })

    # Exportación de la calidad del modelo a un archivo CSV
    pd.DataFrame(stats_validacion).to_csv(Path(path_out) / "Validacion_Modelos_RF.csv", index=False, sep=';')

    # 4. FASE DE PREDICCIÓN (TRANSFERENCIA TEMPORAL)
    # -------------------------------------------------------------------------
    # Aquí aplicamos los modelos ya entrenados a los años HISTÓRICOS para los
    # que no hay medidas LiDAR. Por cada año:
    #   1. Cargamos los índices espectrales de ESE año.
    #   2. Cargamos los índices topográficos (siempre los de 2020, porque la
    #      topografía no cambia).
    #   3. Aplicamos los 5 modelos entrenados para generar los 5 mapas LiDAR
    #      sintéticos de ese año.
    # -------------------------------------------------------------------------
    print("\n--- 🛰️ FASE 2: PREDICCIÓN TEMPORAL ---")
    for anio in anios_pred:
        print(f"\n>> Procesando Año {anio}...")
        try:
            X_p_list = []
            # Carga de predictores para el año histórico
            # -----------------------------------------------------------------
            # Mismo proceso que en el entrenamiento, pero con los rásteres
            # espectrales del año que toca (yr{anio}_{idx}.tif).
            # -----------------------------------------------------------------
            
            for idx in indices_esp:
                d_p = align_and_read(Path(path_esp) / f"yr{anio}_{idx}.tif", meta_ref)
                if idx not in ["BRIGHTNESS", "GREENNESS", "WETNESS"]:
                    d_p[(d_p < -1.1) | (d_p > 1.1)] = -9999
                X_p_list.append(d_p.flatten())

            # La topografía es constante para todos los años
            # -----------------------------------------------------------------
            # Aquí está el truco de este proyecto: asumimos que MDT, Slope, Aspect y
            # TRASP no han cambiado significativamente entre 1997 y 2024, así
            # que usamos siempre los valores derivados del LiDAR de 2020.
            # -----------------------------------------------------------------

            for idx in indices_topo:
                X_p_list.append(align_and_read(Path(path_topo) / f"yr2020_30_{idx}.tif", meta_ref).flatten())
            
            X_pred = np.stack(X_p_list, axis=1)
            mask_p = (np.isfinite(X_pred).all(axis=1)) & (X_pred != -9999).all(axis=1)
            
            # Aplicamos cada modelo entrenado para generar los mapas LiDAR sintéticos
            for lid_idx, rf_model in modelos.items():
                res = np.full(X_pred.shape[0], -9999, dtype=np.float32)
                if np.any(mask_p):
                    res[mask_p] = rf_model.predict(X_pred[mask_p])
                
                # Guardado del mapa final en formato GeoTIFF
                out_path = Path(path_out) / f"PRED_{anio}_{lid_idx}.tif"
                with rasterio.open(out_path, 'w', **meta_ref) as dst:
                    dst.write(res.reshape(meta_ref['height'], meta_ref['width']), 1)
                print(f"   [Éxito] {out_path.name}")
        except Exception as e:
            print(f"⚠️ Saltando {anio}: {e}")

    print("\n✅ Proceso completado. Revisa el CSV de validación en la carpeta de salida.")

if __name__ == "__main__":
    main()