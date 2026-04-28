# -*- coding: utf-8 -*-
"""
USGS EarthExplorer - Descargador de Imagenes Landsat
=====================================================
Herramienta de Geoprocesamiento para ArcGIS Pro

Descripcion:
    Se conecta a la API M2M de USGS EarthExplorer, busca y descarga
    imagenes Landsat 4-5 TM, Landsat 7 ETM+ y Landsat 8 OLI/TIRS
    (Collection 2 Level-2) para un area de estudio definida por un
    Feature Layer poligonal, filtrando por rango de annos y cobertura
    de nubes <= 50%.

    La descarga solicita el bundle completo de cada escena C2 L2,
    que incluye todas las bandas en formato GeoTIFF. Los archivos
    llegan empaquetados en .tar.

Sensores soportados:
    Landsat 4-5 TM  C2 L2  (1982-2013)   dataset: landsat_tm_c2_l2
    Landsat 7 ETM+  C2 L2  (1999-present) dataset: landsat_etm_c2_l2
    Landsat 8 OLI/TIRS C2 L2 (2013-present) dataset: landsat_ot_c2_l2
      -> Solo escenas Landsat 8 (prefijo LC08_). Landsat 9 excluido.

API:   USGS Machine-to-Machine (M2M) v1.5
       https://m2m.cr.usgs.gov/api/docs/json/

"""

import arcpy    # Librería de ArcGIS Pro para poner mensajes y saber el progreso
import requests # Librería para hacer peticiones HTTP a la API M2M de USGS
import os       # Librería para trabajar rutas de carpetas y archivos del sistema
import sys      # Librería para salir del script en caso de errores críticos
import time     # Librería para manejar esperas entre reintentos de descarga

# ─────────────────────────────────────────────
#  CONSTANTES GLOBALES
# ─────────────────────────────────────────────
M2M_URL = "https://m2m.cr.usgs.gov/api/api/json/stable/"

# ── Credenciales ──────────────────────────────────────────────────────────────
USGS_USER      = "JesusRodero"
USGS_PASSWORD  = "USGS#5yn3rgya"
USGS_APP_TOKEN = "pKtLn4x6zpzgUo@SHpYplQFq6PQRlBEg6HWH7LH3gTjZX7zpuQGnidu067BroO!H"

# ── Dataset aliases en la API M2M ─────────────────────────────────────────────
# Nombre clave: dataset_name exacto en la API M2M
#
# NOTA: "landsat_ot_c2_l2" agrupa Landsat 8 y Landsat 9. El filtrado
# a solo Landsat 8 se realiza post-busqueda por el prefijo LC08_
# del campo displayId de cada escena.
DATASET_ALIASES = {
    "Landsat 4-5 TM C2 L2":     "landsat_tm_c2_l2",
    "Landsat 7 ETM+ C2 L2":     "landsat_etm_c2_l2",
    "Landsat 8 OLI/TIRS C2 L2": "landsat_ot_c2_l2",
}

MAX_CLOUD_COVER  = 50   # %
RESULTS_PER_PAGE = 50   # escenas por peticion (max. 50 en la API)


# ═══════════════════════════════════════════════════════════════════════════════
#  CLASE PRINCIPAL: cliente M2M
# ═══════════════════════════════════════════════════════════════════════════════

class M2MClient:
    
    def __init__(self):
        self.api_key = None
        self.session = requests.Session()
        self.session.headers.update({"Content-Type": "application/json"})

    # ── Peticion generica ──────────────────────────────────────────────────────
    def _request(self, endpoint, payload=None):
        url     = M2M_URL + endpoint
        headers = {}
        if self.api_key:
            headers["X-Auth-Token"] = self.api_key
        try:
            resp = self.session.post(
                url, json=payload or {}, headers=headers, timeout=60
            )
            resp.raise_for_status()
        except requests.exceptions.RequestException as e:
            raise RuntimeError(f"Error de red en '{endpoint}': {e}")

        data = resp.json()
        if data.get("errorCode"):
            raise RuntimeError(
                f"Error M2M [{data['errorCode']}]: {data.get('errorMessage', 'Sin detalle')}"
            )
        return data.get("data")

    # ── Autenticacion ──────────────────────────────────────────────────────────
    def login_with_token(self, username, app_token):
        """Autenticacion mediante Application Token (login-token)."""
        arcpy.AddMessage("  -> Autenticando con Application Token ...")
        self.api_key = self._request(
            "login-token", {"username": username, "token": app_token}
        )
        arcpy.AddMessage("  OK Sesion iniciada con token.")

    def login_with_password(self, username, password):
        """Autenticacion clasica usuario + contrasena."""
        arcpy.AddMessage("  -> Autenticando con usuario/contrasena ...")
        self.api_key = self._request(
            "login", {"username": username, "password": password}
        )
        arcpy.AddMessage("  OK Sesion iniciada con usuario/contrasena.")

    def login(self, username, password, app_token=None):
        """
        Autenticacion con fallback automatico.

        Intenta primero con Application Token si se proporciona.
        Si el token falla (caducado, revocado o invalido), reintenta
        automaticamente con usuario + contrasena antes de abortar.
        En ambos casos llama a verify_session() para confirmar permisos.
        """
        if app_token:
            try:
                self.login_with_token(username, app_token)
            except RuntimeError as e:
                arcpy.AddWarning(
                    f"  AVISO: Fallo la autenticacion con Application Token: {e}\n"
                    "    Reintentando con usuario/contrasena ..."
                )
                self.login_with_password(username, password)
        else:
            self.login_with_password(username, password)

        self.verify_session()

    def verify_session(self):
        """Verifica que la sesion es valida y que la cuenta tiene permisos MACHINE."""
        arcpy.AddMessage("  -> Verificando sesion y permisos ...")
        try:
            perms = self._request("permissions")
        except RuntimeError as e:
            arcpy.AddError(
                f"  ERROR La sesion NO es valida. Detalle: {e}\n"
                "    Comprueba las credenciales o el token."
            )
            raise

        if perms is None:
            arcpy.AddWarning("  AVISO La llamada 'permissions' devolvio vacio.")
            return

        perms_list = perms if isinstance(perms, list) else []
        arcpy.AddMessage(f"  OK Sesion ACTIVA  |  Permisos: {', '.join(perms_list)}")

        has_download = "download" in [p.lower() for p in perms_list]
        has_order    = "order"    in [p.lower() for p in perms_list]

        if not has_download or not has_order:
            msg = (
                "\n  ERROR: Tu cuenta USGS no tiene permisos de descarga (MACHINE access).\n"
                "    Permisos actuales: " + ", ".join(perms_list) + "\n"
                "    Se necesitan: user + download + order\n\n"
                "    Para solicitarlo:\n"
                "      1. Ve a https://ers.cr.usgs.gov/profile/access\n"
                "      2. Haz clic en 'Request Access'\n"
                "      3. Selecciona tipo: MACHINE\n"
                "      4. Rellena la encuesta de uso\n"
                "      5. Espera aprobacion (1-2 dias habiles)\n"
            )
            arcpy.AddError(msg)
            raise RuntimeError("Cuenta sin permisos MACHINE. Ver instrucciones en el log.")

    def logout(self):
        if self.api_key:
            try:
                self._request("logout")
                arcpy.AddMessage("  OK Sesion cerrada correctamente.")
            except Exception as e:
                arcpy.AddWarning(f"  AVISO Logout con advertencia: {e}")
            finally:
                self.api_key = None

    # ── Busqueda de escenas ────────────────────────────────────────────────────
    def search_scenes(self, dataset_name, bbox, date_start, date_end, max_cloud):
        """
        Devuelve lista de escenas que cumplen los criterios espaciales,
        temporales y de cobertura de nubes.
        bbox: (xmin, ymin, xmax, ymax) en WGS84.
        """
        xmin, ymin, xmax, ymax = bbox
        all_scenes = []
        start_num  = 1

        while True:
            payload = {
                "datasetName": dataset_name,
                "sceneFilter": {
                    "spatialFilter": {
                        "filterType": "mbr",
                        "lowerLeft":  {"latitude": ymin, "longitude": xmin},
                        "upperRight": {"latitude": ymax, "longitude": xmax},
                    },
                    "acquisitionFilter": {"start": date_start, "end": date_end},
                    "cloudCoverFilter":  {"min": 0, "max": max_cloud},
                },
                "startingNumber": start_num,
                "maxResults":     RESULTS_PER_PAGE,
            }
            result = self._request("scene-search", payload)
            hits   = result.get("results", [])
            all_scenes.extend(hits)

            total_hits = result.get("totalHits", 0)
            if start_num + RESULTS_PER_PAGE - 1 >= total_hits:
                break
            start_num += RESULTS_PER_PAGE

        return all_scenes

    # ── Opciones y solicitud de descarga ──────────────────────────────────────
    def get_download_options(self, dataset_name, entity_ids):
        return self._request(
            "download-options",
            {"datasetName": dataset_name, "entityIds": entity_ids}
        ) or []

    def request_downloads(self, downloads):
        return self._request(
            "download-request",
            {"downloads": downloads, "label": "arcgis_landsat_download"}
        )

    def retrieve_downloads(self, label):
        return self._request("download-retrieve", {"label": label}) or {}


# ═══════════════════════════════════════════════════════════════════════════════
#  FUNCIONES AUXILIARES
# ═══════════════════════════════════════════════════════════════════════════════

def get_bbox_from_layer(feature_layer):
    """Obtiene el bounding box (xmin, ymin, xmax, ymax) en WGS84."""
    desc     = arcpy.Describe(feature_layer)
    sr_input = desc.spatialReference
    sr_wgs84 = arcpy.SpatialReference(4326)
    if sr_input.factoryCode != 4326:
        arcpy.AddMessage(
            f"  -> Reproyectando de EPSG:{sr_input.factoryCode} a WGS84 ..."
        )
        extent = desc.extent.projectAs(sr_wgs84)
    else:
        extent = desc.extent
    return (extent.XMin, extent.YMin, extent.XMax, extent.YMax)


def build_date_range(year_start, year_end):
    return (f"{year_start}-01-01", f"{year_end}-12-31")


def safe_makedirs(path):
    if not os.path.exists(path):
        os.makedirs(path)


def get_filename_from_response(response, fallback):
    """
    Extrae el nombre de archivo real desde la cabecera Content-Disposition
    o desde la URL final. Garantiza extension .tar como fallback.
    """
    import re
    cd = response.headers.get("Content-Disposition", "")
    if cd:
        m = re.search(r'filename[^;=\n]*=(["\']?)([^"\'\n;]+)\1', cd)
        if m:
            name = m.group(2).strip()
            if name:
                return name
    final_url = response.url.split("?")[0]
    name = os.path.basename(final_url)
    if name and "." in name:
        return name
    return fallback if fallback.endswith(".tar") else fallback + ".tar"


def download_file_named(url, folder, fallback_name, session, retries=3):
    """
    Descarga un archivo resolviendo el nombre real desde las cabeceras HTTP.
    Devuelve (exito: bool, ruta_final: str, nombre_real: str).
    """
    for attempt in range(1, retries + 1):
        try:
            with session.get(url, stream=True, timeout=300) as r:
                r.raise_for_status()
                filename  = get_filename_from_response(r, fallback_name)
                dest_path = os.path.join(folder, filename)
                with open(dest_path, "wb") as f:
                    for chunk in r.iter_content(chunk_size=1024 * 512):
                        if chunk:
                            f.write(chunk)
            return True, dest_path, filename
        except Exception as e:
            arcpy.AddWarning(f"    Intento {attempt}/{retries} fallido: {e}")
            if attempt < retries:
                time.sleep(5 * attempt)
    return False, "", fallback_name


def filter_landsat8_only(scenes):
    """
    Descarta escenas de Landsat 9 (LC09_).
    El dataset landsat_ot_c2_l2 agrupa L8 y L9 en la API M2M; este
    filtro conserva solo las escenas cuyo displayId empieza por LC08_.
    """
    return [s for s in scenes if s.get("displayId", "").startswith("LC08_")]


# ═══════════════════════════════════════════════════════════════════════════════
#  LOGICA PRINCIPAL DE DESCARGA
# ═══════════════════════════════════════════════════════════════════════════════

def process_dataset(client, dataset_key, dataset_name, bbox,
                    date_start, date_end, output_folder, max_cloud):
    """
    Busca y descarga el bundle completo de cada escena que cumple
    los criterios. Logica de seleccion de productos (3 pasadas):

      Pasada 1 (prioridad alta):
        Bundle "Landsat Collection 2 Level-2 Product Bundle"
        -> contiene BUNDLE y LEVEL-2 en el nombre del producto.
        -> incluye todas las bandas SR y ST en GeoTIFF.

      Pasada 2 (prioridad media):
        Cualquier otro bundle disponible para escenas no cubiertas
        en la Pasada 1.

      Pasada 3 (prioridad baja):
        Productos individuales de bandas SR_B1..SR_B7 para escenas
        que no tengan ningun bundle disponible.

    Para el dataset OLI/TIRS excluye ademas las escenas de Landsat 9
    (prefijo LC09_) antes de solicitar opciones de descarga.
    """
    arcpy.AddMessage(f"\n-- Dataset: {dataset_key} ({dataset_name}) --")

    # 1) Busqueda de escenas
    arcpy.AddMessage("  Buscando escenas ...")
    scenes = client.search_scenes(dataset_name, bbox, date_start, date_end, max_cloud)

    if not scenes:
        arcpy.AddMessage("  Sin resultados para este dataset con los filtros aplicados.")
        return 0

    # Filtro de sensor: dataset OLI/TIRS -> conservar solo Landsat 8 (LC08_)
    if dataset_name == "landsat_ot_c2_l2":
        total_before = len(scenes)
        scenes = filter_landsat8_only(scenes)
        excluded = total_before - len(scenes)
        if excluded > 0:
            arcpy.AddMessage(
                f"  -> Filtro Landsat 8: {len(scenes)} escenas LC08_ conservadas "
                f"({excluded} escenas LC09_ excluidas)."
            )

    if not scenes:
        arcpy.AddMessage("  Sin escenas Landsat 8 tras aplicar el filtro de sensor.")
        return 0

    arcpy.AddMessage(f"  OK {len(scenes)} escenas encontradas.")

    # Mapa entityId -> displayId para nombrar correctamente los archivos
    entity_to_display = {
        s["entityId"]: s.get("displayId", s["entityId"]) for s in scenes
    }

    # 2) Obtener opciones de descarga
    entity_ids = [s["entityId"] for s in scenes]
    arcpy.AddMessage("  Obteniendo opciones de descarga ...")
    options = client.get_download_options(dataset_name, entity_ids)

    # Resumen de productos disponibles (util para depuracion)
    prod_names = sorted(
        set(o.get("productName", "") for o in options if o.get("available"))
    )
    arcpy.AddMessage(f"  Productos disponibles: {prod_names}")

    # ── Seleccion de productos (3 pasadas, identica al script original) ────────
    download_requests = []
    covered_entities  = set()

    # Pasada 1: Bundle C2 L2 especifico ("BUNDLE" + "LEVEL-2" en el nombre)
    #           Es el producto completo preferido: todas las bandas SR y ST.
    for opt in options:
        if not opt.get("available", False):
            continue
        eid   = opt["entityId"]
        if eid in covered_entities:
            continue
        pname = opt.get("productName", "").upper()
        if "BUNDLE" in pname and "LEVEL-2" in pname:
            download_requests.append({"entityId": eid, "productId": opt["id"]})
            covered_entities.add(eid)

    # Pasada 2: Cualquier otro bundle para escenas no cubiertas en Pasada 1
    for opt in options:
        if not opt.get("available", False):
            continue
        eid   = opt["entityId"]
        if eid in covered_entities:
            continue
        pname = opt.get("productName", "").upper()
        if "BUNDLE" in pname:
            download_requests.append({"entityId": eid, "productId": opt["id"]})
            covered_entities.add(eid)

    # Pasada 3: Bandas individuales SR_B1..SR_B7 para escenas sin ningun bundle
    for opt in options:
        if not opt.get("available", False):
            continue
        eid   = opt["entityId"]
        pname = opt.get("productName", "").upper()
        if any(f"SR_B{n}" in pname or f"BAND {n}" in pname for n in range(1, 8)):
            download_requests.append({"entityId": eid, "productId": opt["id"]})

    if not download_requests:
        arcpy.AddWarning("  Sin productos de descarga disponibles.")
        return 0

    arcpy.AddMessage(f"  Productos seleccionados para descarga: {len(download_requests)}")

    # 3) Solicitar URLs de descarga
    arcpy.AddMessage("  Solicitando URLs de descarga ...")
    result = client.request_downloads(download_requests)

    available_downloads = result.get("availableDownloads", [])
    queued_downloads    = result.get("queuedDownloads",    [])
    duplicate_products  = result.get("duplicateProducts",  [])

    arcpy.AddMessage(
        f"  URLs disponibles: {len(available_downloads)} | "
        f"En cola: {len(queued_downloads)} | "
        f"Duplicados: {len(duplicate_products)}"
    )

    # Esperar descargas en cola (max. 2 min)
    if queued_downloads:
        arcpy.AddMessage("  Esperando descargas en cola (max. 2 min) ...")
        for _ in range(12):
            time.sleep(10)
            retrieved = client.retrieve_downloads("arcgis_landsat_download")
            available_downloads += retrieved.get("available", [])
            if len(available_downloads) >= len(download_requests) - len(duplicate_products):
                break

    if not available_downloads:
        arcpy.AddWarning("  No se obtuvieron URLs de descarga.")
        return 0

    # 4) Descarga — cada escena en su propia subcarpeta con el displayId como nombre
    dataset_folder = os.path.join(output_folder, dataset_key.replace(" ", "_"))
    safe_makedirs(dataset_folder)

    downloaded_count = 0
    total = len(available_downloads)
    arcpy.SetProgressor("step", f"Descargando {dataset_key}...", 0, total, 1)

    for i, dl in enumerate(available_downloads, start=1):
        url        = dl.get("url", "")
        entity_id  = dl.get("entityId", "")
        display_id = entity_to_display.get(entity_id, entity_id) or f"scene_{i:03d}"
        fallback   = display_id + ".tar"

        # Carpeta propia por escena
        scene_folder = os.path.join(dataset_folder, display_id)

        # Omitir si ya existe con contenido (reanudacion de descargas parciales)
        if os.path.isdir(scene_folder) and os.listdir(scene_folder):
            arcpy.AddMessage(
                f"  [{i}/{total}] {display_id}  -> ya descargada, omitiendo."
            )
            downloaded_count += 1
            arcpy.SetProgressorPosition(i)
            continue

        safe_makedirs(scene_folder)
        arcpy.SetProgressorLabel(f"Descargando {display_id} ({i}/{total}) ...")
        arcpy.AddMessage(f"  [{i}/{total}] Descargando {display_id} ...")

        ok, dest_path, real_name = download_file_named(
            url, scene_folder, fallback, client.session
        )
        if ok:
            size_mb = os.path.getsize(dest_path) / (1024 * 1024)
            arcpy.AddMessage(f"    OK {real_name}  ({size_mb:.1f} MB)")
            downloaded_count += 1
        else:
            arcpy.AddWarning(f"    ERROR Fallo al descargar {display_id}")

        arcpy.SetProgressorPosition(i)

    arcpy.ResetProgressor()
    return downloaded_count


# ═══════════════════════════════════════════════════════════════════════════════
#  PUNTO DE ENTRADA
# ═══════════════════════════════════════════════════════════════════════════════

def main():
    # ── Leer parametros de la herramienta ─────────────────────────────────────
    feature_layer = arcpy.GetParameterAsText(0)
    year_start    = int(arcpy.GetParameterAsText(1))
    year_end      = int(arcpy.GetParameterAsText(2))
    output_folder = arcpy.GetParameterAsText(3)

    # Datasets seleccionados (multivalue)
    # ArcGIS Pro puede envolver valores con comillas o usar coma/punto y coma
    datasets_param = arcpy.GetParameterAsText(4)
    if datasets_param:
        datasets_param_norm = datasets_param.replace(",", ";")
        raw_keys = [d.strip() for d in datasets_param_norm.split(";") if d.strip()]
        selected_keys = [k.strip("'\"") for k in raw_keys]
    else:
        selected_keys = list(DATASET_ALIASES.keys())

    arcpy.AddMessage(f"  [DEBUG] Datasets parseados  : {selected_keys}")
    arcpy.AddMessage(f"  [DEBUG] Datasets disponibles: {list(DATASET_ALIASES.keys())}")

    # ── Validaciones basicas ───────────────────────────────────────────────────
    if year_start > year_end:
        arcpy.AddError("El anno de inicio no puede ser posterior al anno de fin.")
        sys.exit(1)

    # Advertencias de rango temporal por sensor
    SENSOR_RANGES = {
        "Landsat 4-5 TM C2 L2":     (1982, 2013),
        "Landsat 7 ETM+ C2 L2":     (1999, 2024),
        "Landsat 8 OLI/TIRS C2 L2": (2013, 2025),
    }
    for key in selected_keys:
        if key in SENSOR_RANGES:
            s_min, s_max = SENSOR_RANGES[key]
            if year_end < s_min or year_start > s_max:
                arcpy.AddWarning(
                    f"  AVISO: '{key}' solo tiene datos entre {s_min}-{s_max}. "
                    f"Tu rango {year_start}-{year_end} no producira resultados."
                )
            elif year_start < s_min or year_end > s_max:
                arcpy.AddWarning(
                    f"  AVISO: '{key}' tiene datos entre {s_min}-{s_max}. "
                    f"Parte de tu rango {year_start}-{year_end} quedara fuera."
                )

    if not os.path.isdir(output_folder):
        try:
            safe_makedirs(output_folder)
        except Exception as e:
            arcpy.AddError(f"No se pudo crear la carpeta de salida: {e}")
            sys.exit(1)

    # ── Resumen de parametros ──────────────────────────────────────────────────
    arcpy.AddMessage("=" * 60)
    arcpy.AddMessage("  USGS EarthExplorer - Descargador Landsat C2 L2")
    arcpy.AddMessage("=" * 60)
    arcpy.AddMessage(f"  Capa de estudio  : {feature_layer}")
    arcpy.AddMessage(f"  Rango de annos   : {year_start} - {year_end}")
    arcpy.AddMessage(f"  Cobertura nubes  : <= {MAX_CLOUD_COVER}%")
    arcpy.AddMessage(f"  Datasets         : {', '.join(selected_keys)}")
    arcpy.AddMessage(f"  Carpeta de salida: {output_folder}")
    arcpy.AddMessage("")

    # ── Bounding box del area de estudio ──────────────────────────────────────
    arcpy.AddMessage("Calculando extension del area de estudio ...")
    try:
        bbox = get_bbox_from_layer(feature_layer)
    except Exception as e:
        arcpy.AddError(f"Error al leer el Feature Layer: {e}")
        sys.exit(1)

    arcpy.AddMessage(
        f"  BBox WGS84 -> Xmin:{bbox[0]:.4f}  Ymin:{bbox[1]:.4f}  "
        f"Xmax:{bbox[2]:.4f}  Ymax:{bbox[3]:.4f}"
    )

    date_start, date_end = build_date_range(year_start, year_end)
    arcpy.AddMessage(f"  Fechas           : {date_start} -> {date_end}")

    # ── Conexion a USGS M2M ────────────────────────────────────────────────────
    client = M2MClient()
    try:
        client.login(USGS_USER, USGS_PASSWORD, app_token=USGS_APP_TOKEN)
    except RuntimeError as e:
        arcpy.AddError(f"No se pudo iniciar sesion en USGS: {e}")
        sys.exit(1)

    # ── Iterar sobre los datasets seleccionados ────────────────────────────────
    total_downloaded = 0
    try:
        for key in selected_keys:
            if key not in DATASET_ALIASES:
                arcpy.AddWarning(f"Dataset desconocido: '{key}', omitiendo.")
                continue
            dataset_name = DATASET_ALIASES[key]
            count = process_dataset(
                client        = client,
                dataset_key   = key,
                dataset_name  = dataset_name,
                bbox          = bbox,
                date_start    = date_start,
                date_end      = date_end,
                output_folder = output_folder,
                max_cloud     = MAX_CLOUD_COVER,
            )
            total_downloaded += count
    except RuntimeError as e:
        arcpy.AddError(f"Error durante la descarga: {e}")
    finally:
        client.logout()

    # ── Resumen final ──────────────────────────────────────────────────────────
    arcpy.AddMessage("")
    arcpy.AddMessage("=" * 60)
    arcpy.AddMessage(f"  Descarga completada. Archivos obtenidos: {total_downloaded}")
    arcpy.AddMessage(f"  Directorio: {output_folder}")
    arcpy.AddMessage("=" * 60)

    arcpy.SetParameterAsText(5, output_folder)


# ── Ejecutar ───────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    main()
