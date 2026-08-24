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
"""

import os
import time
import threading
from contextlib import contextmanager
import warnings
import urllib3
from pathlib import Path
from typing import Optional
from arcgis.features import FeatureLayer

import arcpy
import pandas as pd
from arcgis.gis import GIS


# ---------------------------------------------------------------------------
# Critical parameters — edit as needed
# ---------------------------------------------------------------------------

# Default dirs
ROOT_DIR = r"C:\Automation\DispatchMapping"

# Auth and profile management
AGOL_PROFILE = "agol"
PORTAL_PROFILE = "portal"
AGOL_URL = "https://www.arcgis.com"
ENTERPRISE_URL = "https://arcgis.shelbycounty911.org"

# ---------------------------------------------------------------------------
# Derived params — do not edit below this line unless necessary
# ---------------------------------------------------------------------------

# Roles for matching roles to field mapping
VALID_ROLES = {"PointAddress", "StreetAddress", "POI", "DistanceMarker"}

LOCATOR_DIR = os.path.join(ROOT_DIR, "Locators")
LOC_DATA_DIR = os.path.join(LOCATOR_DIR, "Data")
STAGING_GDB  = os.path.join(LOC_DATA_DIR, "LocatorData.gdb")
TEMP_DIR     = os.path.join(os.path.expanduser("~"), "AppData", "Local", "Temp")

SSAP_LAYER_NAME = "AddressPoints"
RCL_LAYER_NAME  = "RoadCenterlines"
DIST_LAYER_NAME = "DistanceMarkers"
MLGW_LAYER_NAME = "MLGW_Unit"

# Local locator names (drive the .loc/.loz filenames on disk). Update as needed
LOC_GENERAL_COMPOSITE  = "Composite_General"
LOC_DISTMRK_COMPOSITE  = "Composite_DistMarkers"
LOC_RAILPOSTS          = "POI_Railposts"
# LOC_MLGW               = "PointAddress_MLGW_Unit"

# Published service names — these become part of the service URL.
# Do NOT rename without coordinating with consuming applications.
SVC_GENERAL  = "Composite_General"
SVC_DISTMRKS = "POI_DistanceMarkers"
SVC_MLGW     = "PointAddress_MLGWUnits"

# ---------------------------------------------------------------------------
# Field mappings
# ---------------------------------------------------------------------------

# Search fields a composite exposes. Identical for every participant role —
# PointAddress, StreetAddress, and POI all present these ten, confirmed from
# the field list in ERROR 003648. Do not confuse these with the build-time
# field names CreateLocator takes (POI.PLACE_NAME, PointAddress.HOUSE_NUMBER,
# and so on); a POI locator's place name feeds the composite's Address slot.

# Primary locators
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

SSAP_FIELD_MAPPING = [
    'PointAddress.FEATURE_ID AddressPoints.OBJECTID',
    'PointAddress.HOUSE_NUMBER AddressPoints.STNUM',
    'PointAddress.STREET_PREFIX_DIR AddressPoints.PREDIR',
    'PointAddress.STREET_PREFIX_TYPE AddressPoints.PRETYPE',
    'PointAddress.STREET_NAME AddressPoints.NAME',
    'PointAddress.STREET_SUFFIX_TYPE AddressPoints.TYPE',
    'PointAddress.STREET_SUFFIX_DIR AddressPoints.SUFDIR',
    'PointAddress.FULL_STREET_NAME AddressPoints.ADDRESS',
    'PointAddress.SUB_ADDRESS_UNIT AddressPoints.UNIT_NUM',
    'PointAddress.SUB_ADDRESS_UNIT_TYPE AddressPoints.UNIT_TYPE',
    'PointAddress.SUB_ADDRESS_LEVEL AddressPoints.FLOOR',
    'PointAddress.SUB_ADDRESS_BUILDING_UNIT AddressPoints.BUILDING',
    'PointAddress.CITY AddressPoints.CITY',
    'PointAddress.SUBREGION AddressPoints.COUNTY',
    'PointAddress.REGION_ABBR AddressPoints.STATE',
    'PointAddress.POSTAL AddressPoints.ZIP',
]

RCL_FIELD_MAPPING = [
    'StreetAddress.FEATURE_ID RoadCenterlines.OBJECTID',
    'StreetAddress.HOUSE_NUMBER_FROM_LEFT RoadCenterlines.L_F_ADD',
    'StreetAddress.HOUSE_NUMBER_TO_LEFT RoadCenterlines.L_T_ADD',
    'StreetAddress.HOUSE_NUMBER_FROM_RIGHT RoadCenterlines.R_F_ADD',
    'StreetAddress.HOUSE_NUMBER_TO_RIGHT RoadCenterlines.R_T_ADD',
    'StreetAddress.STREET_PREFIX_DIR RoadCenterlines.PREDIR',
    'StreetAddress.STREET_PREFIX_TYPE RoadCenterlines.PRETYPE',
    'StreetAddress.STREET_NAME RoadCenterlines.NAME',
    'StreetAddress.STREET_SUFFIX_TYPE RoadCenterlines.TYPE',
    'StreetAddress.STREET_SUFFIX_DIR RoadCenterlines.SUFDIR',
    'StreetAddress.CITY_LEFT RoadCenterlines.CITY_L',
    'StreetAddress.CITY_RIGHT RoadCenterlines.CITY_R',
    'StreetAddress.SUBREGION_LEFT RoadCenterlines.COUNTY_L',
    'StreetAddress.SUBREGION_RIGHT RoadCenterlines.COUNTY_R',
    'StreetAddress.REGION_ABBR_LEFT RoadCenterlines.STATE_L',
    'StreetAddress.REGION_ABBR_RIGHT RoadCenterlines.STATE_R',
    'StreetAddress.POSTAL_LEFT RoadCenterlines.ZIP_L',
    'StreetAddress.POSTAL_RIGHT RoadCenterlines.ZIP_R',
]

# Distance Markers
# IMPORTANT: The L0 here is required for the field mapping to work
DM_ALT_FIELD_MAPPING = [
    'AlternateStreetName.STREET_NAME_JOIN_ID L0DistanceMarker_AltNames.nguid',
    'AlternateStreetName.STREET_NAME L0DistanceMarker_AltNames.name']

DM_HWYMM_FIELD_MAPPING = [
    'DistanceMarker.FEATURE_ID HwyMileMarkers.nguid',
    'DistanceMarker.DISTANCE HwyMileMarkers.dm_value',
    'DistanceMarker.DISTANCE_UNIT HwyMileMarkers.dm_unit',
    'DistanceMarker.STREET_NAME HwyMileMarkers.dm_rte']
DM_RAIL_FIELD_MAPPING = [
    'DistanceMarker.FEATURE_ID Railposts.nguid',
    'DistanceMarker.DISTANCE Railposts.dm_value',
    'DistanceMarker.DISTANCE_UNIT Railposts.dm_unit',
    'DistanceMarker.STREET_NAME Railposts.dm_rte']
DM_RIVER_FIELD_MAPPING = [
    'DistanceMarker.FEATURE_ID RiverMileMarkers.nguid',
    'DistanceMarker.DISTANCE RiverMileMarkers.dm_value',
    'DistanceMarker.DISTANCE_UNIT RiverMileMarkers.dm_unit',
    'DistanceMarker.STREET_NAME RiverMileMarkers.dm_rte']

# MLGW
MLGW_FIELD_MAPPING = [
    'PointAddress.FEATURE_ID MLGW_Unit.OBJECTID',
    'PointAddress.HOUSE_NUMBER MLGW_Unit.stnum',
    'PointAddress.STREET_PREFIX_DIR MLGW_Unit.predir',
    'PointAddress.STREET_PREFIX_TYPE MLGW_Unit.pretype',
    'PointAddress.STREET_NAME MLGW_Unit.name',
    'PointAddress.STREET_SUFFIX_TYPE MLGW_Unit.type',
    'PointAddress.STREET_SUFFIX_DIR MLGW_Unit.sufdir',
    'PointAddress.FULL_STREET_NAME MLGW_Unit.address',
    'PointAddress.SUB_ADDRESS_UNIT MLGW_Unit.unit_num',
    'PointAddress.SUB_ADDRESS_UNIT_TYPE MLGW_Unit.unit_type',
    'PointAddress.SUB_ADDRESS_LEVEL MLGW_Unit.floor',
    'PointAddress.SUB_ADDRESS_BUILDING_UNIT MLGW_Unit.building',
    'PointAddress.CITY MLGW_Unit.city',
    'PointAddress.SUBREGION MLGW_Unit.county',
    'PointAddress.REGION_ABBR MLGW_Unit.state',
    'PointAddress.POSTAL MLGW_Unit.zip',
    'PointAddress.POSTAL_EXT MLGW_Unit.zip4',
]

# ---------------------------------------------------------------------------
# Context manager
# ---------------------------------------------------------------------------

@contextmanager
def _allow_unverified_partner_request():
    """Silence InsecureRequestWarning for the duration of the block.

    Cause is known and outside our control: this item is shared from another
    AGOL org via collaboration, so its service lives on that org's instance
    (services1.arcgis.com/<their org id>). The arcgis library keeps one
    connection per server and builds a fresh one for a foreign server without
    inheriting verify_cert from the GIS, so from_layer() issues unverified
    requests per page. Confirmed with arcgis 2.4.3: verify_cert is True on
    gis._con and on layer._con (which is the same object), yet the paging
    requests still warn.

    Scoped deliberately — do NOT move this to module level or use
    urllib3.disable_warnings(), which would also hide unverified requests to
    our own portal, where an SSL warning WOULD indicate a real problem.
    """
    with warnings.catch_warnings():
        warnings.filterwarnings(
            "ignore", category=urllib3.exceptions.InsecureRequestWarning
        )
        yield

# ---------------------------------------------------------------------------
# Authentication
# ---------------------------------------------------------------------------

def get_gis(profile: str, url: str, verify_cert: bool = True) -> GIS:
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
        )

    return result["gis"]    # type: ignore


# ---------------------------------------------------------------------------
# Helper utilities
# ---------------------------------------------------------------------------

def _ensure_gdb(gdb_path: str) -> None:
    """Create a file GDB at *gdb_path*, including its parent folder.

    CreateFileGDB requires out_folder_path to exist already and will not
    create intermediate directories — a missing parent surfaces as
    ERROR 000732 ("Dataset ... does not exist or is not supported"), which
    reads like a problem with the GDB rather than the folder.
    """
    folder = os.path.dirname(gdb_path)
    name   = os.path.basename(gdb_path)

    os.makedirs(folder, exist_ok=True)

    if not arcpy.Exists(gdb_path):
        arcpy.CreateFileGDB_management(folder, name)
        print(f"Created geodatabase: {gdb_path}")


def _release_arcpy_locks() -> None:
    """Clear cache and reset ArcPy environment state to help release locks."""
    try:
        arcpy.ClearWorkspaceCache_management()
    except Exception:
        pass
    try:
        arcpy.ResetEnvironments()
    except Exception:
        pass
    arcpy.env.overwriteOutput = True


def locator_path(locname: str) -> str:
    """Full path to a locator's .loc file in LOCATOR_DIR."""
    return os.path.join(LOCATOR_DIR, f"{locname}.loc")


def _delete_locator(locname: str) -> bool:
    """Remove a locator's .loc/.loz pair from LOCATOR_DIR.

    Uses arcpy.management.Delete so the whole locator is removed as a unit —
    os.remove on the .loc leaves the .loz orphaned, which then confuses the
    next run's existence check.
    """
    loc_path = locator_path(locname)
    try:
        if arcpy.Exists(loc_path):
            arcpy.management.Delete(loc_path)
    except Exception as exc:
        print(f"[{locname}] arcpy.Delete failed ({exc}); falling back to os.remove.")

    # Sweep any residue arcpy left behind.
    base = os.path.splitext(loc_path)[0]
    for ext in (".loc", ".loz", ".loc.xml"):
        stray = base + ext
        if os.path.exists(stray):
            try:
                os.remove(stray)
            except OSError as exc:
                print(f"[{locname}] Could not remove '{stray}': {exc}")
                return False
    return True


def _normalize_field_mapping(
    field_mapping: str | list[str],
    locrole: str,
    locname: str,
) -> list[str] | None:
    """Coerce a field mapping to a list of entries and check it against *locrole*.

    Accepts either a list of "Role.LOCATOR_FIELD Dataset.field" entries (the
    address roles, which map many fields) or a single such string (POI, which
    typically maps only PLACE_NAME). CreateLocator takes either form, but
    normalizing here means the role check and the reference-field check below
    only have one shape to handle.

    Returns:
        The entries as a list, or None if the mapping is empty or its role
        prefixes disagree with *locrole*.
    """
    if isinstance(field_mapping, str):
        entries = [e.strip() for e in field_mapping.split(";") if e.strip()]
    else:
        entries = [str(e).strip() for e in field_mapping if str(e).strip()]

    if not entries:
        print(f"[{locname}] Empty field mapping.")
        return None

    for entry in entries:
        if "." not in entry or " " not in entry:
            print(
                f"[{locname}] Malformed field mapping entry: {entry!r}\n"
                "  Expected 'Role.LOCATOR_FIELD Dataset.field'."
            )
            return None
        prefix = entry.split(".", 1)[0]
        if prefix != locrole:
            print(
                f"[{locname}] Field mapping declares role {prefix!r} but the "
                f"locator role is {locrole!r}: {entry!r}"
            )
            return None

    return entries


def _check_reference_fields(entries: list[str], fc_path: str|Path, locname: str) -> bool:
    """Confirm each mapped reference field exists in *fc_path* with exact casing.

    Reports mismatches; does not correct them. The field mapping is a
    declaration, so a mismatch means either it is stale or upstream renamed
    something, and both need a decision. Casing has changed under us before
    (AGOL: Label1 -> LABEL1), which otherwise fails as an opaque
    "cannot open locator".
    """
    actual = {f.name for f in arcpy.ListFields(fc_path)}
    ci = {n.upper(): n for n in actual}
    problems = []

    for entry in entries:
        ref_field = entry.split()[1].split(".", 1)[1]
        if ref_field in actual:
            continue
        near = ci.get(ref_field.upper())
        problems.append(
            f"{ref_field!r} — casing is now {near!r}" if near
            else f"{ref_field!r} — no such field"
        )

    if problems:
        print(f"[{locname}] Field mapping does not match "
              f"{os.path.basename(fc_path)}:")
        for p in problems:
            print(f"    {p}")
        print(f"    Available: {', '.join(sorted(actual))}")
        return False
    return True


def _fetch_layer_paginated(
    layer: FeatureLayer,
    where_clause: str = "1=1",
    chunk_size: int = 2000,
    delay_between_chunks: float = 1.0,
    max_retries: int = 3
) -> pd.DataFrame:
    """Fetch features in throttled chunks to strictly honor API rate limits.

    Args:
        layer: FeatureLayer instance to query.
        where_clause: SQL query for filtering server-side.
        chunk_size: Number of records to request per API call.
        delay_between_chunks: Pause (in seconds) between requests to throttle speed.
        max_retries: Number of retries if a 429 rate limit is encountered.

    Returns:
        Combined pandas DataFrame (or Spatial DataFrame) of all matching features.
    """
    offset = 0
    all_dfs = []
    
    print(f"Beginning paginated query (Chunk Size: {chunk_size})...")

    while True:
        # Retry loop for individual chunk requests
        feature_set = None
        for attempt in range(1, max_retries + 1):
            try:
                feature_set = layer.query(
                    where=where_clause,
                    result_offset=offset,
                    result_record_count=chunk_size,
                    return_geometry=True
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


def _execute_query_with_retry(layer, where_clause: str, max_retries: int = 3):
    """Executes layer.query with automatic retry logic for HTTP 429 rate limits."""
    for attempt in range(1, max_retries + 1):
        try:
            return layer.query(where=where_clause)
        except Exception as exc:
            err_str = str(exc)
            
            # Check if this is a 429 Rate Limit error
            if "429" in err_str or "quota exceeded" in err_str.lower():
                print(f"[Rate Limited] Attempt {attempt}/{max_retries}: Hit API quota limit.")
                
                # If we're on the last attempt, don't wait—just raise
                if attempt == max_retries:
                    raise exc
                
                # Pause 60 seconds (or slightly more) as suggested by the REST server message
                wait_time = 62 
                print(f"Waiting {wait_time} seconds before retrying...")
                time.sleep(wait_time)
            else:
                # If it's a different error (e.g., bad SQL, auth failsure), raise immediately
                raise exc
    return None


def _sanitize_mappings_for_locator(locdata: str, entries: list[str] | str) -> list[str]:
    """Inspects mapped reference fields. If a mapped field is numeric, 
    creates a temporary string field and updates the mapping dynamically.
    """
    if isinstance(entries, str):
        entries_list = [e.strip() for e in entries.split(";") if e.strip()]
    else:
        entries_list = list(entries)

    # Map existing lower-case field names to their ArcPy field objects
    existing_fields = {f.name.lower(): f for f in arcpy.ListFields(locdata)}
    fc_name = os.path.basename(locdata)
    
    sanitized_entries = []
    
    for entry in entries_list:
        # Expected entry format: "Role.LOCATOR_FIELD Dataset.field_name"
        parts = entry.split(" ")
        if len(parts) != 2:
            sanitized_entries.append(entry)
            continue
            
        role_part, target_part = parts[0], parts[1]
        
        # Extract field name (handles "Railposts.milepost" or just "milepost")
        field_name = target_part.split(".")[-1]
        field_obj = existing_fields.get(field_name.lower())
        
        # If field is numeric, create a temporary text version
        if field_obj and field_obj.type in ["Integer", "SmallInteger", "Single", "Double"]:
            temp_field_name = f"{field_name}_str_temp"
            
            # Only add if it doesn't already exist from a previous run
            if temp_field_name.lower() not in existing_fields:
                print(f"[Auto-Fix] Field '{field_name}' is {field_obj.type}. Creating temporary string field '{temp_field_name}'...")
                arcpy.management.AddField(locdata, temp_field_name, "TEXT", field_length=100)
                arcpy.management.CalculateField(
                    in_table=locdata,
                    field=temp_field_name,
                    expression=f"str(!{field_name}!) if !{field_name}! is not None else ''",
                    expression_type="PYTHON3"
                )
            
            # Update the mapping entry to use the new string field
            sanitized_entries.append(f"{role_part} {fc_name}.{temp_field_name}")
        else:
            # Field is already String/Text or doesn't exist; keep standard mapping
            sanitized_entries.append(f"{role_part} {fc_name}.{field_name}")

    return sanitized_entries

# ---------------------------------------------------------------------------
# Core functions
# ---------------------------------------------------------------------------

def check_hosted_layer(profile: str, item_id: str):
    """Verify that a hosted feature layer exists and is accessible.

    Args:
        profile:  Name of the saved ArcGIS profile to authenticate with.
        item_id:  Portal item ID of the hosted feature layer.

    Returns:
        The portal Item object if found and accessible, otherwise None.
    """
    url = AGOL_URL if profile == AGOL_PROFILE else f"{ENTERPRISE_URL}/portal"
    gis = get_gis(profile=profile, url=url, verify_cert=True)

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


def download_files(
    gdb_name: str,
    layer_name: str,
    source: str,
    prof: Optional[str] = None,
    where_clause: str = "1=1"
) -> None:
    """Download a feature layer from AGOL (via Item ID) or a REST Endpoint into a local file GDB.

    Uses a spatial DataFrame to fetch and write the layer so that the
    spatial reference is enforced (WKID 2274).

    Args:
        gdb_name:     File name of the destination GDB (e.g. 'LocatorData.gdb').
        layer_name:   Name to give the feature class inside the GDB.
        source:       AGOL item ID (32-char hex string) OR a direct REST Service URL.
        prof:         Profile name to authenticate with (required for AGOL Item IDs, optional for public REST endpoints).
        where_clause: Optional SQL query string to filter incoming features (e.g. "STATE_ABBR = 'TN'").
    """
    gdb_path = os.path.join(LOC_DATA_DIR, gdb_name)
    fc_path  = os.path.join(gdb_path, layer_name)
    arcpy.env.overwriteOutput = True

    try:
        # 1. Determine if `source` is a URL or an AGOL Item ID
        if source.startswith("http://") or source.startswith("https://"):
            print("Fetching features directly from REST endpoint...")
            layer = FeatureLayer(source)
        else:
            if not prof:
                raise ValueError("Authentication profile ('prof') is required when using AGOL item IDs.")
            
            item = check_hosted_layer(prof, source)
            if not item:
                raise ValueError(f"Could not find item with ID '{source}'.")
            layer = item.layers[0]

        # 2. Query the server directly with 429 Retry Logic
        # Fetch data in throttled chunks
        with _allow_unverified_partner_request():
            sdf = _fetch_layer_paginated(
                layer=layer,
                where_clause=where_clause,
                chunk_size=2000,
                delay_between_chunks=1.0  # Adjust as needed for strict rate limits
            )

            if sdf.empty:
                print(f"[Warning] Query '{where_clause}' returned 0 records from source.")
                return

            sdf.spatial.set_geometry("SHAPE", sr=2274)

        _ensure_gdb(gdb_path)
        print(f"Saving '{layer_name}' to '{gdb_name}'...")

        sdf.spatial.to_featureclass(location=fc_path)
        print(f"'{layer_name}' successfully downloaded to '{fc_path}'\n")

    except Exception as exc:
        print(f"[Download Error] {exc}")


def copy_files(
    source_layer: str,
    source_gdb: str,
    dest_layer: str,
    dest_gdb: str,
    where_clause: Optional[str] = None
) -> None:
    """Copy or export a feature class from one GDB/source to a staging GDB.

    If the destination GDB does not exist it is created. Supports optional 
    SQL filtering during copying using ExportFeatures.

    Args:
        source_layer: Name of the source feature class.
        source_gdb:   Full path to the source file GDB or Workspace.
        dest_layer:   Name to give the copied feature class.
        dest_gdb:     Full path to the destination file GDB.
        where_clause: Optional SQL expression to filter features during copy.
    """
    if not arcpy.Exists(source_gdb):
        print(
            f"'{source_gdb}' does not exist. "
            "Source data must exist in order to proceed."
        )
        return

    source_fc = os.path.join(source_gdb, source_layer)
    dest_fc   = os.path.join(dest_gdb,   dest_layer)
    arcpy.env.overwriteOutput = True

    try:
        _ensure_gdb(dest_gdb)

        if arcpy.Exists(dest_fc):
            arcpy.management.Delete(dest_fc)

        if where_clause:
            print(f"Filtering features with query: {where_clause}")
            # Use ExportFeatures for filtered staging
            arcpy.conversion.ExportFeatures(
                in_features=source_fc,
                out_features=dest_fc,
                where_clause=where_clause
            )
        else:
            # Standard direct copy if no SQL query provided
            arcpy.management.Copy(in_data=source_fc, out_data=dest_fc)

        print(f"Copied '{source_fc}' → '{dest_fc}'\n")

    except Exception as exc:
        print(f"Error copying '{source_fc}' to '{dest_gdb}': {exc}")


def get_local_locator(search_dir: str, 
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


def create_individual_loc(
        layer: str|Path,
        locname: str,
        field_mapping: str | list[str],
        locrole: str,
        alt_name_table: str | None = None,
        alt_field_mapping: list[str] | None = None,
        precision: str = "GLOBAL_HIGH",
        version: str = "CURRENT_VERSION",
        sanitize_numeric_fields: bool = True,
        ) -> bool:
    """Build a local locator from scratch. Deletes and re-creates every time.

    Args:
        layer:              Staged feature class name inside STAGING_GDB.
        locname:            Locator name (drives the .loc/.loz filenames).
        field_mapping:      List of "Role.LOCATOR_FIELD Dataset.field" entries, or a
                            single such string for one-field roles like POI.
        locrole:            One of VALID_ROLES. Must match the mapping's prefixes.
        alt_name_table:     Alt names table for street address locator. 
                            Expecting a pair in the following format: str(<table source> <role>)
        alt_field_mapping   Field mapping for alt name tables. Expecting a list in the following
                            format: [<role>.<esri default field> <table name>.L<layer index><equivalent source field>]
        precision:          GLOBAL_HIGH for address roles; GLOBAL_LOW builds faster
                            and is usually sufficient for small single-field POI
                            layers.
        version:            version_compatibility passed to CreateLocator.

    Returns:
        True if the locator exists and is usable on return, False otherwise.
    """
    if locrole not in VALID_ROLES:
        print(f"[{locname}] Unexpected locator role: {locrole!r}")
        return False

    entries = _normalize_field_mapping(field_mapping, locrole, locname)
    if entries is None:
        return False

    # Build locdata from string or path input
    locdata = os.path.join(STAGING_GDB, layer) if isinstance(layer, str) else layer

    if not arcpy.Exists(locdata):
        print(f"[{locname}] Reference data missing: {locdata}\n"
            "  The source layer was not staged. Check step 1.")
        return False

    # Ensure locdata is a string path
    locdata_str = str(locdata)

    if not _check_reference_fields(entries, locdata_str, locname):
        return False

    if not _delete_locator(locname):
        return False

    # ArcGIS accepts numeric DistanceMarker fields directly.
    safe_entries_list = (
        _sanitize_mappings_for_locator(locdata_str, entries)
        if sanitize_numeric_fields else entries
    )

    loc_path = locator_path(locname)
    print(f"[{locname}] Creating {locrole} locator at '{loc_path}'...")

    # Quick safeguard to catch configuration issues with alt name tables
    if alt_name_table is None != alt_field_mapping is None:
        print(f"Skipping locator creation for {loc_path!r} due to invalid parameters. "
              f"Alternate name tables must be provided with the corresponding field mapping and viceversa. "
              f"Current values are:\n"
              f"- Alternate names table: {alt_name_table!r}\n"
              f"- Alternate names field mapping: {alt_field_mapping!r}")
        exit(code=1)

    try:
        _release_arcpy_locks()
        arcpy.geocoding.CreateLocator(
            country_code="USA",
            primary_reference_data=f"{locdata_str} {locrole}",
            field_mapping=safe_entries_list,
            out_locator=loc_path,
            language_code="ENG",
            alternatename_tables=alt_name_table,
            alternate_field_mapping=alt_field_mapping,
            precision_type=precision,       # type: ignore
            version_compatibility=version,  # type: ignore
        )
    except arcpy.ExecuteError:
        print(f"[{locname}] ArcPy error:\n{arcpy.GetMessages(2)}")
        return False
    except Exception as exc:
        print(f"[{locname}] Unexpected error: {exc}")
        return False
    finally:
        _release_arcpy_locks()
        # Clean up temporary string fields
        temp_fields = [f.name for f in arcpy.ListFields(locdata_str) if f.name.endswith("_str_temp")]
        if temp_fields:
            try:
                arcpy.management.DeleteField(locdata_str, temp_fields)
            except Exception:
                pass

    built_loc, built_loz = get_local_locator(LOCATOR_DIR, locname)
    if not (built_loc and built_loz):
        print(f"[{locname}] Build reported success but .loc/.loz pair is incomplete.")
        return False

    print(f"[{locname}] created.\n")
    return True


def create_composite_loc(
    name: str,
    participants: list[tuple[str, str]],
) -> bool:
    """Assemble a composite locator from individual locators.

    Always deletes and re-creates. The participants are rebuilt from scratch on
    every run, and a composite stores absolute paths to them, so a retained
    composite would reference the previous build.

    Field map handling depends on the participants' roles:
      * all ADDRESS_ROLES -> explicit map over ADDRESS_SEARCH_FIELDS, which is
        what lets Subregion display as "County".
      * all one non-address role (e.g. POI) -> in_field_map omitted so the tool
        derives it. POI exposes a different search-field vocabulary than the
        address roles, and an address-shaped map will not bind to it.
      * mixed roles -> refused; see the note in the error text.

    Args:
        name:         Output composite locator name (without extension).
        participants: Ordered (loc_path, role) pairs.

    Returns:
        True if the composite exists on return.
    """
    if len(participants) < 2:
        print(f"[{name}] At least 2 locators required; {len(participants)} given.")
        return False

    paths = [p for p, _ in participants]
    roles = [r for _, r in participants]

    bad = set(roles) - VALID_ROLES
    if bad:
        print(f"[{name}] Unsupported role(s): {sorted(bad)}")
        return False

    for loc in paths:
        if not arcpy.Exists(loc):
            print(f"[{name}] Missing input locator: {loc}")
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
        print(f"[{name}] Ref names collide after truncation: {sorted(dupes)}")
        return False

    kwargs = {
        "in_address_locators": ";".join(
            f"{p} {r}" for p, r in zip(paths, ref_names)
        ),
        "out_composite_address_locator": locator_path(name),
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

    if not _delete_locator(name):
        return False

    try:
        _release_arcpy_locks()
        arcpy.geocoding.CreateCompositeAddressLocator(**kwargs)
    except arcpy.ExecuteError:
        print(f"[{name}] ArcPy error:\n{arcpy.GetMessages(2)}")
        return False
    except Exception as exc:
        print(f"[{name}] Unexpected error: {exc}")
        return False
    finally:
        _release_arcpy_locks()

    print(f"[{name}] Composite created: {locator_path(name)}")
    return True


def publish_locator(
    profile: str,
    locname: str,
    locdata: str,
    desc: str,
    batchsize: int,
    sharing: str,
    hosted_folder: str,
) -> None:
    """Stage, upload, and share an address locator to the enterprise portal.

    Steps performed:
        1. Create a geocode service definition draft (.sddraft).
        2. Stage the draft into a service definition (.sd).
        3. Sign arcpy into the portal using the saved profile.
        4. Upload the .sd file to the server.
        5. Share the published item at the requested sharing level.
        6. Clean up temporary .sddraft and .sd files.

    Args:
        profile:       Saved portal profile name for authentication.
        locname:       Name to publish the service under.
        locdata:       Full path to the local .loc file to publish.
        desc:          Service summary description.
        batchsize:     Maximum and suggested batch geocoding size.
        sharing:       Sharing level (e.g. 'ORG', 'PUBLIC', 'PRIVATE').
        hosted_folder: Portal folder to move the item into after publishing.
    """
    sddraft_path = os.path.join(TEMP_DIR, f"{locname}.sddraft")
    sd_path      = os.path.join(TEMP_DIR, f"{locname}.sd")
    url          = AGOL_URL if profile == AGOL_PROFILE else f"{ENTERPRISE_URL}/portal"
    # verify_cert  = profile == AGOL_PROFILE
    gis          = get_gis(profile=profile, url=url, verify_cert=True)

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
            max_result_size=5,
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

        # Step 3 — authenticate arcpy against the portal
        arcpy.SignInToPortal(
            portal_url=f"{ENTERPRISE_URL}/portal",
            username="",  # empty string uses the saved profile credentials
            password="",
        )

        # Step 4 — upload the staged service definition
        arcpy.UploadServiceDefinition_server(
            in_sd_file=sd_path,
            in_server=f"{ENTERPRISE_URL}/server",
        )
        print(f"Service definition uploaded successfully for '{locname}'.")

    except arcpy.ExecuteError:
        print(f"ArcPy Execution Error for '{locname}':\n{arcpy.GetMessages(2)}")
        return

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
            print(
                f"Warning: '{locname}' not found after {max_attempts} attempts. "
                "Manual configuration may be required."
            )
            return

        if hosted_folder and hosted_folder != "root":
            try:
                try:
                    gis.content.folders.create(hosted_folder)
                    print(f"Created new folder: '{hosted_folder}'")
                except Exception:
                    pass  # Folder likely already exists
                item.move(hosted_folder)
                print(f"Item moved to folder '{hosted_folder}'.")
            except Exception as folder_exc:
                print(f"Warning: Could not move item to folder: {folder_exc}")

        item.sharing.sharing_level = sharing
        print(f"Locator '{locname}' published and shared successfully.\n\n")

    except Exception as exc:
        print(f"Error during sharing for '{locname}': {exc}")


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------

def stage_source_data() -> None:
    """Step 1 — copy/download all reference layers into the staging GDB."""
    print("Step 1: Staging source layers for locator builds...\n")
    start = time.time()

    copy_files(
        source_layer="ROAD",
        source_gdb=r"\\sc911-gis01\TCSTransport\Upload\TCSTransport.gdb",
        dest_layer=RCL_LAYER_NAME,
        dest_gdb=STAGING_GDB,
    )
    copy_files(
        source_layer="ADDRESS",
        source_gdb=r"\\sc911-gis01\TCSTransport\Upload\TCSTransport.gdb",
        dest_layer=SSAP_LAYER_NAME,
        dest_gdb=STAGING_GDB,
    )
    copy_files(
        source_layer="MGLW_Units_Results",
        source_gdb=r"\\sc911-gis01\GIS\Data\Production.gdb",
        dest_layer=MLGW_LAYER_NAME,
        dest_gdb=STAGING_GDB,
        )
    download_files(
            gdb_name="LocatorData.gdb",
            layer_name="HwyMileMarkers",
            source="https://services6.arcgis.com/FStub7HlCSCdqoXK/ArcGIS/rest/services/Distance%20Markers/FeatureServer/0",
            where_clause="DM_Type='Road'"
        )
    download_files(
                gdb_name="LocatorData.gdb",
                layer_name="Railposts",
                source="https://services6.arcgis.com/FStub7HlCSCdqoXK/ArcGIS/rest/services/Distance%20Markers/FeatureServer/0",
                where_clause="DM_Type='Railroad'"
            )
    download_files(
                gdb_name="LocatorData.gdb",
                layer_name="RiverMileMarkers",
                source="https://services6.arcgis.com/FStub7HlCSCdqoXK/ArcGIS/rest/services/Distance%20Markers/FeatureServer/0",
                where_clause="DM_Type='River'"
            )

    print(f"Staging complete. Elapsed: {(time.time() - start) / 60:.2f} min\n")


def build_general_composite() -> None:
    """Point + street composite for call-plotting apps."""
    ok = create_individual_loc(
        layer=SSAP_LAYER_NAME,
        locname="PtAddress_General",
        field_mapping=SSAP_FIELD_MAPPING,
        locrole="PointAddress",
    )
    ok &= create_individual_loc(
        layer=RCL_LAYER_NAME,
        locname="StAddress_General",
        field_mapping=RCL_FIELD_MAPPING,
        locrole="StreetAddress",
    )
    if not ok:
        print("Skipping Composite_General — one or more children failed.\n")
        return

    if not create_composite_loc(
        name=LOC_GENERAL_COMPOSITE,
        participants=[
            (locator_path("PtAddress_General"),  "PointAddress"),
            (locator_path("StAddress_General"), "StreetAddress"),
        ],
    ):
        return
    publish_locator(
        profile=PORTAL_PROFILE,
        locname=LOC_GENERAL_COMPOSITE,
        locdata=locator_path(LOC_GENERAL_COMPOSITE),
        desc=(
            "Composite of point and street address locators. "
            "Intended for use by call-plotting applications."
        ),
        batchsize=1000,
        sharing="ORG",
        hosted_folder="Locators",
    )


def build_distance_markers() -> None:
    """Six single-field POI locators over the distance-marker layer."""

    ok = create_individual_loc(
        layer="HwyMileMarkers",
        locname="HwyMileMarkers",
        field_mapping=DM_HWYMM_FIELD_MAPPING,
        locrole="DistanceMarker",
        alt_name_table="https://arcgis.shelbycounty911.org/server/rest/services/Hosted/DistanceMarker_AltNames/FeatureServer/0 AlternateStreetName",
        alt_field_mapping=DM_ALT_FIELD_MAPPING,
        precision="GLOBAL_EXTRA_HIGH",
        sanitize_numeric_fields=False)

    ok &= create_individual_loc(
        layer="Railposts",
        locname="Railposts",
        field_mapping=DM_RAIL_FIELD_MAPPING,
        locrole="DistanceMarker",
        alt_name_table="https://arcgis.shelbycounty911.org/server/rest/services/Hosted/DistanceMarker_AltNames/FeatureServer/0 AlternateStreetName",
        alt_field_mapping=DM_ALT_FIELD_MAPPING,
        precision="GLOBAL_EXTRA_HIGH",
        sanitize_numeric_fields=False)

    ok &= create_individual_loc(
            layer="RiverMileMarkers",
            locname="RiverMileMarkers",
            field_mapping=DM_RIVER_FIELD_MAPPING,
            locrole="DistanceMarker",
            alt_name_table="https://arcgis.shelbycounty911.org/server/rest/services/Hosted/DistanceMarker_AltNames/FeatureServer/0 AlternateStreetName",
            alt_field_mapping=DM_ALT_FIELD_MAPPING,
            precision="GLOBAL_EXTRA_HIGH",
            sanitize_numeric_fields=False)
    
    if not ok:
        print(f"Skipping {LOC_DISTMRK_COMPOSITE} — one or more children failed.\n")
        return

    if not create_composite_loc(
        name=LOC_DISTMRK_COMPOSITE,
        participants=[(locator_path("HwyMileMarkers"), "DistanceMarker"),
                      (locator_path("Railposts"), "DistanceMarker"),
                      (locator_path("RiverMileMarkers"), "DistanceMarker")]
    ):
        return
    
    publish_locator(
        profile=PORTAL_PROFILE,
        locname=LOC_DISTMRK_COMPOSITE,
        locdata=locator_path(LOC_DISTMRK_COMPOSITE),
        desc=(
            "Includes different combinations of distance marker "
            "names and types for searching purposes."
        ),
        batchsize=10000,
        sharing="ORG",
        hosted_folder="Locators",
    )


def build_mlgw_units() -> None:
    """MLGW unit-level point addresses (FME-preprocessed source)."""
    if not create_individual_loc(
        layer="MLGW_Unit",
        locname=SVC_MLGW,
        field_mapping=MLGW_FIELD_MAPPING,
        locrole="PointAddress",
    ):
        print(f"Skipping publish of {SVC_MLGW} — build failed.\n")
        return

    publish_locator(
        profile=PORTAL_PROFILE,
        locname=SVC_MLGW,
        locdata=locator_path(SVC_MLGW),
        desc=(
            "Point address locator that finds addresses that have unit information. "
            "The reference data was preprocessed via FME and uploaded to Portal, then "
            "downloaded to local dirs. Note that only data which matches SC9-1-1 "
            "address points is loaded."
        ),
        batchsize=5000,
        sharing="ORG",
        hosted_folder="Locators",
    )


def main() -> None:
    overall_start = time.time()

    for d in (LOCATOR_DIR, LOC_DATA_DIR):
        os.makedirs(d, exist_ok=True)

    stage_source_data()

    print("Step 2: Creating/rebuilding and publishing locators...")
    build_general_composite()
    build_distance_markers()
    build_mlgw_units()

    print(
        f"Locator rebuild and publishing complete. "
        f"Total elapsed: {(time.time() - overall_start) / 60:.2f} min\n"
    )


if __name__ == "__main__":
    main()