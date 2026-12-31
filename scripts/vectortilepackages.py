"""
Builds/rebuilds vector tile packages for use in dispatch mapping apps.

By Bruno Blanco for Shelby County 9-1-1 of TN.
Assisted by several AI models; including:
Claude, Gemini, Chat GPT, and Github Copilot.

For full documentation, see:
https://github.com/ShelbyCounty911/DispatchMapping

Version: 2.0.0, 2026-9-18
"""

import datetime
import logging
import os
import re
import time
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
import traceback
import requests
from pathlib import Path
import argparse
import yaml
import sys
import shutil
import tempfile
from typing import Any, Callable

from contextlib import contextmanager

import arcpy
from arcgis.gis import GIS, SharingLevel
from reporting import RunReport, format_duration, report_directory

# ---------------------------------------------------------------------------
# Constants and logging settings
# ---------------------------------------------------------------------------
# Threads used for the remote cleanup pass (deletes are independent, thread-safe calls).
MAX_WORKERS = 8

# Workspace settings
logging.basicConfig(
    level=logging.ERROR,  # Change to INFO, etc. as needed
    format="%(asctime)s - %(levelname)s - %(message)s",
)
arcpy.env.overwriteOutput = True

# -----------------------------------------------------------------------------
# Helpers and small functions
# -----------------------------------------------------------------------------

def _capture_unc_layer_sources(aprx_path: Path) -> dict:
    """
    Record connection properties for every layer/table in the project whose
    resolved data source is a UNC path (``\\\\server\\share\\...``).

    These are collected from the project at its original location so the
    recorded properties reflect the true absolute UNC source, before any
    move/copy could cause ArcGIS Pro to re-resolve relative-path layers
    against a new project location.

    Returns:
        dict keyed by (map_index, layer_or_table_key) -> connectionProperties
    """
    sources = {}
    project = arcpy.mp.ArcGISProject(str(aprx_path))
    try:
        for m_idx, m in enumerate(project.listMaps()):
            for lyr in m.listLayers():
                if not (lyr.supports("DATASOURCE") and lyr.supports("CONNECTIONPROPERTIES")):
                    continue
                try:
                    if lyr.dataSource.startswith("\\\\"):
                        sources[(m_idx, "LAYER::" + lyr.longName)] = lyr.connectionProperties
                except Exception:
                    continue
            for tbl in m.listTables():
                try:
                    if tbl.dataSource.startswith("\\\\"):
                        sources[(m_idx, "TABLE::" + tbl.name)] = tbl.connectionProperties
                except Exception:
                    continue
    finally:
        del project
    return sources


def _restore_unc_layer_sources(aprx_path: Path, sources: dict) -> None:
    """
    Force layers/tables back to their originally-recorded UNC connection
    properties, undoing any auto-resolution ArcGIS Pro applied when the
    project was reopened from its new (copied) location.
    """
    if not sources:
        return

    project = arcpy.mp.ArcGISProject(str(aprx_path))
    try:
        changed = False
        for m_idx, m in enumerate(project.listMaps()):
            for lyr in m.listLayers():
                key = (m_idx, "LAYER::" + lyr.longName)
                original_props = sources.get(key)
                if original_props is None or not lyr.supports("CONNECTIONPROPERTIES"):
                    continue
                if lyr.connectionProperties != original_props:
                    lyr.updateConnectionProperties(lyr.connectionProperties, original_props, validate=False)  # type: ignore
                    changed = True
            for tbl in m.listTables():
                key = (m_idx, "TABLE::" + tbl.name)
                original_props = sources.get(key)
                if original_props is None:
                    continue
                if tbl.connectionProperties != original_props:
                    tbl.updateConnectionProperties(tbl.connectionProperties, original_props, validate=False)  # type: ignore
                    changed = True

        if changed:
            project.save()
            print(f"Restored {len(sources)} UNC-referenced layer/table source(s) in: {aprx_path}")
    finally:
        del project


def _copy_project(
        src: Path,
        dst: Path | None = None,
        ) -> Path | None:
    """
    Copy the project directory from a network location to a local directory.

    Existing destination files are overwritten to avoid stale data. Layers
    and tables whose data source is a UNC path are restored to that exact
    UNC reference afterward, since those must remain untouched (for now)
    even though the project itself now lives locally. Returns the
    destination directory ``dst`` once the complete copy pass succeeds;
    filesystem errors return ``None``.
    """
    src = Path(src)
    if dst is None:
        dst = Path(tempfile.gettempdir()) / "DispatchMapping" / "project"
    dst = Path(dst)

    try:
        # Ensure the source is a valid ArcGIS Pro project file before proceeding
        if not src.is_file() or src.suffix.lower() != ".aprx":
            logging.error("Project source is not an aprx file: %s", src)
            return None

        # Determine the root of the source project directory
        source_root = src.parent
        if dst == source_root or source_root in dst.parents:
            logging.error("Destination must not be inside the source directory: %s", dst)
            return None

        # Capture original UNC-referenced connection properties before anything is copied
        unc_sources = _capture_unc_layer_sources(src)

        # Create the destination root directory and copy all files and subdirectories from the source root
        dst.mkdir(parents=True, exist_ok=True)
        for source_path in source_root.rglob("*"):
            destination_path = dst / source_path.relative_to(source_root)

            # Handle directories and files separately
            if source_path.is_dir():
                if destination_path.exists() and not destination_path.is_dir():
                    logging.error("Destination path is not a directory: %s", destination_path)
                    return None
                destination_path.mkdir(parents=True, exist_ok=True)
            elif source_path.is_file():
                if destination_path.exists() and not destination_path.is_file():
                    logging.error("Destination path is not a file: %s", destination_path)
                    return None
                destination_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source_path, destination_path)

        # Undo any auto-relinking ArcGIS Pro would otherwise apply to UNC-sourced layers/tables
        _restore_unc_layer_sources(dst / src.name, unc_sources)

        # Return the destination directory if it exists, otherwise return its parent
        print(f"Successfully copied project to: {dst if dst.is_dir() else dst.parent}\n")
        return dst if dst.is_dir() else dst.parent
        
    except (OSError, shutil.Error) as exc:
        logging.error("Could not copy project from %s to %s: %s", src, dst, exc)
        return None


def _resolve_paths(cfg: dict, base_dir: Path) -> dict:
    """
    Recursively resolve relative paths in the config against base_dir.
    
    Args:
        cfg: dictionary containing paths to be resolved
        base_dir: base directory against which relative paths are resolved

    Return:
        dict of resolved paths
    """
    def fix(v):
        expected_types = (".yaml", ".yml", ".gpkg", ".gdb", ".shp")
        expected_delimiters = (("./", "../", ".\\", "..\\"))
        if isinstance(v, str):
            # URLs: leave alone
            if "://" in v:
                return v
            # File-ish strings: resolve relative paths
            if v.endswith(expected_types) or v.startswith(expected_delimiters):
                p = Path(v)
                return str(p if p.is_absolute() else (base_dir / p).resolve())
        if isinstance(v, dict):
            return {k: fix(x) for k, x in v.items()}
        if isinstance(v, list):
            return [fix(x) for x in v]
        return v
    return fix(cfg) # type: ignore


@contextmanager
def _timed(label: str):
    """Print how long a block took."""
    start = time.perf_counter()
    try:
        yield
    finally:
        elapsed = time.perf_counter() - start
        print("\n~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~")
        print(f"{label} took {format_duration(elapsed)}", file=sys.stderr)
        print("~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~")


def _validate_config(cfg):
        """Validate the configuration dictionary for required entries.

        Args:
            cfg (dict): Configuration dictionary to validate.
        Raises:
            RuntimeError: If any required configuration entries are missing.
        Returns:
            bool: True if the configuration is valid.
        """

        missing_list = []
        if "vtpks" in cfg:
            if "shared" in cfg["vtpks"]:
                shared_config = cfg["vtpks"]["shared"]
                if not "tileindex" in shared_config:
                    missing_list.append("shared\n  tileindex")
                if not "profile" in shared_config:
                    missing_list.append("shared\n  profile")
                profile = shared_config.get("profile")
                authentication = cfg.get("authentication", {}) or {}
                profiles = authentication.get("profiles", {}) or {}
                profile_config = profiles.get(profile)
                profile_url = (
                    profile_config.get("url")
                    if isinstance(profile_config, dict)
                    else profile_config
                )
                if not shared_config.get("url") and not profile_url:
                    missing_list.append(
                        "authentication\n  profiles\n    "
                        f"{profile}\n      url (or legacy shared.url)"
                    )
                if not "project" in shared_config:
                    missing_list.append("shared\n  project")
                if "builds" in shared_config:
                    for vtpk_name, build_config in shared_config["builds"].items():
                        
                        # Validate that the VTPK name is a non-empty string.
                        if not isinstance(vtpk_name, str) or not vtpk_name.strip():
                            missing_list.append("\nshared\n  "
                                                f"builds\n    "
                                                f"\u2757 VTPK name is missing \u2757")
                            continue
                        
                        # Validate that the VTPK build configuration contains the required fields: mapindex, and description.
                        if vtpk_name:
                            # NOTE: replace_id is optional and not validated here
                            index = build_config.get("mapindex")
                            description = build_config.get("description")
                            if index is None:
                                missing_list.append(f"\nshared\n  "
                                                    f"builds\n    "
                                                    f"'{vtpk_name}:'\n      "
                                                    f"mapindex: \u2757MISSING\u2757")
                            if description is None:
                                print(f"\u26A0 Warning: Description is missing for "
                                    f"VTPK build '{vtpk_name}'. "
                                    f"Using default description. \u26A0")
                        else:
                            missing_list.append(f"\nshared\n  "
                                                f"builds\n    "
                                                f"\u2757 VTPK name is missing \u2757")
            else:
                missing_list.append("shared")
        else:
            missing_list.append("vtpks")

        if missing_list:
            raise RuntimeError(f"Missing required config entries: {'\n'.join(missing_list)}")

        # NOTE: PENDING type checks
        print(f"Configuration validation passed.\n")
        return True


def _validate_aprx(proj_path: Path) -> bool:
    """
    Validate the APRX project for supported layer types and geometries.
    
    Args:
        proj_path (Path): Path to the APRX project file.

    Returns:
        bool: True if the APRX project passes validation, otherwise raises RuntimeError.
    """
    # Supported layer types for the APRX project
    SUPPORTED_GEOMETRY = {"Point", "Polyline", "Polygon", "Multipoint"}
    CONTAINERS = {"CIMGroupLayer", "CIMSubtypeGroupLayer"}   # judged by their children

    # Validate each map and its layers in the APRX project
    aprx = arcpy.mp.ArcGISProject(rf"{proj_path}")
    failures = []

    for m in aprx.listMaps():
        layers = m.listLayers()
        visible = {
            lyr.longName: lyr.visible
            for lyr in layers
            if lyr.supports("VISIBLE")
        }

        for lyr in layers:
            if not visible.get(lyr.longName, False):
                continue

            is_visible = True
            parent_name = lyr.longName.rpartition("\\")[0]
            while parent_name:
                if not visible.get(parent_name, False):
                    is_visible = False
                    break
                parent_name = parent_name.rpartition("\\")[0]

            if not is_visible:
                continue

            # Group containers are validated through their visible children.
            if lyr.isGroupLayer:
                continue
            if lyr.isBroken:
                failures.append((m.name, lyr.longName, "broken data source"))
                continue

            # Validate the layer's CIM type and geometry
            cim_type = type(lyr.getDefinition("V3")).__name__
            if cim_type in CONTAINERS:
                continue
            if cim_type != "CIMFeatureLayer":
                failures.append((m.name, lyr.longName, f"unsupported layer type: {cim_type}"))
                continue
            shape = arcpy.Describe(lyr).shapeType
            if shape not in SUPPORTED_GEOMETRY:
                failures.append((m.name, lyr.longName, f"unsupported geometry: {shape}"))
                continue

    if failures:
        for failure in failures:
            print(f"Map: {failure[0]}, Layer: {failure[1]}, Issue: {failure[2]}")
        raise RuntimeError("APRX validation failed due to the above issues.")
    return True


# ---------------------------------------------------------------------------
# Cleanup target derivation
# ---------------------------------------------------------------------------

def _cleanup_task(args):
    """Worker wrapper for hosted_file_cleanup, used by the thread pool.

    Args:
        args (tuple): (layer_type, gis, targets, protected_ids, dry_run)
    """
    layer_type, gis, targets, protected_ids, dry_run = args
    hosted_file_cleanup(
        layer_type=layer_type,
        gis=gis,
        targets=targets,
        protected_ids=protected_ids,
        dry_run=dry_run,
    )
    return layer_type

def _build_cleanup_targets(yaml_config: list[dict]) -> dict[str, list[dict]]:
    """
    Derive cleanup match patterns from the config-driven VTPK builds.

    For each vtpk_name in yaml_config, registers two patterns:
      - Vector Tile Package items: match on filename '<vtpk_name>.vtpk'
        (item.name on a published VTPK is its source filename)
      - Vector Tile Layer items: match on title prefix '<vtpk_name>.vtpk'

    The protected production items (whose desired_title is exactly
    '<vtpk_name>.vtpk' with no trailing underscore) do not match the
    title_prefix pattern, so they're naturally excluded. They're also
    filtered out explicitly via their replace_id as belt-and-suspenders.
    """
    targets: dict[str, list[dict]] = {
        "Vector Tile Package": [],
        "Vector Tile Layer":   [],
    }

    for item in yaml_config:
        vtpk_name = item["vtpk_name"]
        targets["Vector Tile Package"].append(
            {"match": "name", "value": f"{vtpk_name}.vtpk"}
        )
        targets["Vector Tile Layer"].append(
            {"match": "title_prefix", "value": f"{vtpk_name}.vtpk"}
        )

    return targets


def _item_matches_targets(item, patterns: list[dict]) -> bool:
    """Return True if an item matches any of the configured cleanup patterns.

    Match kinds:
      - 'name':         item.name equals the configured value exactly
      - 'title_prefix': item.title starts with the configured value
    """
    item_name  = getattr(item, "name", None)  or ""
    item_title = getattr(item, "title", None) or ""

    for pattern in patterns:
        match_kind = pattern["match"]
        value      = pattern["value"]

        if match_kind == "name" and item_name == value:
            return True
        if match_kind == "title_prefix" and item_title.startswith(value):
            return True

    return False


# ---------------------------------------------------------------------------
# Authentication
# ---------------------------------------------------------------------------

def get_gis(
        profile: str,
        url: str | None = None,
        verify_cert: bool = True
        ) -> GIS:
    """Authenticate to ArcGIS with a timeout to prevent hanging on missing
    or expired profiles.

    GIS(profile=...) will hang waiting for interactive input if the profile
    is missing or expired. Running it in a daemon thread and joining with a
    timeout ensures the script fails fast in non-interactive or scheduled
    contexts instead of blocking forever.

    Args:
        profile:     Saved ArcGIS profile name.
        url:         Portal or AGOL URL.
        verify_cert: Whether to verify SSL certificates.

    Returns:
        GIS: An authenticated GIS object.

    Raises:
        RuntimeError: If authentication times out or fails.
    """
    result = {"gis": None, "error": None}

    def _auth():
        try:
            result["gis"] = GIS(    # type: ignore
                url=url,
                profile=profile,
                verify_cert=verify_cert,
            )
        except Exception as exc:
            result["error"] = exc   # type: ignore

    thread = threading.Thread(target=_auth, daemon=True)
    thread.start()
    thread.join(timeout=30)

    if thread.is_alive():
        raise RuntimeError(
            f"Authentication timed out after 30s for profile '{profile}'. "
            "The profile may be missing or expired. Re-run setup_connections.py "
            "to create or refresh the profile."
        )
    if result["error"] is not None:
        raise RuntimeError(
            f"Authentication failed for profile '{profile}': {result['error']}"
        )

    return result["gis"]    # type: ignore


# ---------------------------------------------------------------------------
# Primary Functions
# ---------------------------------------------------------------------------

def cleanup_local_files(dirpath, filetype, pattern, del_index):
    """Clean up local files in a given directory based on pattern and index."""
    re_pattern = re.compile(pattern, flags=re.IGNORECASE)
    matching_files = [
        f for f in os.listdir(dirpath)
        if f.endswith(filetype) and re_pattern.search(f)
    ]

    if len(matching_files) <= del_index:  # del_index==0 means "delete all"
        return

    matching_files.sort(
        key=lambda f: os.path.getmtime(os.path.join(dirpath, f)),
        reverse=True,
    )

    # Delete files from del_index onward, keeping the most recent ones
    for file_to_delete in matching_files[del_index:]:
        full_path = os.path.join(dirpath, file_to_delete)
        try:
            os.remove(full_path)
        except Exception as exc:
            print(
                f"An error occurred while attempting to delete "
                f"{file_to_delete}: {exc}"
            )


def create_tileindex(
        proj_path: Path,
        map_index: int,
        out_fc: Path,
        ) -> None:
    """
    Create a tile index for the specified map within the project.

    Parameters:
    - proj_path: Path to the ArcGIS project (.aprx) file.
    - map_index: Index of the map within the project to create the tile index for.
    - out_fc: Output feature class path for the tile index.
    """
    # Fetch the project and map objects
    project = arcpy.mp.ArcGISProject(str(proj_path))
    proj_map = project.listMaps()[map_index]

    # Create the tile index for the map when needed
    try:
        print(f"Creating tile index at {out_fc} for map '{proj_map.name}'")
        arcpy.CreateVectorTileIndex_management(
                in_map=proj_map,    # type: ignore
                service_type="ONLINE",  # could be made configurable
                out_featureclass=out_fc,
            )
        print(f"\u2713 Successfully created tile index at {out_fc}\n")

    except Exception as exc:
        print(
            f"An error occurred while attempting to create the tile "
            f"index at {out_fc!r} for {proj_map}: {exc}"
        )
        raise


def create_vtpk(
        proj_path: Path,
        map_index: int,
        vtpk: Path,
        tile_index_fc: Path | None = None,
        min_scale: float = 295828763.7957775,
        max_scale: float = 141.062147,
        ):
    """
    Create a vector tile package (VTPK) for the specified map within the project.

    Parameters:
    - proj_path: Path to the ArcGIS project (.aprx) file.
    - map_index: Index of the map within the project to create the VTPK for.
    - vtpk: Path to the output VTPK file.
    - tile_index_fc: Optional Path to a pre-created tile index feature class.
    - min_scale: Minimum cached scale for the vector tile package.
    - max_scale: Maximum cached scale for the vector tile package.
    """
    # Ensure the VTPK dirs exist
    vtpk.parent.mkdir(parents=True, exist_ok=True)

    # Ensure the VTPK geodatabase exists
    vtpk_gdb = vtpk.parent / "vtpk_data.gdb"
    if not vtpk_gdb.exists():
        arcpy.CreateFileGDB_management(str(vtpk.parent), "vtpk_data.gdb")

    # Fetch the project and map objects
    project = arcpy.mp.ArcGISProject(str(proj_path))
    proj_map = project.listMaps()[map_index]
    

    # ~~~~ Step 1: Create the tile index if not using a shared tile index ~~~~~
    if tile_index_fc is None:
        tile_index = Path(vtpk_gdb, f"tile_index_{map_index}")
        print(f"Creating tile index at {tile_index!r} for map '{proj_map.name}'")
        create_tileindex(
            proj_path=proj_path,
            map_index=map_index,
            out_fc=tile_index,
        )
        print(f"\u2713 Tile index creation step completed for map '{proj_map.name}'")
    else:
        tile_index = tile_index_fc

    # ~~~~ Step 2: Create the vector tile package ~~~~~
    try:
        print(f"Creating vector tile package at {vtpk.parent}"
              f" for map '{proj_map.name}'")
        arcpy.CreateVectorTilePackage_management(
            in_map=proj_map,    # type: ignore
            output_file=vtpk,
            tile_structure="INDEXED",
            min_cached_scale=min_scale,
            max_cached_scale=max_scale,
            index_polygons=tile_index,
            summary=f"Shelby County 9-1-1 Vector Tile Package ({vtpk.stem})",
            tags="Radius",
        )
        print(f"\u2713 Successfully created {vtpk.stem}\n")
    except arcpy.ExecuteError:
        logging.error(
            "\u2717 Error creating vtpk: %s", arcpy.GetMessages(2)
        )
        raise


def replace_service_via_rest(
        gis: GIS,
        to_replace_id: str,
        replacement_id: str,
):
    """Call the AGOL/Portal /replaceService REST endpoint directly.

    NOTE: move this text block to readme
    The Python SDK's gis.content.replace_service() does not expose the
    'replacedServiceName' parameter. When omitted, AGOL archives the
    production service by appending a timestamp to its name, which mutates
    the URL on the production item. Webmaps that embed that URL (vector
    tile basemap styleUrls, in particular) then break on every run.

    Calling the REST endpoint directly with an explicit replacedServiceName
    of "" suppresses the timestamp-archive behavior, leaving the production
    item's URL stable across runs.

    Token retrieval (gis.session.auth.token) and session URL (gis.url) are
    public, documented attributes of the GIS object — no use of private
    SDK internals.

    Args:
        gis (GIS):              Authenticated GIS object.
        to_replace_id (str):    REST 'toReplaceItemId' — the production item
                                whose content is being updated.
        replacement_id (str):   REST 'replacementItemId' — the staging item
                                providing the new content. Consumed by AGOL
                                on success.

    Returns:
        dict: The parsed JSON response from the REST endpoint.

    Raises:
        RuntimeError: If the HTTP call fails or the JSON response indicates
                      an error.
    """
    token = gis.session.auth.token
    username = gis.users.me.username
    endpoint = f"{gis.url}/sharing/rest/content/users/{username}/replaceService"

    payload = {
        "toReplaceItemId":     to_replace_id,
        "replacementItemId":   replacement_id,
        "replacedServiceName": "",
        "replaceMetadata":     "false",
        "createNewItem":       "false",
        "f":                   "json",
        "token":               token,
    }

    resp = requests.post(endpoint, data=payload, timeout=60)
    resp.raise_for_status()
    body = resp.json()

    # Server returns 200 OK with an embedded error object on logical failures.
    if "error" in body:
        err = body["error"]
        raise RuntimeError(
            f"replaceService returned error: code={err.get('code')} "
            f"message={err.get('message')!r} details={err.get('details')!r}"
        )
    if not body.get("success", False):
        raise RuntimeError(f"replaceService returned non-success body: {body!r}")

    return body


def replace_service_with_retry(
        gis: GIS,
        service_id: str,
        itemid: str,
        name: str,
        max_attempts: int = 3,
        base_wait: int = 15,
):
    """
    Attempt to replace a service with retries and exponential backoff.

    Args:
        gis (GIS):              Authenticated GIS object.
        service_id (str):       Item ID of the newly published (staging) service.
        itemid (str):           Item ID of the stable production service to preserve.
        name (str):             Human-readable VTPK name, used in log messages.
        max_attempts (int):     Total number of tries before giving up.
        base_wait (int):        Seconds to wait before the first retry; doubles each attempt.

    Returns:
        bool: True if replacement succeeded, False if all attempts failed.
    """
    wait = base_wait
    for attempt in range(1, max_attempts + 1):
        try:
            replace_service_via_rest(
                gis=gis,
                to_replace_id=itemid,
                replacement_id=service_id,
            )
            print(f"{name!r} successfully replaced on attempt {attempt}.")
            return True
        except Exception as exc:
            print(
                f"Replace_service attempt {attempt}/{max_attempts} failed for '{name}': {exc}"
            )
            if attempt < max_attempts:
                # print(f"  Waiting {wait}s before retry...")
                time.sleep(wait)
                wait *= 2  # Exponential backoff: 15s, 30s, 60s, 120s...

    print(f"ERROR: replace_service failed for '{name}' after {max_attempts} attempts.")
    return False


def _ensure_fresh_service_title_available(gis: GIS, title: str) -> None:
    """Refuse a fresh publish if this organization already has that service title."""
    org_id = getattr(gis.properties, "id", None)
    if not org_id:
        raise RuntimeError(
            "Cannot verify whether this title is already used because the "
            "authenticated ArcGIS organization ID is unavailable."
        )

    escaped_title = title.replace("\\", "\\\\").replace('"', '\\"')
    matches = gis.content.search(
        query=f'orgid:{org_id} AND title:"{escaped_title}"',
        item_type="Vector Tile Layer",
        max_items=100,
    )
    existing_item = next(
        (item for item in matches if getattr(item, "title", None) == title),
        None,
    )
    if existing_item is not None:
        raise RuntimeError(
            f"Refusing fresh publish for '{title}': this organization already "
            f"has a hosted vector tile layer with that title "
            f"({getattr(existing_item, 'id', 'unknown item ID')}). "
            "Set replace_id for this build to update the existing service."
        )


def publish_vtpk(
        itemid: str,
        vtpk: Path,
        description: str,
        gis: GIS,
        sharing: str = "ORG",
        ):
    """
    Publish a Vector Tile Package (VTPK) to the GIS.

    Args:
        itemid (str):           Item ID of the VTPK to publish.
        vtpk (Path):            Path to the VTPK file.
        description (str):      Description for the VTPK item.
        gis (GIS):              Authenticated GIS object.
        sharing (str):          Sharing level for the published item (e.g., "ORG", "PUBLIC").

    Raises:
        RuntimeError: If uploading, publishing, or replacing a service fails.
    """
    if not itemid:
        _ensure_fresh_service_title_available(gis=gis, title=vtpk.stem)

    date_time = datetime.datetime.now().strftime("%Y%m%d%H%M%S")
    temporary_service_name = f"{vtpk.stem}_{date_time}"
    item_properties = {
        "title": vtpk.stem,
        "type": "Vector Tile Package",
        "typeKeywords": "Vector Tile Layer, Vector Tile Package, Tile Package",
        "tags": "VTPK, Vector Tile Package, Tile Package, Vector Tile Layer",
        "category": "Vector Tile Package",
        "description": description,
        "snippet": description[:250],  # Sourcing from a sinlge config line
        "overwrite": True, # Could be made configurable if needed in the future
    }

    # Create hosted folder if needed
    folder_name = "Vector Tile Layers"
    existing_folder = gis.content.folders.get(folder_name)
    folder = (
        gis.content.folders.create(folder_name)
        if existing_folder is None
        else existing_folder
    )

    try:
        print(f"Starting update for '{vtpk.stem}'...")
        vtpk_item = folder.add(item_properties, vtpk)
        if not vtpk_item:
            raise RuntimeError(f"Could not upload '{vtpk}'")

        # Unwrap Job -> Item before any further operations
        vtpk_item = (
            vtpk_item.result() if hasattr(vtpk_item, "result") else vtpk_item
        )

        # Publish under a unique temporary name. The production service keeps
        # its stable name and URL when replaceService consumes this item.
        vtpk_service_item = vtpk_item.publish(
            publish_parameters={"name": temporary_service_name}
        )

        # Check if the publish operation returned a valid service item
        if vtpk_service_item is None:
            raise RuntimeError(f"Failed to publish '{vtpk.stem}'")

        # Update the VTPK item's title to match the VTPK filename
        if not vtpk_item.update({"title": vtpk.stem}):
            raise RuntimeError(f"Could not update package title for '{vtpk.stem}'.")

        # Wait for the service to be fully ready before replacing
        service_id = vtpk_service_item.id
        max_wait_attempts = 18
        wait_interval = 10
        service_ready = False

        for attempt in range(max_wait_attempts):
            try:
                service_item = gis.content.get(service_id)
                if service_item and getattr(service_item, "title", None) is not None:
                    service_ready = True
                    # print(f"Service '{vtpk.stem}' is ready after "
                    #       f"{attempt * wait_interval} seconds.")
                    break
            except Exception as exc:
                print(f"Attempt {attempt + 1}: Service not ready yet -- {exc}")

            if attempt < max_wait_attempts - 1:
                time.sleep(wait_interval)

        if not service_ready:
            print(
                f"\u26A0 Service '{vtpk.stem}' may not be fully initialized "
                f"after {max_wait_attempts * wait_interval} seconds."
            )

        # Set the sharing level based on the 'sharing' variable.
        try:
            sharing_lvl = SharingLevel[sharing.upper()]
        except (AttributeError, KeyError):
            print(f"Warning: Unsupported sharing level '{sharing}'. Defaulting to ORG.")
            sharing_lvl = SharingLevel.ORG

        if itemid:
            search_results = gis.content.search(query=f"id:{itemid}", max_items=1)
            if search_results:
                # AGOL holds an internal lock on a service item for roughly
                # 60-120 seconds after a previous replace_service completes.
                # This ensures that any internal locks on the service item have cleared
                # before attempting to replace it.
                pre_replace_wait = 60
                print(f"Waiting {pre_replace_wait}s for lock to clear "
                      f"on '{vtpk.stem}'...")
                time.sleep(pre_replace_wait)

                replaced_ok = replace_service_with_retry(
                    gis=gis,
                    service_id=service_id,
                    itemid=itemid,
                    name=vtpk.stem,
                )

                if replaced_ok:
                    # Delete the now-orphaned temporary service item
                    temp_service = gis.content.get(service_id)
                    if temp_service:
                        try:
                            temp_service.delete(permanent=True)
                        except Exception as exc:
                            print(f"Warning: Could not delete temp service "
                                  f"item '{service_id}': {exc}")

                    # Re-fetch the now-replaced item by the original stable itemid
                    # after replace_service() consumes it.
                    replaced_item = gis.content.get(itemid)
                    if not replaced_item:
                        raise RuntimeError(f"Replaced item '{itemid}' could not be found.")
                    if not replaced_item.update({"title": vtpk.stem}):
                        raise RuntimeError(f"Could not update service title for '{vtpk.stem}'.")
                    replaced_item.sharing.sharing_level = sharing_lvl

                    print(
                        f"\u2713 Successfully published '{vtpk.stem}' in {gis.url}\n"
                    )
                # If all retries failed, the temp service is left in place and
                # the error has already been printed by replace_service_with_retry.
                else:
                    raise RuntimeError(f"Service replacement failed for '{vtpk.stem}'.")
            else:
                raise RuntimeError(
                    f"ItemID '{itemid}' not found. Leaving new item as is; "
                    "apps depending on the stable ItemID may break."
                )
        else:
            # No itemid — fresh publish path
            try:
                if not vtpk_service_item.update({"title": vtpk.stem}):
                    raise RuntimeError(f"Could not update service title for '{vtpk.stem}'.")
                vtpk_service_item.sharing.sharing_level = sharing_lvl
                vtpk_item.sharing.sharing_level = sharing_lvl

                print(
                    f"\u2713 Successfully published fresh layer "
                    f"'{vtpk.stem}' in {gis.url} "
                    f"with new ItemID: {service_id}\n"
                )
            except Exception as exc:
                print(f"Could not finalize fresh publish for "
                      f"'{vtpk.stem}': {exc}")
                traceback.print_exc()
                raise

    except Exception as exc:
        print(f"[ERROR] publish_vtpk failed for '{vtpk.stem}'\n")
        traceback.print_exc()
        raise


def hosted_file_cleanup(
    layer_type,
    gis,
    targets,
    protected_ids=frozenset(),
    dry_run=False,
    ):
    """Delete hosted items matching configured cleanup patterns.

    Only items whose name or title matches one of the supplied target
    patterns are eligible for deletion. Items in protected_ids are
    skipped even if they would otherwise match — those are the stable
    production services that apps reference by fixed ItemID.

    This is an additive cleanup model: anything not explicitly named in
    the publish configs is left alone, so accidental deletion of unrelated
    layers in the same AGOL/Portal account is not possible.

    Args:
        layer_type (str):    The item type to target (e.g. 'Vector Tile Package').
        gis (GIS):           An already-authenticated GIS object. Must be
                             instantiated on the main thread. See publish_vtpk
                             docstring for details.
        targets (list[dict]): Pattern list from _build_cleanup_targets() for
                              this layer_type. Empty list = no-op.
        protected_ids (set):  Item IDs to preserve regardless of pattern match.
        dry_run (bool):       Report matching items without deleting them.
    """
    if not targets:
        print(f"No cleanup targets configured for '{layer_type}'. Skipping.")
        return

    # Restrict to items owned by the current user. An owner-scoped query is
    # more predictable than a wildcard '*' across AGOL/Portal versions.
    username = gis.users.me.username
    results = gis.content.search(
        query=f"owner:{username}",
        item_type=layer_type,
        max_items=500,
    )

    if not results:
        print(f"No items found of type '{layer_type}'.")
        return

    failed = []
    for item in results:
        # Skip stable services that apps depend on via their fixed ItemID.
        if item.id in protected_ids:
            print(f"Skipping protected item: {item.title} ({item.id})")
            continue

        # Only touch items that match the configured cleanup patterns.
        # Anything else (manual uploads, unrelated layers, future additions
        # not yet wired into the publish configs) is left alone by default.
        if not _item_matches_targets(item, targets):
            continue

        if dry_run:
            print(f"Would delete: {item.title} ({item.type}; {item.id})")
            continue

        try:
            # Re-fetch by ID before deleting. publish_vtpk may have already
            # deleted this item inline (e.g. the temp service after a successful
            # replace), so the search snapshot can be stale by the time we get here.
            live_item = gis.content.get(item.id)
            if live_item is None:
                print(f"Skipping already-deleted item: {item.title}")
                continue
            if not live_item.delete(permanent=True):
                raise RuntimeError("Delete returned an unsuccessful result.")
            print(f"Deleted: {item.title} ({item.type})")
        except Exception as exc:
            print(f"Error deleting item {item.title}: {exc}")
            failed.append(item.title)
    if failed:
        raise RuntimeError(f"Could not delete {len(failed)} cleanup item(s).")


def run_with_thread_pool(
        tasks: list,
        worker_fn: Callable[[Any], Any],
        label: str,
        ):
    """Submit a list of tasks to a ThreadPoolExecutor and surface any errors.

    Args:
        tasks:     Iterable of task arguments passed individually to worker_fn.
        worker_fn: Callable that accepts a single task argument.
        label:     Human-readable label used in progress/error messages.
    """
    failures = []
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        futures = {executor.submit(worker_fn, task): task for task in tasks}
        for future in as_completed(futures):
            try:
                result = future.result()
                print(f"[{label}] Completed: {result}")
            except Exception as exc:
                print(f"[{label}] Task failed: {exc}")
                failures.append(exc)
    if failures:
        raise RuntimeError(f"{label}: {len(failures)} task(s) failed.")

# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def _parse_args() -> argparse.Namespace:
    """
    Read the command line. Defaults are relative to this script's folder.

    Also sets args.build: VTPKs are built unless the run only cleans up or
    only plans a cleanup.
    """
    def_workspace = Path(__file__).parent.resolve()

    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("--config", default=def_workspace / "config.yaml",
                    help="Path to config file that has additional settings.")
    ap.add_argument("--workspace", default=def_workspace,
                    help="Workspace project dir.")
    ap.add_argument("--write_to", default=def_workspace.parent / "vtpks",
                    help="Dir where vector tile packages are saved")
    ap.add_argument(
        "--publish",
        action="store_true",
        help="Upload VTPKs and replace or create hosted services.",
    )
    ap.add_argument(
        "--cleanup",
        action="store_true",
        help="Permanently delete matching stale remote VTPK items.",
    )
    ap.add_argument(
        "--plan-remote",
        action="store_true",
        help="Read-only: list remote cleanup candidates without building or changing items.",
    )
    args = ap.parse_args()
    if args.plan_remote and (args.publish or args.cleanup):
        ap.error("--plan-remote cannot be combined with --publish or --cleanup.")

    args.build = not args.plan_remote and (args.publish or not args.cleanup)
    if not (args.publish or args.cleanup or args.plan_remote):
        print(
            "Build-only mode: remote publishing and cleanup are disabled. "
            "Use --publish and/or --cleanup to enable them."
        )
    return args


def _mode_label(args: argparse.Namespace) -> str:
    """Describe what this run does, for the dashboard summary."""
    modes = (
        (args.build, "build"),
        (args.publish, "publish"),
        (args.cleanup, "cleanup"),
        (args.plan_remote, "remote cleanup plan"),
    )
    return ", ".join(name for enabled, name in modes if enabled)


def _load_config(config_path: Path) -> dict:
    """Read the YAML config and resolve its relative paths."""
    if not config_path.is_file():
        raise RuntimeError(f"Config file not found: {config_path}")
    with config_path.open() as f:
        cfg = yaml.safe_load(f) or {}
    return _resolve_paths(cfg, config_path.parent)


def _load_build_items(cfg: dict) -> list[dict]:
    """Return one settings dict per vector tile package listed in the config."""
    try:
        # Fetch shared and individual configurations from the yaml config. Empty dicts if not provided
        shared_configs = cfg["vtpks"].get("shared", {})
        # individual_configs = cfg["vtpks"].get("individual", {})   # PENDING

        yaml_config = []
        # Path 1: shared configs (not exclusive, path 2 can also be processed)
        # Used for groups of vector tile packages that share the same configuration
        if shared_configs:

            # NOTE: tileindex is only used as a flag for shared vtpk builds
            profile = shared_configs.get("profile", "agol")
            sharing = shared_configs.get("sharing", "ORG")
            authentication = cfg.get("authentication", {}) or {}
            profile_urls = authentication.get("profiles", {}) or {}
            profile_config = profile_urls.get(profile)
            url = (
                profile_config.get("url")
                if isinstance(profile_config, dict)
                else profile_config
            ) or shared_configs.get("url")
            project = shared_configs.get("project")
            builds = shared_configs.get("builds", {})

            for vtpk_name, build_config in builds.items():
                print(f"Vector tile package to build: {vtpk_name!r}")

                map_index = build_config.get("mapindex")
                replace_id = build_config.get("replace_id")
                description = build_config.get("description")

                yaml_config.append({
                    "vtpk_name": vtpk_name,
                    "project": project,
                    "map_index": map_index,
                    "profile": profile,
                    "sharing": sharing,
                    "url": url,
                    "replace_id": replace_id,
                    "description": description,
                })

        # NOTE: PENDING individual vtpk processing

    except Exception as e:
        raise RuntimeError(
            f"Error loading or constructing variables from yaml config: {e}"
        ) from e
    if not yaml_config:
        raise RuntimeError("No vector tile package builds are configured.")
    return yaml_config


def _local_project(shared: dict) -> Path:
    """Return the APRX to build from, copying it locally if it is on a share."""
    project_value = shared.get("project")
    if not isinstance(project_value, (str, os.PathLike)):
        raise RuntimeError("Shared configuration must specify a 'project' path.")

    project = Path(project_value)
    if project.is_absolute() and (project.drive.startswith(r'\\')
                                  or project.drive.startswith(r'//')):
        # Copy to a local path to avoid network issues and delays
        print(f"\nProject path is on a network drive: {project}. Copying to "
              f"local path...")
        aprx_name = project.name
        project_copy_dir = shared.get("project_copy_dir")
        copied_dir = _copy_project(
            src=project,
            dst=Path(project_copy_dir) if project_copy_dir else None,
        )

        if copied_dir is not None:
            project = copied_dir / aprx_name

        # Validate the copied project for supported layer types and geometries
        # Raises RuntimeError if the APRX project fails validation to
        # catch issues early in the workflow
        _validate_aprx(project)
    return project


def _build_all(
    shared: dict, items: list[dict], write_to: Path, report: RunReport
) -> None:
    """Create the shared tile index (if enabled), then every package."""
    project = _local_project(shared)

    use_tileindex = shared.get("tileindex", True)
    tileindex = write_to / "vtpk_data.gdb" / "shared_tileindex"
    if use_tileindex:
        with report.step("Create shared tile index"):
            create_tileindex(proj_path=project, map_index=0, out_fc=tileindex)

    for item in items:
        with report.step(f"Build VTPK {item['vtpk_name']}"):
            create_vtpk(
                proj_path=project,
                map_index=item["map_index"],
                vtpk=write_to / f"{item['vtpk_name']}.vtpk",
                tile_index_fc=tileindex if use_tileindex else None,
            )


def _shared_login(shared: dict, items: list[dict], phase: str):
    """
    Authenticate once on the main thread, which avoids the problems that
    concurrent logins can cause.
    """
    profile = shared.get("profile")
    if not isinstance(profile, str):
        raise RuntimeError("Missing required shared authentication profile")
    print(f"\nDetected shared authentication. Authenticating shared "
          f"profile: {profile} for {phase} phase...")
    gis = get_gis(profile=profile, url=items[0]["url"])
    if gis:
        print(f"\U0001f512 Shared authentication successful for "
              f"profile: {profile} \U0001f512 \n")
    return gis


def _publish_all(
    shared: dict, items: list[dict], write_to: Path, report: RunReport
) -> None:
    """Upload every package and replace or create its hosted service."""
    gis = _shared_login(shared, items, "publishing")
    for item in items:
        with report.step(f"Publish VTPK {item['vtpk_name']}"):
            publish_vtpk(
                itemid=item["replace_id"],
                vtpk=write_to / f"{item['vtpk_name']}.vtpk",
                description=item["description"],
                sharing=item["sharing"],
                gis=gis,  # type: ignore
            )


def _cleanup_remote(
    shared: dict, items: list[dict], plan_only: bool, report: RunReport
) -> None:
    """
    Delete stale hosted items, or only list them if plan_only is set.

    Items are only deleted if they match a pattern derived from the configured
    builds. Unrelated items in the same AGOL/Portal account are left untouched.
    """
    gis = _shared_login(shared, items, "cleanup")
    cleanup_targets = _build_cleanup_targets(items)
    protected_ids = frozenset(
        item["replace_id"] for item in items if item.get("replace_id"))

    cleanup_tasks = [
        (
            layer_type,
            gis,
            cleanup_targets.get(layer_type, []),
            # Protect stable service IDs for service types;
            # packages need no protection.
            protected_ids if layer_type == "Vector Tile Layer" else frozenset(),
            plan_only,
        )
        for layer_type in ("Vector Tile Package", "Vector Tile Layer")
    ]

    action = "Planning remote cleanup" if plan_only else "Cleaning up old remote files"
    print(f"{action} (up to {MAX_WORKERS} threads)...")
    with report.step("Plan remote cleanup" if plan_only else "Remote cleanup"):
        run_with_thread_pool(
            tasks=cleanup_tasks,
            worker_fn=_cleanup_task,
            label="Remote cleanup plan" if plan_only else "Remote cleanup",
        )


def _run_workflow(args: argparse.Namespace, cfg: dict, report: RunReport) -> None:
    """The vector tile workflow from start to finish, in the order it runs."""
    # 1. Check the config before doing any slow work
    if not _validate_config(cfg):
        raise RuntimeError("Configuration validation failed.")
    items = _load_build_items(cfg)
    shared = cfg["vtpks"]["shared"]
    write_to = Path(args.write_to)

    # 2. Build the packages
    if args.build:
        with _timed("Shared VTPK processing. Shared config stream"):
            _build_all(shared, items, write_to, report)

    # 3. Publish them
    if args.publish:
        with _timed("Shared vector tile package publishing"):
            _publish_all(shared, items, write_to, report)

    # 4. Clean up old hosted items
    if args.cleanup or args.plan_remote:
        with _timed("Hosted file cleanup"):
            _cleanup_remote(shared, items, args.plan_remote, report)


def main():
    """Main entry point for the vector tile package build and publish script."""
    args = _parse_args()
    config_path = Path(args.config).resolve()
    cfg = _load_config(config_path)

    # RunReport writes the dashboard summary when the block exits, even on error
    with RunReport(report_directory(cfg, config_path),
                   "vtpks", _mode_label(args)) as report:
        _run_workflow(args, cfg, report)


if __name__ == "__main__":
    main()
