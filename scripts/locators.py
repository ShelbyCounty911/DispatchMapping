"""
create_locators.py

Builds and publishes ArcGIS address locators for use in dispatch mapping apps.
Requires arcpy and an ArcGIS Pro license.

Workflow:
    1. Copy/download source data into a local staging GDB.
    2. Create or rebuild individual locators (point address, street, POI).
    3. Assemble composite locators from individual ones.
    4. Publish all locators to the enterprise portal.

For full documentation see: https://github.com/ShelbyCounty911/DispatchMapping

By Bruno Blanco for Shelby County 9-1-1 of TN.
Assisted by several Claude, Gemini, Copilot, and Chat GPT models.
"""

import datetime
import os
import shutil
import sys
import tempfile
import time
import threading
import traceback
from contextlib import contextmanager
from itertools import islice
import warnings
import urllib3
from pathlib import Path
import argparse
import yaml

import arcpy
import pandas as pd
from arcgis.gis import GIS
from arcgis.features import FeatureLayer
from reporting import RunReport, format_duration, report_directory

# ---------------------------------------------------------------------------
# Critical parameters — edit as needed
# ---------------------------------------------------------------------------

# Roles for matching roles to field mapping
VALID_ROLES = {"PointAddress", "StreetAddress", "POI", "DistanceMarker"}
SINGLE_SOURCE_TYPES = [".shp", ".gpkg"]

# Trial builds that validate field mappings before real locators are touched
TRIAL_PREFIX = "locator_trial_"
TRIAL_SAMPLE_ROWS = 50
TRIAL_STALE_SECONDS = 3600

# Auth and profile management
AGOL_PROFILE = "agol"
PORTAL_PROFILE = "portal"

# Default dirs & params - no need to change these
TEMP_DIR = os.path.join(os.path.expanduser("~"), "AppData", "Local", "Temp")
arcpy.env.overwriteOutput = True

# ---------------------------------------------------------------------------
# Context manager and small helpers
# ---------------------------------------------------------------------------

@contextmanager
def _timed(label: str):
    """Print how long a block took."""
    start = time.perf_counter()
    try:
        yield
    finally:
        elapsed = time.perf_counter() - start
        print(f"~~~ {label} took {format_duration(elapsed)} ~~~\n", file=sys.stderr)


@contextmanager
def _allow_unverified_partner_request():
    """Context manager to temporarily allow unverified HTTPS requests for partner services."""
    with warnings.catch_warnings():
        warnings.filterwarnings(
            "ignore", category=urllib3.exceptions.InsecureRequestWarning
        )
        yield


def _normalize_url(source: str) -> str:
    """
    Normalize the input URL to avoid issues downstream.

    Args:
        source: incoming URL

    Returns:
        normalized URL as a string
    """
    fixed_source = source

    if str(source).startswith("http") and "rest" in str(source):
        if not str(source)[-2].endswith("/") and not str(source)[-1].isdigit():
            print(f"Warning: source URL of {source!r} does not include "
                  f"the layer index. Going with the default of '0'")
            fixed_source = f"{source}/0"

    return fixed_source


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


def _ensure_gdb(path: Path) -> None:
    """
    Ensures that a File GDB exists for a given dataset/layer path.

    Args:
        path: Path to the dataset/layer for which to ensure a File GDB exists.

    Raises:
        ValueError: If no .gdb folder is found in the given path.

    """
    path_obj = Path(path)

    # Walk up the parents until we find the .gdb directory
    gdb_path = None
    if path_obj.suffix.lower() == ".gdb":
        gdb_path = path_obj
    else:
        for parent in path_obj.parents:
            if parent.suffix.lower() == ".gdb":
                gdb_path = parent
                break

    if not gdb_path:
        raise ValueError(f"No .gdb folder found in path: {path}")

    # Parent directory where the .gdb lives (e.g., ...\Data)
    out_folder = gdb_path.parent
    
    # Name of the geodatabase (e.g., LocatorData or LocatorData.gdb)
    gdb_name = gdb_path.stem  

    # Create parent folder if missing
    os.makedirs(out_folder, exist_ok=True)

    # Check and create GDB if missing
    if not arcpy.Exists(str(gdb_path)):
        arcpy.CreateFileGDB_management(out_folder_path=out_folder, out_name=gdb_name)
        print(f"Created geodatabase: {gdb_path}")


def _release_arcpy_locks() -> None:
    """
    Clear cache and reset ArcPy environment state to help release locks.
    """
    try:
        arcpy.ClearWorkspaceCache_management()
    except Exception:
        pass
    try:
        arcpy.ResetEnvironments()
    except Exception:
        pass


def _delete_locator(locname: str, path: Path) -> bool:
    """Remove a locator's .loc/.loz pair from path.

    Uses arcpy.management.Delete so the whole locator is removed as a unit —
    os.remove on the .loc leaves the .loz orphaned, which then confuses the
    next run's existence check.

    Args:
        locname: Name of the locator
        path: Path to the locator files

    Return
        True if successful
    """
    try:
        if arcpy.Exists(path):
            arcpy.management.Delete(path)
    except Exception as exc:
        print(f"[{locname}] arcpy.Delete failed ({exc}); falling back to os.remove.")

    # Sweep any residue arcpy left behind.
    base = os.path.splitext(path)[0]
    for ext in (".loc", ".loz", ".loc.xml"):
        stray = base + ext
        if os.path.exists(stray):
            try:
                os.remove(stray)
            except OSError as exc:
                print(f"[{locname}] Could not remove '{stray}': {exc}")
                return False
    return True


@contextmanager
def _trial_workspace():
    """Yield a temporary folder for trial builds and always remove it."""
    # Sweep folders stranded by a killed run. The age check protects runs that
    # are still in progress.
    for stale in Path(tempfile.gettempdir()).glob(f"{TRIAL_PREFIX}*"):
        if time.time() - stale.stat().st_mtime > TRIAL_STALE_SECONDS:
            shutil.rmtree(stale, ignore_errors=True)

    workspace = Path(tempfile.mkdtemp(prefix=TRIAL_PREFIX))
    try:
        yield workspace
    finally:
        _release_arcpy_locks()
        shutil.rmtree(workspace, ignore_errors=True)
        if workspace.exists():
            print(f"Warning: Could not fully remove temporary folder: {workspace}")


def _copy_sample(source: Path, dest: Path) -> None:
    """Copy a few rows of a staged feature class or table."""
    oids = []
    with arcpy.da.SearchCursor(str(source), ["OID@"]) as cursor:
        oids = [str(row[0]) for row in islice(cursor, TRIAL_SAMPLE_ROWS)]

    description = arcpy.Describe(str(source))
    where = f"{description.OIDFieldName} IN ({','.join(oids)})" if oids else None
    export = (arcpy.conversion.ExportTable if description.dataType == "Table"
              else arcpy.conversion.ExportFeatures)
    export(str(source), str(dest), where)


def _trial_build(item: dict, folder: Path) -> None:
    """Build one throwaway locator so ArcGIS validates its field mappings."""
    inpath = item["source_path"]
    alt_path = item["alt_source_path"]

    if inpath is None:
        raise ValueError(
            f"No staged path configured for source layer {item['source_layer']!r}."
        )
    if item["role"] not in VALID_ROLES:
        raise ValueError(f"Unexpected locator role: {item['role']!r}")

    mappings = [item["field_mapping"]]
    if alt_path is not None:
        mappings.append(item["alt_name_fieldmap"])
    for mapping in mappings:
        if not isinstance(mapping, dict):
            raise ValueError(
                "Expecting a dict mapping that is maintained in the yaml config "
                "as 'LOCATOR FIELD: incoming_field' for each entry.\n"
                "Examples:\n"
                "FEATURE_ID: nguid\n"
                "STREET_NAME: name\n"
                f"The values provided are: {mapping}."
            )

    folder.mkdir()
    gdb = folder / "trial.gdb"
    arcpy.management.CreateFileGDB(str(folder), gdb.name)

    for path in {inpath, alt_path} - {None}:
        if not arcpy.Exists(str(path)):
            raise ValueError(f"Staged source does not exist: {path}")
        _copy_sample(path, gdb / path.name)

    alt_table = None
    alt_field_mapping = None
    if alt_path is not None:
        alt_table = f"{gdb / alt_path.name} {item['alt_role']}"
        alt_field_mapping = _normalize_field_mapping(
            item["alt_name_fieldmap"], item["alt_role"], item["alt_name"], "secondary")

    arcpy.geocoding.CreateLocator(
        country_code="USA",
        primary_reference_data=f"{gdb / inpath.name} {item['role']}",
        field_mapping=_normalize_field_mapping(
            item["field_mapping"], item["role"], item["source_layer"], "primary"),
        out_locator=str(folder / "trial"),
        language_code="ENG",
        alternatename_tables=alt_table,
        alternate_field_mapping=alt_field_mapping,
    )


def _missing_fields_hint(item: dict) -> str:
    """Name mapped source fields that are absent; ArcGIS does not always say."""
    missing = []
    for mapping_key, path_key in (("field_mapping", "source_path"),
                                  ("alt_name_fieldmap", "alt_source_path")):
        mapping, path = item[mapping_key], item[path_key]
        if not isinstance(mapping, dict) or not path or not arcpy.Exists(str(path)):
            continue
        fields = {field.name for field in arcpy.ListFields(str(path))}
        missing += [f"{path.name}.{src}" for src in mapping.values()
                    if src not in fields]
    return f"\nFields not found in staged data: {', '.join(missing)}" if missing else ""


def _trial_build_locators(locator_data: list[dict]) -> None:
    """
    Trial build every configured locator from a sample of its staged data.

    Args:
        locator_data: locator settings from _parse_locator_config()

    Raises:
        ValueError: listing every locator that ArcGIS could not build.
    """
    errors = []
    with _trial_workspace() as workspace:
        for index, item in enumerate(locator_data):
            try:
                _trial_build(item, workspace / str(index))
            except Exception as exc:
                errors.append(f"[{item['name']}] {exc}{_missing_fields_hint(item)}")

    if errors:
        raise ValueError("Trial locator build failed:\n" + "\n".join(errors))


def _parse_locator_config(
    builds: dict,
    source: dict,
) -> tuple[list[dict], dict[str, Path], list[dict]]:
    """
    Parse the locator sections of the yaml config.

    Args:
        builds: the locators.builds section
        source: the locators.source_data section

    Return:
        (source_data, staged_layers, locator_data)
    """
    # Parse configs for source data downloads/copying
    source_data = []
    for source_group, source_content in source.items():

        from_layer = source_content.get("from")
        to_layer = source_content.get("to")
        where_clause = source_content.get("where_clause")

        source_data.append({
            "from": from_layer,
            "to": to_layer,
            "where_clause": where_clause,
            })

    staged_layers = {
        Path(item["to"]).name: Path(item["to"])
        for item in source_data
    }

    # Parse configs for individual locators
    locator_data = []
    for loc_group, loc_content in builds.items():
        for loc_name, loc_config in loc_content.items():
            # print(f"Locator to build: {loc_name!r} (part of {loc_group!r})")

            loc_source = loc_config.get("source_layer")
            loc_field_mapping = loc_config.get("field_mapping", {})
            loc_role = loc_config.get("role")
            precision = loc_config.get("precision")
            version = loc_config.get("version")

            # Alt name tables if configured
            alt_config = loc_config.get("alt_names")
            alt_name_table = None   # initialize to avoid pylint warnings
            alt_name = None   # initialize to avoid pylint warnings
            alt_fieldmap = None # initialize to avoid pylint warnings
            alt_role = None   # initialize to avoid pylint warnings
            alt_source_path = None

            if alt_config:
                alt_name = alt_config.get("name")
                alt_source = alt_config.get("source")
                alt_type = alt_config.get("type")

                alt_source_path = staged_layers.get(alt_source)
                if alt_source_path is None:
                    raise RuntimeError(
                        f"No staged path configured for alternate name source "
                        f"{alt_source!r}."
                    )

                alt_name = alt_source_path.name
                alt_name_table = f"{alt_source_path} {alt_type}"
                alt_fieldmap = alt_config.get("field_mapping", {})
                alt_role = alt_config.get("type")

            # Append final config values
            locator_data.append({
                "name": loc_name,
                "group": loc_group,
                "source_layer": loc_source,
                "source_path": staged_layers.get(loc_source),
                "field_mapping": loc_field_mapping,
                "role": loc_role,
                "alt_name_table": alt_name_table,
                "alt_name": alt_name,
                "alt_source_path": alt_source_path,
                "alt_name_fieldmap": alt_fieldmap,
                "alt_role": alt_role,
                "precision": precision if precision else "GLOBAL_HIGH",
                "version": version if version else "CURRENT_VERSION",
                "known_good": loc_config.get("known_good"),
                })

    return source_data, staged_layers, locator_data


def _normalize_field_mapping(
    field_mapping: dict,
    locrole: str,
    locsource: str,
    type: str,
) -> list[str]:
    """
    Convert field mapping from simple yaml pairings in a dict to a list with
    each element in either of these formats:
        1. <locator role>.<dest field> <name of locator>.<source field>
        2. <locator role>.<dest field> L0<name of locator>.<source field>
    This format is strictly enforced by Esri and must remain untouched unless
    it is changed at the source.

    Args:
        field_mapping: field map from yaml passed through as a dict
        locrole: role of the locator being built
        locsource: name of locator being built (not the path)
        type: internal arg used to determine whether the field mapping is for
            the primary or alternate table

    Return:
        Normalized field mapping list

    NOTE: Used for both primary and alternate table field mapping
    """
    field_map = []
    if field_mapping:
        if type.lower() in ["primary", "prim", "main"]: # consider making this configurable
            for dest, src in field_mapping.items():
                field_map.append([f"{locrole}.{dest} {locsource}.{src}"])

        if not isinstance(field_mapping, dict):
            print(f"Expecting a dict mapping that is maintained in the yaml "
                f"config as 'LOCATOR FIELD: incoming_field' for each entry.\n"
                f"Examples:\n"
                f"FEATURE_ID: nguid\n"
                f"STREET_NAME: name\n"
                f"The values provided are: {field_mapping}.\n"
                f"Skipping locator creation...")
            return

        elif type.lower() in ["secondary", "sec", "alternate", "alt", "alternative"]:
            for dest, src in field_mapping.items():
                field_map.append([f"{locrole}.{dest} {locsource}.{src}"])

            if not isinstance(field_mapping, dict):
                print(f"Expecting a dict mapping that is maintained in the yaml "
                    f"config as 'LOCATOR FIELD: incoming_field' for each entry.\n"
                    f"Examples:\n"
                    f"FEATURE_ID: nguid\n"
                    f"STREET_NAME: name\n"
                    f"The values provided are: {field_mapping}.\n"
                    f"Skipping locator creation...")
                return

    return field_map


def _fetch_layer_paginated(
    layer: FeatureLayer,
    where_clause: str = "1=1",
    chunk_size: int = 2000,
    delay_between_chunks: float = 1.0,
    max_retries: int = 3,
    return_geometry: bool | None = None,
) -> pd.DataFrame:
    """Fetch features in throttled chunks to strictly honor API rate limits.

    Args:
        layer: FeatureLayer instance to query.
        where_clause: SQL query for filtering server-side.
        chunk_size: Number of records to request per API call.
        delay_between_chunks: Pause (in seconds) between requests to throttle speed.
        max_retries: Number of retries if a 429 rate limit is encountered.
        return_geometry: Whether to request geometry. If omitted, infer it from
            the service metadata.

    Returns:
        Combined pandas DataFrame (or Spatial DataFrame) of all matching features.
    """
    offset = 0
    all_dfs = []

    if return_geometry is None:
        return_geometry = bool(getattr(layer.properties, "geometryType", None))
    
    # print(f"Beginning paginated query (Chunk Size: {chunk_size})...")

    while True:
        # Retry loop for individual chunk requests
        feature_set = None
        for attempt in range(1, max_retries + 1):
            try:
                feature_set = layer.query(
                    where=where_clause,
                    result_offset=offset,
                    result_record_count=chunk_size,
                    return_geometry=return_geometry,
                )
                break  # Query succeeded, break retry loop
            except Exception as exc:
                err_str = str(exc)
                if "429" in err_str or "quota exceeded" in err_str.lower():
                    print(f"[429 Quota Exceeded] Offset {offset}, Attempt {attempt}/{max_retries}.")
                    if attempt == max_retries:
                        raise exc
                    print("Pausing 62 seconds for API quota window reset...")
                    time.sleep(62)
                else:
                    raise exc

        # Process the returned batch
        if not feature_set or not feature_set.features:
            print("No more features returned. Pagination complete.")
            break

        chunk_sdf = feature_set.sdf
        all_dfs.append(chunk_sdf)
        
        num_retrieved = len(feature_set.features)
        print(f"Fetched {num_retrieved} features (Total so far: {offset + num_retrieved})...")

        # If the returned batch is smaller than requested chunk_size, we've hit the end
        if num_retrieved < chunk_size:
            break

        # Increment offset and enforce throttle pause
        offset += num_retrieved
        time.sleep(delay_between_chunks)

    if not all_dfs:
        return pd.DataFrame()

    # Concatenate all chunk dataframes together
    combined_sdf = pd.concat(all_dfs, ignore_index=True)
    return combined_sdf


# PENDING, NOTE: currently unused, but planned
def _check_hosted_layer(profile: str, item_id: str, url: str):
    """Verify that a hosted feature layer exists and is accessible.

    Args:
        profile:  Name of the saved ArcGIS profile to authenticate with.
        item_id:  Portal item ID of the hosted feature layer.

    Returns:
        The portal Item object if found and accessible, otherwise None.
    """
    gis = _get_gis(profile=profile, url=url, verify_cert=True)

    try:
        item = gis.content.get(item_id)
        if "layers" in item:
            for layer in item.layers:
                print(
                    f"Layer to download locally: {layer.properties.name} "
                    f"(Item ID: {item_id})"
                )
            return item
        print(f"Error: no layers found for item ID '{item_id}'.")
    except Exception as exc:
        print(f"Error checking hosted layer '{item_id}': {exc}")
    return None


def _get_local_locator(search_dir: Path, 
                      locname: str) -> tuple[str | None, str | None]:
    """Search *search_dir* recursively for a locator's .loc and .loz files.

    Args:
        search_dir: Root directory to search.
        locname:    Locator name with or without file extension.

    Returns:
        A (loc_path, loz_path) tuple. Either value is None if not found.
    """
    base       = os.path.splitext(locname)[0]
    loc_target = f"{base}.loc"
    loz_target = f"{base}.loz"
    loc_path   = None
    loz_path   = None

    for root, _, files in os.walk(search_dir):
        if loc_target in files:
            loc_path = os.path.join(root, loc_target)
        if loz_target in files:
            loz_path = os.path.join(root, loz_target)
        if loc_path and loz_path:
            break  # found both — no need to keep walking

    return loc_path, loz_path
    
# ---------------------------------------------------------------------------
# Authentication
# ---------------------------------------------------------------------------

def _get_gis(profile: str, url: str, verify_cert: bool = True) -> GIS:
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
    AUTH_TIMEOUT = 30  # Seconds to wait for GIS authentication before giving up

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
    thread.join(timeout=AUTH_TIMEOUT)

    if thread.is_alive():
        raise RuntimeError(
            f"Authentication timed out after {AUTH_TIMEOUT}s for profile '{profile}'. "
            "The profile may be missing or expired. Re-run setup_connections.py "
            "to create or refresh the profile."
        )
    if result["error"] is not None:
        raise RuntimeError(
            f"Authentication failed for profile '{profile}': {result['error']}"
        ) from result["error"]

    return result["gis"]    # type: ignore

# ---------------------------------------------------------------------------
# Core functions
# ---------------------------------------------------------------------------

def fetch_source(
        source: str | Path,
        dest: Path,
        profile: str | None = None,
        where_clause: str = "1=1",
) -> None:
    """
    Fetch source data and output it in a destination dir or layer.
    Dynamically determines what to do based on the args provided.
    
    For example: if 'destination' ends in a folder, write as a shapefile; but
    if it ends in *.gdb\\<layer name>, write to gdb

    Args:
        source: REST endpoint or path where the source data lives
        destination: where the cached data will live
        profile: optional profile to use for authentication if needed
        where_clause: where clause to use for filtering imports. Useful for
            REST sources

    Raises:
        RuntimeError: if the source cannot be fetched or has no matching records
    """
    arcpy.env.overwriteOutput = True

    # PENDING: account for itemids as the source
    # PENDING: account for authentication

    # Defensively create destination gdb if it does not already exist
    _ensure_gdb(dest)

    # ---- Option 1: URL sources ----------------------------------------------
    if str(source).startswith("http") and "rest" in str(source):

        # Quick warning about http
        if not str(source).startswith("https"):
            print(f"Warning: source URL of {source!r} is not secure. "
                f"Be sure to trust the source before continuing")

        fixed_url = _normalize_url(str(source))
        try:
            print(f"Downloading {fixed_url!r} as {dest.stem!r}...")
            # Fetch data in throttled chunks
            with _allow_unverified_partner_request():
                sdf = _fetch_layer_paginated(
                    layer=FeatureLayer(fixed_url),
                    where_clause=where_clause,
                    chunk_size=2000,
                    delay_between_chunks=1.0)

                if not sdf.empty:
                    if "SHAPE" in sdf.columns:
                        if sdf.spatial.name != "SHAPE":
                            sdf.spatial.set_geometry("SHAPE", sr=2274)
                        sdf.spatial.to_featureclass(location=dest)
                    else:
                        sdf.spatial.to_table(location=dest)
        except Exception as exc:
            raise RuntimeError(
                f"Error fetching data from {fixed_url!r}: {exc}") from exc

        if sdf.empty:
            raise RuntimeError(
                f"Query {where_clause!r} returned 0 records from {fixed_url!r}.")
        print(f"{dest.stem!r} successfully downloaded\n")

    # ---- Option 2: Local sources --------------------------------------------
    else:
        source = Path(source)

        # ~~~~ 2.1: File Geodatabase (GDB) ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
        if source.parent.suffix.lower() == ".gdb" and not source.suffix:
            print(f"Copying {source.parent}\\{source.name} as {dest.stem!r}...")

            # Exit early if the source gdb does not exist 
            if not arcpy.Exists(str(source)):
                raise RuntimeError(
                    f"'{source}' does not exist. "
                    "Source data must exist in order to proceed.")
            has_rows = False
            try:
                # Check for rows before replacing the previously staged copy
                with arcpy.da.SearchCursor(
                        str(source), ["OID@"], where_clause or None) as cursor:
                    has_rows = next(iter(cursor), None) is not None

                if has_rows:
                    if arcpy.Exists(str(dest)):
                        arcpy.management.Delete(str(dest))

                    source_data_type = arcpy.Describe(str(source)).dataType
                    if source_data_type == "Table":
                        if where_clause:
                            arcpy.conversion.ExportTable(
                                in_table=str(source),
                                out_table=str(dest),
                                where_clause=where_clause)
                        else:
                            arcpy.management.CopyRows(
                                in_rows=str(source),
                                out_table=str(dest))
                    elif where_clause:
                        arcpy.conversion.ExportFeatures(
                            in_features=str(source),
                            out_features=str(dest),
                            where_clause=where_clause)
                    else:
                        arcpy.management.Copy(
                            in_data=str(source),
                            out_data=str(dest))
            except Exception as exc:
                raise RuntimeError(
                    f"Error copying {source.name!r} to {dest.name!r}: {exc}"
                ) from exc

            if not has_rows:
                raise RuntimeError(
                    f"Query {where_clause!r} returned 0 records from '{source}'.")
            print(f"Successfully copied {dest.stem!r}\n")

        # ~~~~ 2.2: Single file types ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
        elif source.suffix in SINGLE_SOURCE_TYPES:
            print(f"{source!r} has an accepted file type. BUT this feature "
                  "has not yet been implemented. Exciting early... ")
            sys.exit(1)
            # NOTE, PENDING BRANCH: remember that pandas by itself does not
            # handle file types dynamically. Consider using polars

        # ~~~~ 2.3 Reject unsupported local file types ~~~~~~~~~~~~~~~~~~~~~~~~
        else:
            raise RuntimeError(
                f"{source!r} is a Path object, but it could not be "
                f"verified successfully. Expecting either a URL or a path "
                f"that includes the file type or the gdb and layer name.")


def create_individual_loc(
        inpath: Path,
        outpath: Path,
        field_mapping: list[str],
        locrole: str,
        alt_name_table: str | None = None,
        alt_field_mapping: list[str] | None = None,
        precision: str = "GLOBAL_HIGH",
        version: str = "CURRENT_VERSION",
        ) -> bool:
    """
    Create an individual locator.

    Args:
        inpath: path of data used to create the locator. Currently only accepts
            one source, but may be expanded later for multirole locators.
            NOTE: typehint would change to a list/dict of paths
        outpath: full path to created locator including the file type
        field_mapping: curated list of field mapping that was normalized by
            _normalize_field_mapping()
        locrole: role of the locator being built
        alt_name_table [Optional]: string in the following format (required by 
            Esri): <full path or url to alt names table> <alt name table role>
        alt_field_mapping [Optional]: curated list of field mapping that 
            was normalized by _normalize_field_mapping()
        precision [Optional]: search precision. Defaults to GLOBAL_HIGH
        version [Optional]: version of locator. Defaults to CURRENT_VERSION.
            Added to support backwards compatibility
    Return:
        True if successfully run
    """
    if locrole not in VALID_ROLES:
        print(f"[{outpath}] Unexpected locator role: {locrole!r}")
        return False

    if not arcpy.Exists(inpath):
        print(f"[{outpath}] Reference data missing: {inpath}\n"
            "  The source layer was not staged. Check step 1.")
        return False

    print(f"[{outpath.name}] Creating {locrole} locator at '{outpath.parent}'...")

    # Quick safeguard to catch configuration issues with alt name tables
    if alt_name_table is None != alt_field_mapping is None:
        print(f"Skipping locator creation for {outpath.name!r} due to invalid parameters. "
              f"Alternate name tables must be provided with the corresponding field mapping and viceversa. "
              f"Current values are:\n"
              f"- Alternate names table: {alt_name_table!r}\n"
              f"- Alternate names field mapping: {alt_field_mapping!r}")
        exit(code=1)

    try:
        _release_arcpy_locks()
        arcpy.geocoding.CreateLocator(
            country_code="USA",
            primary_reference_data=f"{str(inpath)} {locrole}",
            field_mapping=field_mapping,
            out_locator=outpath,
            language_code="ENG",
            alternatename_tables=alt_name_table,
            alternate_field_mapping=alt_field_mapping,
            precision_type=precision,       # type: ignore
            version_compatibility=version,  # type: ignore
        )
    except arcpy.ExecuteError:
        print(f"[{outpath}] ArcPy error:\n{arcpy.GetMessages(2)}")
        return False
    except Exception as exc:
        print(f"[{outpath}] Unexpected error: {exc}")
        return False
    finally:
        _release_arcpy_locks()
        # Clean up temporary string fields
        temp_fields = [f.name for f in arcpy.ListFields(str(inpath)) 
                       if f.name.endswith("_str_temp")]
        if temp_fields:
            try:
                arcpy.management.DeleteField(str(inpath), temp_fields)
            except Exception:
                pass

    built_loc, built_loz = _get_local_locator(outpath.parent, outpath.stem)
    if not (built_loc and built_loz):
        print(f"\u26A0 [{outpath}] Build reported success but .loc/.loz pair "
              f"is incomplete.")
        return False

    print(f"[{outpath.name}] created.\n")
    return True


def create_composite_loc(
    locpath: Path,
    participants: list[tuple[Path, str]],
) -> bool:
    """Assemble a composite locator from individual locators.

    A composite stores paths to its participants, so build it only after they
    have their final names. The composite itself can be renamed safely.

    Field map handling depends on the participants' roles:
      * all ADDRESS_ROLES -> explicit map over ADDRESS_SEARCH_FIELDS, which is
        what lets Subregion display as "County".
      * all one non-address role (e.g. POI) -> in_field_map omitted so the tool
        derives it. POI exposes a different search-field vocabulary than the
        address roles, and an address-shaped map will not bind to it.
      * mixed roles -> refused; see the note in the error text.

    Args:
        locpath:      Full path to output locator.
        participants: Ordered (loc_path, role) pairs.

    Returns:
        True if the composite exists on return.
    """

    # Search fields a composite exposes. Identical for every participant role —
    # PointAddress, StreetAddress, DistanceMarker and POI all present these ten.
    # Do not confuse these with the build-time field names CreateLocator takes
    # (POI.PLACE_NAME, PointAddress.HOUSE_NUMBER, and so on); a POI locator's 
    # place name feeds the composite's Address slot.
    COMPOSITE_SEARCH_FIELDS = [
        ("Address",      "Address",      100),
        ("Address2",     "Address2",     100),
        ("Address3",     "Address3",     100),
        ("Neighborhood", "Neighborhood",  50),
        ("City",         "City",          50),
        ("Subregion",    "County",        25),
        ("Region",       "State",         25),
        ("Postal",       "Postal",        20),
        ("PostalExt",    "PostalExt",     20),
        ("CountryCode",  "CountryCode",  100),
    ]

    if len(participants) < 2:
        print(f"[{locpath}] At least 2 locators required; {len(participants)} given.")
        return False

    paths = [p for p, _ in participants]
    roles = [r for _, r in participants]

    bad = set(roles) - VALID_ROLES
    if bad:
        print(f"[{locpath}] Unsupported role(s): {sorted(bad)}")
        return False

    for loc in paths:
        if not arcpy.Exists(loc):
            print(f"[{locpath}] Missing input locator: {loc}")
            return False

    # WARNING — 14-char reference name truncation:
    # ArcGIS caps participant reference names at 14 chars and requires them to
    # be unique AFTER truncation. A collision may not raise; the composite can
    # bind to the wrong participant and fail later as "cannot open locator".
    # Put the distinguishing token early in the name (MLGW_Units_PointAddress,
    # not PointAddress_MLGW_Units).
    ref_names = [os.path.splitext(os.path.basename(p))[0][:14] for p in paths]
    if len(set(ref_names)) != len(ref_names):
        dupes = {n for n in ref_names if ref_names.count(n) > 1}
        print(f"[{locpath}] Ref names collide after truncation: {sorted(dupes)}")
        return False

    kwargs = {
        "in_address_locators": ";".join(
            f"{p} {r}" for p, r in zip(paths, ref_names)
        ),
        "out_composite_address_locator": locpath,
    }

    field_parts = []
    for out_field, alias, length in COMPOSITE_SEARCH_FIELDS:
        # Sources identify a participant by PATH, not by its 14-char ref name.
        sources = ",".join(
            f"{p},{out_field},0,{length}" for p in paths
        )
        header = (
            f'{out_field} "{alias}" true true false '
            f"{length} Text 0 0,First,#"
        )
        field_parts.append(f"{header},{sources}")

    kwargs["in_field_map"] = ";".join(field_parts)

    try:
        _release_arcpy_locks()
        arcpy.geocoding.CreateCompositeAddressLocator(**kwargs)
    except arcpy.ExecuteError:
        print(f"[{locpath}] ArcPy error:\n{arcpy.GetMessages(2)}")
        return False
    except Exception as exc:
        print(f"[{locpath}] Unexpected error: {exc}")
        return False
    finally:
        _release_arcpy_locks()

    # print(f"[{locpath}] Composite created: {locpath}")
    return True


def _locator_opens(path: Path) -> bool:
    """Confirm that a newly built locator can be loaded."""
    try:
        arcpy.geocoding.Locator(str(path))
        return True
    except Exception as exc:
        print(f"[{path.name}] Built locator cannot be opened: {exc}")
        return False
    finally:
        _release_arcpy_locks()


def _check_known_good(path: Path, sample: str) -> bool:
    """Geocode an optional sample against the complete staged locator."""
    if not isinstance(sample, str):
        print(f"Warning: [{path.name}] known_good must be a string.")
        return False
    if not sample.strip():
        return True

    try:
        candidates = arcpy.geocoding.Locator(str(path)).geocode(sample, False)
    except Exception as exc:
        print(f"Warning: [{path.name}] Could not geocode known_good {sample!r}: {exc}")
        return False
    finally:
        _release_arcpy_locks()

    if not candidates:
        print(f"Warning: [{path.name}] No match for known_good {sample!r}; "
              "check the sample for a typo.")
        return False

    candidate = candidates[0]
    score = candidate.get("Score")
    confidence = score if score is not None else "unavailable"
    print(f"[{path.name}] known_good {sample!r} matched "
          f"{candidate.get('Match_addr', 'a candidate')!r}; "
          f"confidence score: {confidence}")
    return True


def _promote_locator(staged: Path, final: Path) -> bool:
    """Replace the old locator with a validated timestamped build."""
    if _delete_locator(locname=final.name, path=final):
        try:
            arcpy.management.Rename(str(staged), str(final))
            return True
        except Exception as exc:
            print(f"[{final.name}] Rename failed: {exc}")
        finally:
            _release_arcpy_locks()
    print(f"Warning: [{final.name}] Not replaced. The new build is kept at {staged} "
          f"until the next run.")
    return False


def _sweep_staged_locators(write_to: Path, names: list[str]) -> None:
    """Remove timestamped builds left over from an earlier run."""
    for name in names:
        # Match on any file, since a killed build may leave no .loc behind
        for stem in {p.name.split(".", 1)[0] for p in write_to.glob(f"{name}_*")}:
            stamp = stem.removeprefix(f"{name}_")
            if len(stamp) == 14 and stamp.isdigit():
                _delete_locator(locname=stem, path=write_to / f"{stem}.loc")


def _build_locators(
    locator_data: list[dict], builds: dict, write_to: Path
) -> bool | None:
    """
    Build individual then composite locators under timestamped names, replacing
    each old locator only after its new build succeeds.

    Args:
        locator_data: locator settings from _parse_locator_config()
        builds: the locators.builds config section
        write_to: folder where locators are saved

    Return:
        True if every locator was built and replaced, False for a build error,
        or None if a known-good sample could not be verified.
    """
    stamp = datetime.datetime.now().strftime("%Y%m%d%H%M%S")

    # ---- Create individual locators -----------------------------------------
    with _timed("Individual locators"):
        staged = []     # (timestamped path, final path)
        complete = False
        try:
            for item in locator_data:
                new = write_to / f"{item['name']}_{stamp}.loc"
                final = write_to / f"{item['name']}.loc"
                staged.append((new, final))

                # Normalize field mapping
                prim_fieldmap = _normalize_field_mapping(
                    field_mapping=item["field_mapping"],
                    locrole=item["role"],
                    locsource=item["source_layer"],
                    type="primary")
                alt_fieldmap = _normalize_field_mapping(
                    field_mapping=item["alt_name_fieldmap"],
                    locrole=item["alt_role"],
                    locsource=item["alt_name"],
                    type="secondary")

                built = create_individual_loc(
                    inpath=item["source_path"],
                    outpath=new,
                    field_mapping=prim_fieldmap,
                    locrole=item["role"],
                    alt_name_table=item["alt_name_table"],
                    alt_field_mapping=alt_fieldmap
                    )
                if not (built and _locator_opens(new)):
                    return False
                sample = item.get("known_good")
                if sample is not None and not _check_known_good(new, sample):
                    return None
            complete = True
        finally:
            if not complete:
                for new, _ in staged:
                    _delete_locator(locname=new.name, path=new)

        for new, final in staged:
            if not _promote_locator(new, final):
                return False

    # ---- Create composite locators ------------------------------------------
    with _timed("Composite locator creation"):
        for group, content in builds.items():
            if len(content) < 2:
                print(f"Skipping composite locator creation for {group!r} "
                    f"because more than one locator is needed to create "
                    f"a composite. {len(content)!r} was provided.")
                continue

            new = write_to / f"{group}_{stamp}.loc"
            complete = False
            try:
                complete = create_composite_loc(
                    locpath=new,
                    participants=[
                        (write_to / f"{name}.loc", config["role"])
                        for name, config in content.items()
                    ],
                ) and _locator_opens(new)
            finally:
                if not complete:
                    _delete_locator(locname=new.name, path=new)

            if not (complete and _promote_locator(new, write_to / f"{group}.loc")):
                return False
            print(f"Successfully created {group!r}\n")

    return True


def publish_locator(
    locname: str,
    locdata: str,
    profile: str,
    portal_url: str,
    server_url: str,
    desc: str | None = None,
    batchsize: int = 1000,
    max_result_size: int = 5,
    sharing: str = "ORG",
    hosted_folder: str = "Locators",
) -> bool:
    """Stage, upload, and share an address locator to the enterprise portal.

    Steps performed:
        1. Create a geocode service definition draft (.sddraft).
        2. Stage the draft into a service definition (.sd).
        3. Sign arcpy into the portal using the saved profile.
        4. Upload the .sd file to the server.
        5. Share the published item at the requested sharing level.
        6. Clean up temporary .sddraft and .sd files.

    Args:
        locname:       Name to publish the service under.
        locdata:       Full path to the local .loc file to publish.
        profile:       Saved portal profile name for authentication.
        desc:          Service summary description.
        batchsize:     Maximum and suggested batch geocoding size.
        sharing:       Sharing level (e.g. 'ORG', 'PUBLIC', 'PRIVATE').
        hosted_folder: Portal folder to move the item into after publishing.
    """
    sddraft_path = os.path.join(TEMP_DIR, f"{locname}.sddraft")
    sd_path      = os.path.join(TEMP_DIR, f"{locname}.sd")
    
    gis = _get_gis(
        profile=profile, 
        url=portal_url,
        verify_cert=True)

    try:
        # Step 1 — create service definition draft
        arcpy.CreateGeocodeSDDraft(
            loc_path=locdata,
            out_sddraft=sddraft_path,
            service_name=locname,
            server_type="ARCGIS_SERVER",
            copy_data_to_server=True,
            folder_name=hosted_folder,
            summary=desc,
            max_result_size=max_result_size,
            max_batch_size=batchsize,
            suggested_batch_size=batchsize,
            overwrite_existing_service=True,
        )

        # Step 2 — remove stale .sd file if present, then stage
        if os.path.exists(sd_path):
            try:
                os.remove(sd_path)
                print(f"Removed existing service definition: {sd_path}")
            except PermissionError:
                print(f"Warning: Could not delete '{sd_path}' — it may be in use.")
                raise

        arcpy.server.StageService(sddraft_path, sd_path)

        # Step 3 — authenticate arcpy against the portal (using profile)
        arcpy.SignInToPortal(portal_url=portal_url)

        # Step 4 — upload the staged service definition
        arcpy.UploadServiceDefinition_server(
            in_sd_file=sd_path,
            in_server=server_url,
        )
        print(f"\u2713 Service definition uploaded successfully for {locname!r}.")

    except arcpy.ExecuteError:
        print(f"ArcPy Execution Error for '{locname}':\n{arcpy.GetMessages(2)}")
        raise

    finally:
        # Step 6 — clean up temporary files regardless of outcome
        time.sleep(1)
        for tmp in (sddraft_path, sd_path):
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except PermissionError:
                    print(f"Warning: Could not delete temp file '{tmp}'.")

    # Step 5 — find the published item and apply sharing / folder settings
    try:
        item = None
        max_attempts = 5

        for attempt in range(1, max_attempts + 1):
            results = gis.content.search(
                f"title:{locname}", item_type="Geocode Service", max_items=10
            )
            if results:
                item = results[0]
                if len(results) > 1:
                    print(
                        f"Warning: {len(results)} services named '{locname}' found; "
                        "using the first match."
                    )
                break
            wait = min(5, attempt)
            print(
                f"Service not yet visible. Retrying in {wait}s "
                f"(attempt {attempt}/{max_attempts})..."
            )
            time.sleep(wait)

        if item is None:
            raise RuntimeError(
                f"'{locname}' not found after {max_attempts} attempts. "
                "Manual configuration may be required."
            )

        # Check existing folders for the current user
        user_folders = gis.users.me.folders
        folder_names = [folder.name for folder in user_folders]

        if hosted_folder not in folder_names:
            gis.content.create_folder(hosted_folder)
            print(f"Created new hosted folder: {hosted_folder!r}")

        # Move to hosted folder if necessary
        moved = True
        try:
            item.move(hosted_folder)
            # print(f"Item moved to folder '{hosted_folder}'.")
        except Exception as folder_exc:
            print(f"Warning: Could not move item to folder: {folder_exc}")
            moved = False

        item.sharing.sharing_level = sharing
        print(f"\u2713 Locator '{locname}' published and shared successfully.\n")
        return moved

    except Exception as exc:
        print(
            f"Error during sharing for '{locname}' "
            f"({type(exc).__name__}): {exc}"
        )
        traceback.print_exc()
        raise


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def _parse_args() -> argparse.Namespace:
    """Read the command line. Defaults are relative to this script's folder."""
    def_workspace = Path(__file__).parent.resolve()

    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("--config", default=def_workspace / "config.yaml",
                    help="Path to config file that has additional settings.")
    ap.add_argument("--workspace", default=def_workspace,
                    help="Workspace project dir.")
    ap.add_argument("--write_to", default=def_workspace.parent / "locators",
                    help="Dir where locators are saved")
    return ap.parse_args()


def _load_config(config_path: Path) -> dict:
    """Read the YAML config and resolve its relative paths."""
    if not config_path.is_file():
        raise RuntimeError(f"Config file not found: {config_path}")
    with config_path.open() as f:
        cfg = yaml.safe_load(f) or {}
    return _resolve_paths(cfg, config_path.parent)


def _portal_settings(cfg: dict) -> dict:
    """Return the publish_locator() connection arguments, or fail if unset."""
    authentication = cfg.get("authentication", {}) or {}
    profiles = authentication.get("profiles", {}) or {}
    portal_profile = authentication.get("portal_profile", PORTAL_PROFILE)
    portal_url = profiles.get(portal_profile)
    if isinstance(portal_url, dict):
        portal_url = portal_url.get("url")
    server_url = authentication.get("portal_server_url")
    if (
        not isinstance(portal_url, str)
        or not isinstance(server_url, str)
        or "REPLACE_ME" in portal_url + server_url
    ):
        raise RuntimeError(
            f"Configure authentication.profiles.{portal_profile} and "
            "authentication.portal_server_url before publishing locators."
        )

    return {
        "profile": portal_profile,
        "portal_url": portal_url,
        "server_url": server_url,
    }


def _fetch_all_sources(source_data: list[dict]) -> None:
    """Copy or download every source into the staging GDB."""
    # fetch_source raises on failure or empty results, which stops the run
    for item in source_data:
        fetch_source(
            source=item["from"],
            dest=Path(item["to"]),
            where_clause=item.get("where_clause") or "1=1",
        )


def _build_and_record(
    locator_data: list[dict], builds: dict, write_to: Path, report: RunReport
) -> bool:
    """
    Build and swap in the new locators, recording the outcome.

    Returns:
        True if it is safe to publish. False if a known-good check failed.

    Raises:
        RuntimeError: If the build fails.
    """
    try:
        build_result = _build_locators(locator_data, builds, write_to)
    except Exception:
        report.record("Build locators", "failure", "See the process output for details.")
        raise
    if build_result is None:
        print("Warning: Known-good locator check failed; existing locators were "
              "not replaced and nothing was published.")
        report.record("Build locators", "warning",
                      "Known-good check failed; existing locators were not replaced or published.")
        return False
    if not build_result:
        report.record("Build locators", "failure", "Nothing was published.")
        raise RuntimeError("Locator build failed; nothing was published.")
    report.record("Build locators", "success")
    return True


def _publish_all(
    builds: dict, write_to: Path, portal: dict, report: RunReport
) -> None:
    """Publish every composite locator, attempting all before reporting failure."""
    failed = []
    for group, members in builds.items():
        try:
            with report.step(f"Publish locator {group}"):
                moved = publish_locator(
                    locname=group,
                    locdata=str(write_to / f"{group}.loc"),
                    desc=f"Composite locator containing: {', '.join(members)}",
                    **portal,
                )
            if moved is False:
                report.record(f"Move locator {group}", "warning",
                              "Published, but could not move to the hosted folder.")
        except Exception as exc:
            print(
                f"Failed to publish locator '{group}' "
                f"({type(exc).__name__}): {exc}"
            )
            traceback.print_exc()
            failed.append(group)

    if failed:
        raise RuntimeError("One or more locator publications failed.")


def _run_workflow(cfg: dict, write_to: Path, report: RunReport) -> None:
    """The locator workflow from start to finish, in the order it runs."""
    # 1. Check the config before doing any slow work
    portal = _portal_settings(cfg)
    try:
        builds = cfg["locators"]["builds"]
        sources = cfg["locators"]["source_data"]
    except Exception as e:
        raise RuntimeError(
            f"Error loading or constructing variables from yaml config: {e}"
        ) from e
    if not builds:
        report.record("Locator configuration", "warning",
                      "No locator builds are configured.")
    source_data, _, locator_data = _parse_locator_config(builds, sources)

    # 2. Clear anything a killed or failed run left in the output folder
    _sweep_staged_locators(
        write_to, [item["name"] for item in locator_data] + list(builds))

    # 3. Stage the source data
    with report.step("Source data fetching"), _timed("Source data fetching"):
        _fetch_all_sources(source_data)

    # 4. Trial build everything before replacing or publishing any locators
    with report.step("Trial locator builds"), _timed("Trial locator builds"):
        _trial_build_locators(locator_data)

    # 5. Build and swap in the new locators; stop here if not safe to publish
    if not _build_and_record(locator_data, builds, write_to, report):
        return

    # 6. Publish
    with _timed("Publish locators"):
        _publish_all(builds, write_to, portal, report)


def main() -> None:
    # All paths and settings come from the command line and the YAML config,
    # which keeps the script itself as agnostic as possible.
    args = _parse_args()
    config_path = Path(args.config).resolve()
    cfg = _load_config(config_path)

    # RunReport writes the dashboard summary when the block exits, even on error
    with RunReport(report_directory(cfg, config_path),
                   "locators", "build and publish") as report:
        _run_workflow(cfg, Path(args.write_to), report)


if __name__ == "__main__":
    main()