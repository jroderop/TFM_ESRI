# =============================================================================
# HERRAMIENTA DE GEOPROCESAMIENTO: Normalizar Nube de Puntos LAS
# =============================================================================
# Descripción:
#   Normaliza los valores Z de una nube de puntos LAS utilizando los puntos
#   de suelo (clase 2) como referencia, de forma que el suelo queda a Z = 0
#   y cada punto refleja su altura real sobre el terreno.
#
#   Qué hace:
#   - Elimina outliers.
#   - Corrige valores negativos en la nube normalizada (Z < 0 → Z = 0)
#     que pueden aparecer por pequeñas imprecisiones de interpolación
#   - Elimina los puntos Noise (clase 7) y Overlap (clase 12)
#
# Parámetros de la herramienta (para poder meterlos en ArcGIS Pro):
#   0 - input_folder    : Carpeta con archivos .las de entrada (tipo: Folder)
#   1 - output_folder   : Carpeta de salida para los archivos normalizados (tipo: Folder)
#   2 - ground_class    : Código de clase del suelo, por defecto está puesto en 2 (tipo: Long)
#   3 - sufijo          : Sufijo para los archivos de salida, por defecto "_norm" (tipo: String)
#   4 - iqr_multiplier  : Multiplicador IQR para detección de outliers, por defecto 3.0, que es relativamente agresivo (tipo: Double)
# =============================================================================

# --- 1. Importación de librerías necesarias -------------------------------------

import arcpy          # Librería de ArcGIS Pro para poner mensajes y saber el progreso
import laspy          # Librería para leer y escribir archivos LAS/LAZ
import numpy as np    # Librería para operaciones matemáticas con arrays, ya que son arrays de puntos.
import os             # Librería para trabajar rutas de carpetas y archivos del sistema

# Interpolador TIN mediante triangulación de Delaunay sobre puntos de suelo
from scipy.interpolate import LinearNDInterpolator

# Interpolador alternativo para puntos fuera del convex hull del suelo
from scipy.interpolate import NearestNDInterpolator


# --- Clases para excluir del proceso y del archivo de salida -------------------

# Clase 7   es el Noise (puntos de ruido, errores del sensor)
# Clase 12  son los puntos de la clase Overlap (puntos de solape entre pasadas del vuelo)
# Estos puntos no nos aportan información útil y nos pueden distorsionar
# tanto la interpolación del terreno como los análisis posteriores
CLASES_EXCLUIDAS = [7, 12]


# --- Función de eliminación de outliers en puntos de suelo ------------------

def eliminar_outliers_suelo(x_suelo, y_suelo, z_suelo, iqr_multiplier=3.0):
    """
    Elimina outliers de los puntos de suelo usando el método IQR
    (Rango Intercuartílico) sobre los valores Z.

    Parámetros:
        x_suelo, y_suelo, z_suelo : Arrays de coordenadas de puntos de suelo
        iqr_multiplier            : Factor que controla la sensibilidad del filtro.
                                    Valores más altos = menos agresivo.
                                    Recomendado: 2.5 (agresivo) a 3.0 (moderado)

    Retorna:
        Arrays filtrados x, y, z sin outliers
    """
    # Ahora vemos todo el proceso:
    # Calcular el primer cuartil (Q1) y tercer cuartil (Q3) de los valores Z
    # Q1 = percentil 25: el 25% de los puntos tienen Z por debajo de este valor
    # Q3 = percentil 75: el 75% de los puntos tienen Z por debajo de este valor
    Q1 = np.percentile(z_suelo, 25)
    Q3 = np.percentile(z_suelo, 75)

    # Calculo el Rango Intercuartílico (IQR = Q3 - Q1)
    # El IQR representa el rango donde se concentra el 50% central de los datos
    IQR = Q3 - Q1

    # Se definen los límites inferior y superior para considerar un punto válido.
    # Puntos fuera de estos límites se consideran outliers.
    # El multiplicador iqr_multiplier controla lo estricto que es el filtro:
    #   - Con 1.5 (criterio de Tukey estándar): elimina bastantes puntos
    #   - Con 3.0 (agresivo): solo elimina puntos claramente anómalos
    limite_inferior = Q1 - iqr_multiplier * IQR
    limite_superior = Q3 + iqr_multiplier * IQR

    # Crea una máscara booleana: True para los puntos dentro de los límites
    mascara_validos = (z_suelo >= limite_inferior) & (z_suelo <= limite_superior)

    # Calcula cuántos outliers se han detectado
    n_outliers = np.sum(~mascara_validos)

    # Informa sobre los outliers encontrados y los límites calculados
    arcpy.AddMessage(
        f"    Filtro IQR (x{iqr_multiplier}): "
        f"límite inferior={limite_inferior:.3f} m, "
        f"límite superior={limite_superior:.3f} m"
    )
    arcpy.AddMessage(
        f"    Outliers eliminados en puntos de suelo: {n_outliers:,} "
        f"({100*n_outliers/len(z_suelo):.2f}% del total de suelo)"
    )

    # Devuelve los arrays filtrados aplicando la máscara
    return x_suelo[mascara_validos], y_suelo[mascara_validos], z_suelo[mascara_validos]


# --- Función principal de normalización de un archivo LAS individual ---------

def normalizar_las(input_file, output_file, ground_class=2, iqr_multiplier=3.0):
    """
    Normaliza los valores Z de un archivo LAS usando los puntos de suelo,
    excluyendo outliers y puntos de clase Noise (7) y Overlap (12).
    Los valores Z negativos resultantes se corrigen a 0.

    Parámetros:
        input_file      : Ruta completa al archivo .las de entrada
        output_file     : Ruta completa al archivo .las normalizado de salida
        ground_class    : Código de clase LAS del suelo (por defecto 2)
        iqr_multiplier  : Multiplicador IQR para el filtro de outliers
    """

    # Mensaje para informar al usuario del archivo que se está procesando
    arcpy.AddMessage(f"  Procesando: {os.path.basename(input_file)}")

    # -------------------------------------------------------------------------
    # PASO A: Leer el archivo LAS original
    # -------------------------------------------------------------------------
    # laspy.read() carga en memoria todos los puntos del archivo LAS
    # con todos sus atributos (Z, clasificación, intensidad, retornos, etc.)
    las = laspy.read(input_file)

    # Extrae el array de clasificaciones de todos los puntos
    clasificaciones = np.array(las.classification)

    # Informa del total de puntos antes del filtrado
    arcpy.AddMessage(f"    Puntos totales en archivo original: {len(clasificaciones):,}")

    # -------------------------------------------------------------------------
    # PASO B: Excluir puntos de clase Noise (7) y Overlap (12)
    # -------------------------------------------------------------------------
    # Crear una máscara booleana: True para los puntos que NO pertenecen
    # a ninguna de las clases excluidas (7 y 12).
    # np.isin() devuelve True donde la clasificación está en CLASES_EXCLUIDAS.
    # El operador ~ invierte la máscara para quedarnos con los puntos válidos.
    mascara_validos = ~np.isin(clasificaciones, CLASES_EXCLUIDAS)

    # Contar y reportar cuántos puntos se eliminan de cada clase excluida
    for clase in CLASES_EXCLUIDAS:
        n_clase = np.sum(clasificaciones == clase)
        if n_clase > 0:
            arcpy.AddMessage(
                f"    Eliminando {n_clase:,} puntos de clase {clase} "
                f"({'Noise' if clase == 7 else 'Overlap'})"
            )

    # Aplica la máscara para obtener solo los puntos válidos.
    # las.points es el array completo de puntos con todos sus atributos.
    puntos_validos = las.points[mascara_validos]

    # Para informar cuántos puntos quedan tras el filtrado
    arcpy.AddMessage(
        f"    Puntos válidos tras excluir clases {CLASES_EXCLUIDAS}: "
        f"{len(puntos_validos):,}"
    )

    # Para verificar que quedan puntos suficientes para continuar
    if len(puntos_validos) == 0:
        arcpy.AddWarning(
            f"    AVISO: No quedan puntos válidos en "
            f"{os.path.basename(input_file)}. Se omite este archivo."
        )
        return False

    # -------------------------------------------------------------------------
    # PASO C: Extraer coordenadas XYZ de los puntos válidos
    # -------------------------------------------------------------------------
    # Extraer coordenadas aplicando la escala y offset de la cabecera LAS.
    # Solo se extraen las coordenadas de los puntos que han pasado el filtro.
    x_todos = las.x[mascara_validos]
    y_todos = las.y[mascara_validos]
    z_todos = las.z[mascara_validos]

    # Extraer clasificaciones filtradas para identificar los puntos de suelo
    clasificaciones_validas = clasificaciones[mascara_validos]

    # -------------------------------------------------------------------------
    # PASO D: Separar los puntos de suelo (clase 2 por defecto)
    # -------------------------------------------------------------------------
    # Crear máscara booleana: True donde el punto válido es suelo
    mascara_suelo = clasificaciones_validas == ground_class

    # Aplicar la máscara para obtener solo las coordenadas de los puntos suelo
    x_suelo = x_todos[mascara_suelo]
    y_suelo = y_todos[mascara_suelo]
    z_suelo = z_todos[mascara_suelo]

    # Informa de cuántos puntos de suelo se han encontrado antes del filtro IQR
    arcpy.AddMessage(
        f"    Puntos de suelo (clase {ground_class}) antes de filtro IQR: "
        f"{len(x_suelo):,}"
    )

    # Verifica que hay suficientes puntos de suelo para aplicar el filtro IQR
    if len(x_suelo) < 4:
        arcpy.AddWarning(
            f"    AVISO: Insuficientes puntos de suelo en "
            f"{os.path.basename(input_file)}. Se omite este archivo."
        )
        return False

    # -------------------------------------------------------------------------
    # PASO E: Eliminar outliers en los puntos de suelo mediante IQR
    # -------------------------------------------------------------------------
    # Los outliers en los puntos de suelo puedes distorsionar de forma
    # errónea el resultado final de la nuba de puntos
    # y producirían alturas normalizadas incorrectas en su entorno.
    # Se aplica el filtro IQR sobre los valores Z del suelo para eliminarlos.
    arcpy.AddMessage("    Aplicando filtro IQR para eliminar outliers en puntos de suelo...")

    x_suelo_clean, y_suelo_clean, z_suelo_clean = eliminar_outliers_suelo(
        x_suelo, y_suelo, z_suelo, iqr_multiplier
    )

    # Informar cuántos puntos de suelo quedan tras el filtro IQR
    arcpy.AddMessage(
        f"    Puntos de suelo tras filtro IQR: {len(x_suelo_clean):,}"
    )

    # Verificar que quedan suficientes puntos de suelo para construir el TIN
    if len(x_suelo_clean) < 3:
        arcpy.AddWarning(
            f"    AVISO: Tras el filtro IQR no quedan suficientes puntos de "
            f"suelo para interpolar en {os.path.basename(input_file)}. "
            f"Prueba a aumentar el valor del multiplicador IQR."
        )
        return False

    # -------------------------------------------------------------------------
    # PASO F: Construir el interpolador la nube de puntos desde los puntos de suelo limpios
    # -------------------------------------------------------------------------
    # LinearNDInterpolator construye una triangulación de Delaunay 2D
    # sobre los puntos XY del suelo limpio y permite interpolar el valor Z del
    # terreno en cualquier posición XY de la nube completa.
    # Equivale conceptualmente a crear un MDT desde los puntos Ground.
    arcpy.AddMessage("    Construyendo superficie TIN desde puntos de suelo limpios...")

    # Apilado de coordenadas X e Y del suelo limpio en una matriz de dos columnas
    puntos_suelo_2d = np.column_stack((x_suelo_clean, y_suelo_clean))

    # Crea el interpolador lineal con los puntos de suelo limpios.
    # Para puntos fuera del convex hull del suelo devuelve NaN.
    interpolador_tin = LinearNDInterpolator(puntos_suelo_2d, z_suelo_clean)

    # Crea también un interpolador por vecino más cercano como respaldo
    # para los puntos que queden fuera del área cubierta por el suelo (NaN)
    interpolador_vecino = NearestNDInterpolator(puntos_suelo_2d, z_suelo_clean)

    # -------------------------------------------------------------------------
    # PASO G: Interpolar la Z del terreno para cada punto válido
    # -------------------------------------------------------------------------
    # Para cada punto (x, y) válido calculamos qué valor Z tiene la superficie
    # del terreno en esa posición horizontal.
    # Este valor Z_terreno es lo que restaremos al Z original del punto.
    arcpy.AddMessage("    Interpolando superficie del terreno para todos los puntos...")

    # Apilado de todas las coordenadas XY válidas (sin clases 7 y 12)
    puntos_todos_2d = np.column_stack((x_todos, y_todos))

    # Interpolado de Z del terreno con el interpolador de puntos
    z_terreno = interpolador_tin(puntos_todos_2d)

    # Detección de puntos donde el interpolador devolvió NaN (fuera del convex hull)
    # y lo rellenamos con el interpolador por vecino más cercano
    mascara_nan = np.isnan(z_terreno)
    if np.any(mascara_nan):
        arcpy.AddMessage(
            f"    Rellenando {np.sum(mascara_nan):,} puntos fuera del área "
            f"de suelo con vecino más cercano..."
        )
        z_terreno[mascara_nan] = interpolador_vecino(puntos_todos_2d[mascara_nan])

    # -------------------------------------------------------------------------
    # PASO H: Calcular la altura normalizada
    # -------------------------------------------------------------------------
    # La normalización consiste en restar a cada punto su Z de terreno:
    #   Z_normalizado = Z_original - Z_terreno
    # Tras esto, los puntos de suelo tendrán Z ≈ 0 y los puntos de
    # vegetación tendrán Z = altura real sobre el suelo
    z_normalizado = z_todos - z_terreno

    # -------------------------------------------------------------------------
    # PASO I: Corregir valores negativos
    # -------------------------------------------------------------------------
    # Pequeñas imprecisiones en la interpolación  pueden producir
    # valores Z ligeramente negativos en puntos de suelo o vegetación baja.
    # Físicamente un valor negativo significa que el punto está "bajo tierra",
    # lo cual es imposible. Lo corregimos igualándolos a 0.
    n_negativos = np.sum(z_normalizado < 0)
    if n_negativos > 0:
        arcpy.AddMessage(
            f"    Corrigiendo {n_negativos:,} valores negativos → 0 "
            f"({100*n_negativos/len(z_normalizado):.2f}% del total de puntos)"
        )
        # np.maximum() compara elemento a elemento y devuelve el mayor valor.
        # Al comparar con 0, cualquier valor negativo queda reemplazado por 0
        # y los valores positivos se conservan intactos.
        z_normalizado = np.maximum(z_normalizado, 0)

    # -------------------------------------------------------------------------
    # PASO J: Escribir el archivo LAS normalizado de salida
    # -------------------------------------------------------------------------
    # Creamos un nuevo objeto LasData copiando la cabecera original
    # para mantener todos los metadatos (sistema de referencia, escala, etc.)
    arcpy.AddMessage("    Escribiendo archivo LAS normalizado...")

    # Creamos el nuevo LAS con la misma cabecera que el original
    las_norm = laspy.LasData(header=las.header)

    # Asignamos solo los puntos válidos (sin clases 7 y 12).
    # Esto excluye definitivamente los puntos Noise y Overlap del archivo salida.
    las_norm.points = puntos_validos

    # Sustituimos los valores Z por los Z normalizados y corregidos del paso I.
    # Esto es el equivalente al parámetro -replace_z de lasheight de LAStools.
    las_norm.z = z_normalizado

    # Guardar el archivo LAS normalizado en la ruta de salida
    las_norm.write(output_file)

    # Informar estadísticas finales del resultado
    arcpy.AddMessage(
        f"    Z mín normalizado: {z_normalizado.min():.3f} m  |  "
        f"Z máx normalizado: {z_normalizado.max():.3f} m"
    )
    arcpy.AddMessage(f"    Guardado en: {output_file}")

    return True


# --- Bloque principal: recoge parámetros y lanza el proceso ------------------

if __name__ == "__main__":

    # =========================================================================
    # LECTURA DE PARÁMETROS DE LA HERRAMIENTA DE GEOPROCESAMIENTO (para que no se me olviden)
    # =========================================================================
    # arcpy.GetParameterAsText(n) recoge el valor del parámetro n
    # tal como lo ha introducido el usuario en la herramienta de ArcGIS Pro

    # Parámetro 0: carpeta donde están los archivos .las de entrada
    input_folder = arcpy.GetParameterAsText(0)

    # Parámetro 1: carpeta donde se guardarán los archivos normalizados
    output_folder = arcpy.GetParameterAsText(1)

    # Parámetro 2: código de clase del suelo (por defecto 2)
    ground_class = int(arcpy.GetParameterAsText(2)) if arcpy.GetParameterAsText(2) else 2

    # Parámetro 3: sufijo para los archivos de salida (por defecto "_norm")
    sufijo = arcpy.GetParameterAsText(3) if arcpy.GetParameterAsText(3) else "_norm"

    # Parámetro 4: multiplicador IQR para el filtro de outliers (por defecto 3.0)
    # Valores más altos = filtro menos agresivo (elimina menos puntos)
    # Valores más bajos = filtro más agresivo (elimina más puntos)
    # Rango recomendado: 2.5 (agresivo) a 4.0 (suave)
    iqr_multiplier = float(arcpy.GetParameterAsText(4)) if arcpy.GetParameterAsText(4) else 3.0

    # =========================================================================
    # VERIFICACIONES PREVIAS
    # =========================================================================

    # Verificamos que la carpeta de entrada existe
    if not os.path.exists(input_folder):
        arcpy.AddError(f"La carpeta de entrada no existe: {input_folder}")

    # Verificamos que la carpeta de salida existe, si no, crearla
    if not os.path.exists(output_folder):
        os.makedirs(output_folder)
        arcpy.AddMessage(f"Carpeta de salida creada: {output_folder}")

    # =========================================================================
    # CONSTRUCCIÓN DE LA LISTA DE ARCHIVOS A PROCESAR
    # =========================================================================

    # Buscar todos los archivos .las dentro de la carpeta de entrada.
    # os.listdir() devuelve todos los archivos y carpetas en el directorio.
    # La comprensión de lista filtra solo los que terminan en .las
    archivos_a_procesar = [
        os.path.join(input_folder, f)
        for f in os.listdir(input_folder)
        if f.lower().endswith(".las")
    ]

    # Informa de cuántos archivos se han encontrado
    arcpy.AddMessage(
        f"Archivos .las encontrados en la carpeta: {len(archivos_a_procesar)}"
    )

    # Detiene si no hay archivos .las en la carpeta
    if len(archivos_a_procesar) == 0:
        arcpy.AddError(
            "No se encontraron archivos .las en la carpeta especificada."
        )

    # Informa de la configuración del proceso antes de empezar
    arcpy.AddMessage(f"Clase de suelo usada para normalización : {ground_class}")
    arcpy.AddMessage(f"Multiplicador IQR para outliers         : {iqr_multiplier}")
    arcpy.AddMessage(
        "Clases excluidas del archivo de salida  : 7 (Noise) y 12 (Overlap)"
    )

    # =========================================================================
    # PROCESAMIENTO DE CADA ARCHIVO
    # =========================================================================

    # Contadores para el resumen final
    procesados_ok = 0
    procesados_error = 0

    # Configuramos la barra de progreso de ArcGIS Pro
    arcpy.SetProgressor(
        "step",                            # Tipo de progreso: paso a paso
        "Normalizando nubes de puntos...",
        0,                                 # Valor inicial
        len(archivos_a_procesar),          # Valor final
        1                                  # Incremento por paso
    )

    # Iteración sobre cada archivo LAS de la lista
    for i, archivo_entrada in enumerate(archivos_a_procesar):

        # Actualizamos el mensaje de la barra de progreso con el archivo actual
        arcpy.SetProgressorLabel(
            f"Procesando archivo {i+1} de {len(archivos_a_procesar)}: "
            f"{os.path.basename(archivo_entrada)}"
        )

        # Construimos la ruta del archivo de salida:
        # Tomamos el nombre del archivo sin extensión y añadimos el sufijo
        nombre_sin_ext = os.path.splitext(os.path.basename(archivo_entrada))[0]
        nombre_salida = nombre_sin_ext + sufijo + ".las"
        archivo_salida = os.path.join(output_folder, nombre_salida)

        # Llama a la función de normalización con manejo de errores.
        # Si un archivo falla, se registra el error y se continúa con el siguiente
        try:
            resultado = normalizar_las(
                archivo_entrada,
                archivo_salida,
                ground_class,
                iqr_multiplier
            )
            if resultado:
                procesados_ok += 1
            else:
                procesados_error += 1

        except Exception as e:
            # Captura cualquier error inesperado, informa y continua
            arcpy.AddWarning(
                f"  ERROR procesando {os.path.basename(archivo_entrada)}: {str(e)}"
            )
            procesados_error += 1

        # Avanza la barra de progreso un paso
        arcpy.SetProgressorPosition()

    # =========================================================================
    # RESUMEN FINAL (para que el usuario sepa si falla algo o sale todo OK)
    # =========================================================================

    arcpy.AddMessage("=" * 60)
    arcpy.AddMessage("PROCESO COMPLETADO")
    arcpy.AddMessage(f"  Archivos normalizados correctamente : {procesados_ok}")
    arcpy.AddMessage(f"  Archivos con error u omitidos       : {procesados_error}")
    arcpy.AddMessage(f"  Archivos de salida en               : {output_folder}")
    arcpy.AddMessage(
        "  Clases eliminadas del archivo de salida: 7 (Noise) y 12 (Overlap)"
    )
    arcpy.AddMessage("=" * 60)
