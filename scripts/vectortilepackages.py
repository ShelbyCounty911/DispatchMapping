"""
Builds/rebuilds vector tile packages for use in dispatch mapping apps.

By Bruno Blanco for Shelby County 9-1-1 of TN.
Assisted by several Claude, Gemini, Copilot, and Chat GPT models.

For full documentation, see:
https://github.com/ShelbyCounty911/DispatchMapping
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
from collections import Counter

from contextlib import contextmanager

import arcpy
from arcgis.gis import GIS, SharingLevel


# ---------------------------------------------------------------------------
# Critical parameters — edit as needed
# ---------------------------------------------------------------------------

ROOT_DIR = "C:\\Automation\\DispatchMapping"
PROJ_PATH = r"\\sc911-gis01\gis\DispatchMapping"  # Different location because of space considerations
# MAX_WORKERS = 8                    # For multithreading - adjust as needed
# AUTH_TIMEOUT = 30                  # Seconds to wait for GIS authentication before giving up

# AGOL_URL = "https://www.arcgis.com"
# PORTAL_URL = "https://arcgis.shelbycounty911.org/portal"

# Workspace settings
logging.basicConfig(
    level=logging.ERROR,  # Change to INFO, etc. as needed
    format="%(asctime)s - %(levelname)s - %(message)s",
)
arcpy.env.overwriteOutput = True

# -----------------------------------------------------------------------------
# Helpers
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
        dst: Path = Path("C:\\Automation\\DispatchMapping\\project")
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
                if destination_path.exists():
                    if not destination_path.is_file():
                        logging.error("Destination path is not a file: %s", destination_path)
                        return None
                    continue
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


def _format_duration(seconds: float) -> str:
    """
    Format a duration as 'X minutes and Y seconds' 
    (or just seconds if under a minute).

    Args:
        seconds: float object representing time in seconds
    
    Returns:
        f-string representing the formatted duration
    """
    total_seconds = int(round(seconds))
    minutes, secs = divmod(total_seconds, 60)
    if minutes == 0:
        return f"{secs} second{'s' if secs != 1 else ''}"
    return (
        f"{minutes} minute{'s' if minutes != 1 else ''} "
        f"and {secs} second{'s' if secs != 1 else ''}"
    )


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
    """Print '<label>... took X minutes and Y seconds' around a block."""
    start = time.perf_counter()
    try:
        yield
    finally:
        elapsed = time.perf_counter() - start
        print("\n~~~~~~")
        print(f"{label} took {_format_duration(elapsed)}", file=sys.stderr)
        print("~~~~~~\n")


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
                if not "url" in shared_config:
                    missing_list.append("shared\n  url")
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
                        
                        # Validate that the VTPK build configuration contains the required fields: mapindex, replace_id, and description.
                        if vtpk_name:
                            index = build_config.get("mapindex")
                            replace_id = build_config.get("replace_id")
                            description = build_config.get("description")
                            if index is None:
                                missing_list.append(f"\nshared\n  "
                                                    f"builds\n    "
                                                    f"'{vtpk_name}:'\n      "
                                                    f"mapindex: \u2757MISSING\u2757")
                            if replace_id is None:
                                missing_list.append(f"\nshared\n  "
                                                    f"builds\n    "
                                                    f"'{vtpk_name}:'\n      "
                                                    f"replace_id: \u2757MISSING\u2757")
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

AGOL_PUBLISH_CONFIGS = [
    {
        "vtpkname": "WithoutImagery",
        "map_index": 0,
        "itemid": "83e53d1924b34a63a3d99752e6c297ff",
        "prof": "agol",
    },
    {
        "vtpkname": "WithImagery",
        "map_index": 1,
        "itemid": "7980f41ad89442129a2f1c1e29a980b8",
        "prof": "agol",
    },
    {
        "vtpkname": "RapidSOS_Style",
        "map_index": 2,
        "itemid": "4e4e5af53c1c415bb0b20f79c592993a",
        "prof": "agol",
    },
]

# Portal-only publishes run after the main VTPK loop
PORTAL_PUBLISH_CONFIGS = [
    {
        "itemid": "354ba12331c24227afc4577d3de2498e",
        "vtpkname": "RapidSOS_Style",
        "prof": "portal",
    },
    {
        "itemid": "1ccc46285df14be3be2468ecf67c0feb",
        "vtpkname": "WithImagery",
        "prof": "portal",
    },
]

# Stable service item IDs that must never be deleted, keyed by profile.
# These are the ItemIDs whose tile content gets replaced in-place each run
# so that apps referencing them by ID continue to work.
_STABLE_SERVICE_IDS: dict[str, frozenset] = {
    prof: frozenset(
        cfg["itemid"]
        for cfg in (*AGOL_PUBLISH_CONFIGS, *PORTAL_PUBLISH_CONFIGS)
        if cfg["prof"] == prof
    )
    for prof in ("agol", "portal")
}

# (prof, layer_type) — drives which (profile, type) combinations cleanup
# walks. The actual decision of *which items to delete* lives in
# _CLEANUP_TARGETS, which is derived from the publish configs below so
# that cleanup is additive: only items matching a configured pattern are
# eligible for deletion. Anything unrelated is safe by default.
CLEANUP_CONFIGS = [
    ("agol",   "Vector Tile Package"),
    ("agol",   "Vector Tile Layer"),
    ("portal", "Vector Tile Package"),
    ("portal", "Vector Tile Layer"),
]

DESC = (
    "Basemap of Shelby County, TN in the form of a vector tile layer. "
    "This basemap includes layers like address points and road centerlines "
    "that are critical for 9-1-1 call taking. \n"
    "This basemap is intended to be used as a background for "
    "dispatch mapping applications"
)


# ---------------------------------------------------------------------------
# Cleanup target derivation
# ---------------------------------------------------------------------------

def _build_cleanup_targets(
    *config_lists: list[dict],
) -> dict[str, dict[str, list[dict]]]:
    """Derive cleanup match patterns from the publish configs.

    For each (prof, vtpkname) pair, register two patterns:
      - Vector Tile Package items: match on filename '<vtpkname>.vtpk'
        (item.name on a published VTPK is its source filename)
      - Vector Tile Layer items: match on title prefix
        'Basemap_<vtpkname>_' which catches transient staging titles
        like 'Basemap_WithImagery_20260506121530'.

    The protected production items (whose desired_title is exactly
    'Basemap_<vtpkname>' with no trailing underscore) do not match the
    title_prefix pattern, so they're naturally excluded. They're also
    filtered out explicitly via _STABLE_SERVICE_IDS as belt-and-suspenders.
    """
    targets: dict[str, dict[str, list[dict]]] = {}
    seen: set[tuple[str, str]] = set()

    for cfg_list in config_lists:
        for cfg in cfg_list:
            key = (cfg["prof"], cfg["vtpkname"])
            if key in seen:
                continue
            seen.add(key)

            prof_targets = targets.setdefault(cfg["prof"], {
                "Vector Tile Package": [],
                "Vector Tile Layer":   [],
            })
            prof_targets["Vector Tile Package"].append(
                {"match": "name", "value": f"{cfg['vtpkname']}.vtpk"}
            )
            prof_targets["Vector Tile Layer"].append(
                {"match": "title_prefix", "value": f"Basemap_{cfg['vtpkname']}_"}
            )

    return targets


_CLEANUP_TARGETS = _build_cleanup_targets(
    AGOL_PUBLISH_CONFIGS, PORTAL_PUBLISH_CONFIGS,
)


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
# Functions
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
            f"\u2717 An error occurred while attempting to create the tile "
            f"index at {out_fc!r} for {proj_map}: {exc}"
        )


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
              f"for map '{proj_map.name}'")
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
        return None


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

    # AGOL returns 200 OK with an embedded error object on logical failures.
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
        max_attempts: int = 10,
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
            print(f"replace_service succeeded for '{name}' on attempt {attempt}.")
            return True
        except Exception as exc:
            print(
                f"replace_service attempt {attempt}/{max_attempts} failed for '{name}': {exc}"
            )
            if attempt < max_attempts:
                print(f"  Waiting {wait}s before retry...")
                time.sleep(wait)
                wait *= 2  # Exponential backoff: 15s, 30s, 60s, 120s...

    print(f"ERROR: replace_service failed for '{name}' after {max_attempts} attempts.")
    return False


def publish_vtpk(
        itemid: str,
        vtpk: Path,
        description: str,
        gis: GIS):
    """
    Publishes a Vector Tile Package (VTPK) to the GIS.

    Args:
        itemid (str):   Item ID of the VTPK to publish.
        vtpk (Path):    Path to the VTPK file.
        description (str): Description of the VTPK.
        gis (GIS):      Authenticated GIS object.

    Returns:
        Item: The published service item if successful, None otherwise.
    """
    # PENDING: document this elsewhere. Likely in the readme
    # The VTPK filename is intentionally not timestamped (see create_vtpk).
    # AGOL derives the published service name from this filename, and
    # webmaps embed the resulting URL in their JSON; a stable filename
    # produces a stable URL.

    date_time = datetime.datetime.now().strftime("%Y%m%d%H%M%S")
    item_properties = {
        "title": f"Basemap_{vtpk.stem}_{date_time}",
        "tags": "VTPK",
        "type": "Vector Tile Package",
        "category": "Vector Tile Package",
        "description": description,
        "override": True,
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
        vtpk_item = folder.add(item_properties, vtpk)
        if not vtpk_item:
            print(f"ERROR: Could not upload '{vtpk}'")
            return None

        # Unwrap Job -> Item before any further operations
        vtpk_item = (
            vtpk_item.result() if hasattr(vtpk_item, "result") else vtpk_item
        )

        # Publish. The service name is derived from the VTPK filename
        vtpk_service_item = vtpk_item.publish()

        # Check if the publish operation returned a valid service item
        if vtpk_service_item is None:
            print(f"\u2717 Failed to publish '{vtpk.stem}'. Aborting...")
            return None

        # Update the VTPK item's title to match the VTPK filename
        vtpk_item.update({"title": vtpk.stem})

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
                    print(f"Service '{vtpk.stem}' is ready after "
                          f"{attempt * wait_interval} seconds.")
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

        if itemid:
            search_results = gis.content.search(query=f"id:{itemid}", max_items=1)
            if search_results:
                # PENDING: move comment block to readme
                # AGOL holds an internal lock on a service item for roughly
                # 60-120 seconds after a previous replace_service completes.
                # This lock is not reflected in item.status() - the item reports
                # 'completed' immediately - so there is no way to poll for it.
                # A flat pre-sleep is the most reliable workaround: it ensures
                # the lock has cleared before the first replace attempt, avoiding
                # wasted retries against a server that will reject us regardless.
                pre_replace_wait = 60
                print(f"Waiting {pre_replace_wait}s for AGOL lock to clear "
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
                    if replaced_item:
                        replaced_item.update({"title": vtpk.stem})
                        replaced_item.sharing.sharing_level = SharingLevel.ORG

                    print(
                        f"Successfully published '{vtpk.stem}_{date_time}' "
                        f"in {gis.url}"
                    )
                # If all retries failed, the temp service is left in place and
                # the error has already been printed by replace_service_with_retry.
            else:
                print(f"ItemID '{itemid}' not found. Leaving new item as is.")
                print("\u26A0: Apps that depend on static ItemIDs may break.")
        else:
            # No itemid — fresh publish path
            try:
                vtpk_service_item.update({"title": vtpk.stem})
                vtpk_service_item.sharing.sharing_level = SharingLevel.ORG
                vtpk_item.sharing.sharing_level = SharingLevel.ORG

                print(
                    f"Successfully published fresh layer "
                    f"'{vtpk.stem}' in {gis.url} "
                    f"with new ItemID: {service_id}"
                )
            except Exception as exc:
                print(f"\u26A0 Could not finalize fresh publish for "
                      f"'{vtpk.stem}': {exc}")
                traceback.print_exc()

    except Exception as exc:
        print(f"[ERROR] publish_vtpk failed for '{vtpk.stem}':")
        traceback.print_exc()
        return None


def hosted_file_cleanup(layer_type, gis, targets, protected_ids=frozenset()):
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
        targets (list[dict]): Pattern list from _CLEANUP_TARGETS for this
                              (profile, layer_type). Empty list = no-op.
        protected_ids (set):  Item IDs to preserve regardless of pattern match.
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

        try:
            # Re-fetch by ID before deleting. publish_vtpk may have already
            # deleted this item inline (e.g. the temp service after a successful
            # replace), so the search snapshot can be stale by the time we get here.
            live_item = gis.content.get(item.id)
            if live_item is None:
                print(f"Skipping already-deleted item: {item.title}")
                continue
            live_item.delete(permanent=True)
            print(f"Deleted: {item.title} ({item.type})")
        except Exception as exc:
            print(f"Error deleting item {item.title}: {exc}")


# def _publish_task(cfg, description, gis_map):
#     """Worker wrapper for publish_vtpk, used by the thread pool.

#     Args:
#         cfg (dict):      A VTPK config entry with 'itemid', 'vtpkname',
#                          and 'prof' keys.
#         description str: Description text forwarded to publish_vtpk.
#         gis_map (dict):  Map of profile name -> authenticated GIS object.
#     """
#     gis = gis_map[cfg["prof"]]
#     publish_vtpk(
#         itemid=cfg["itemid"],
#         name=cfg["vtpkname"],
#         description=description,
#         gis=gis,
#     )
#     return cfg["vtpkname"]


# def _cleanup_task(args):
#     """Worker wrapper for hosted_file_cleanup, used by the thread pool.

#     Args:
#         args (tuple): (prof, layer_type, gis, targets, protected_ids)
#     """
#     prof, layer_type, gis, targets, protected_ids = args
#     hosted_file_cleanup(
#         layer_type=layer_type,
#         gis=gis,
#         targets=targets,
#         protected_ids=protected_ids,
#     )
#     return f"{prof}/{layer_type}"


# def run_with_thread_pool(
#         tasks: list,
#         worker_fn: callable,
#         label: str,
#         ):
#     """Submit a list of tasks to a ThreadPoolExecutor and surface any errors.

#     Args:
#         tasks:     Iterable of task arguments passed individually to worker_fn.
#         worker_fn: Callable that accepts a single task argument.
#         label:     Human-readable label used in progress/error messages.
#     """
#     with ThreadPoolExecutor(max_workers=8) as executor:
#         futures = {executor.submit(worker_fn, task): task for task in tasks}
#         for future in as_completed(futures):
#             try:
#                 result = future.result()
#                 print(f"[{label}] Completed: {result}")
#             except Exception as exc:
#                 print(f"[{label}] Task failed: {exc}")

# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    """Main entry point for the vector tile package build and publish script."""

    # Set up default paths
    def_workspace = Path(__file__).parent.resolve()
    configs_path = Path(def_workspace / "config.yaml")

    # Set up argparse
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("--config", default=Path(configs_path),
                    help="Path to config file that has additional settings.")
    ap.add_argument("--workspace", default=def_workspace,
                    help="Workspace project dir.")
    ap.add_argument("--write_to", default=def_workspace.parent / "vtpks",
                    help="Dir where vector tile packages are saved")
    args = ap.parse_args()

    # ---- Load config --------------------------------------------------------
    config_path = Path(args.config).resolve()
    if not config_path.is_file():
        raise RuntimeError(f"Config file not found: {config_path}")
    with config_path.open() as f:
        cfg = yaml.safe_load(f) or {}
    cfg = _resolve_paths(cfg, config_path.parent)

    # ---- Validate config format ---------------------------------------------
    if not _validate_config(cfg):
        raise RuntimeError("Configuration validation failed.")

    # ---- Load values from yaml -----------------------------------------------
    # Fetch yaml config and fail loudly if the config is misconfigured
    try:
        # Fetch shared and individual configurations from the yaml config. Empty dicts if not provided
        shared_configs = cfg["vtpks"].get("shared", {})
        individual_configs = cfg["vtpks"].get("individual", {})

        yaml_config = []
        # Path 1: shared configs (not exclusive, path 2 can also be processed)
        # Used for groups of vector tile packages that share the same configuration
        if shared_configs:

            # NOTE: tileindex is only used as a flag for shared vtpk builds
            profile = shared_configs.get("profile", "agol")
            url = shared_configs.get("url")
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
                    "url": url,
                    "replace_id": replace_id,
                    "description": description,
                })

        # NOTE: PENDING individual vtpk processing

    except Exception as e:
        raise RuntimeError(
            f"Error loading or constructing variables from yaml config: {e}"
        ) from e

    # ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
    # Phase 1: Build vector tile packages
    # ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
    
       
    if shared_configs:
        with _timed("Vector Tile Package processing. Shared config stream"):

             # Step 1.1: Copy network data if necessary (detected if network paths are used) 
            project = Path(shared_configs.get("project"))
            if project.is_absolute() and (project.drive.startswith(r'\\') 
                                        or project.drive.startswith(r'//')):
                # Copy to a local path to avoid network issues and delays
                print(f"\nProject path is on a network drive: {project}. Copying to "
                    f"local path...")
                aprx_name = project.name
                copied_dir = _copy_project(src=project)

                if copied_dir is not None:
                    project = copied_dir / aprx_name

            # Step 1.2: Build unified vector tile index if specified
            # NOTE: This section only runs if a shared tile index is specified
            sharedconfig_flag = cfg["vtpks"]["shared"].get("tileindex", True)
            s_index = Path(args.write_to, "vtpk_data.gdb", "shared_tileindex")
            if sharedconfig_flag:  
                create_tileindex(
                    proj_path=project,
                    map_index=0,
                    out_fc=s_index)

            # Step 1.3: Build vector tile packages
            for item in yaml_config:
                create_vtpk(
                    proj_path=project,
                    map_index=item["map_index"],
                    vtpk=Path(args.write_to, f"{item['vtpk_name']}.vtpk"),
                    tile_index_fc=s_index,
                )

    # # ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
    # # Phase 2: Publish vector tile packages
    # # ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

    # # Step 1: Authenticate a single time using the main thread to avoid
    # # authentication issues that can arise from concurrent logins.
    # if shared_auth and shared_prof:
    #     print(f"\nDetected shared authentication. Authenticating shared "
    #           f"profile: {shared_prof}")
    #     shared_login = get_gis(profile=shared_prof, url=shared_url)
    #     print(f"Shared authentication successful for profile: {shared_prof}")

    # # Step 2: Share vector tile packages using the authenticated shared login
    # if shared_login:    # type: ignore
    #     with _timed("\nSharing vector tile packages"):
    #         for item in yaml_config:
    #             publish_vtpk(
    #                 itemid = item["replace_id"],
    #                 vtpk = Path(args.write_to, f"{item['vtpk_name']}.vtpk"),
    #                 description = item["description"],
    #                 gis = shared_login,
    #                 )
    #             print(f"\u2713 {item["replace_id"]!r} shared successfully.")

    
    # with _timed("Step 2: Authenticate profiles"):
    #     print("Authenticating profiles (main thread)...")
    #     gis_map = {
    #     "agol": get_gis(
    #         profile="agol",
    #         url=AGOL_URL,
    #         verify_cert=True,
    #     ),
    #     "portal": get_gis(
    #         profile="portal",
    #         url=PORTAL_URL,
    #         verify_cert=False,  # Internal portal uses a self-signed cert
    #     ),
    # }
    # print("Authentication successful.\n")

    # ~~~~~~~~~~~~~~~~~~~~~~~~~~ Step 2: Publish ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~#
    # Publish tasks run sequentially. The server can get overloaded if too
    # many publish requests are made at once, causing some to fail.
    # print("Publishing VTPKs...")
    # start_time = time.time()

    # for cfg in AGOL_PUBLISH_CONFIGS:
    #     _publish_task(cfg, DESC, gis_map)

    # for cfg in PORTAL_PUBLISH_CONFIGS:
    #     _publish_task(cfg, DESC, gis_map)

    # print(f"Time lapsed: {(time.time() - start_time) / 60:.2f} minutes.\n")

    # # ~~~~~~~~~~~~~~~~~~~~~~~~~~ Step 3: Cleanup ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~#
    # # Cleanup is additive: items are only deleted if they match a pattern
    # # derived from the publish configs (see _CLEANUP_TARGETS). Unrelated
    # # items in the same AGOL/Portal account are left untouched.
    # print(f"Cleaning up old remote files (up to {MAX_WORKERS} threads)...")
    # start_time = time.time()

    # cleanup_tasks = [
    #     (
    #         prof,
    #         layer_type,
    #         gis_map[prof],
    #         _CLEANUP_TARGETS.get(prof, {}).get(layer_type, []),
    #         # Protect stable service IDs for service types;
    #         # packages need no protection.
    #         _STABLE_SERVICE_IDS[prof] if layer_type == "Vector Tile Layer" else frozenset(),
    #     )
    #     for prof, layer_type in CLEANUP_CONFIGS
    # ]

    # run_with_thread_pool(
    #     tasks=cleanup_tasks,
    #     worker_fn=_cleanup_task,
    #     label="Remote cleanup",
    # )

    # print("Done cleaning up old files.")
    # print(f"Time lapsed: {(time.time() - start_time) / 60:.2f} minutes.\n")


if __name__ == "__main__":
    main()