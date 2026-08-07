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
import re
import time
import threading

import arcpy
import pandas as pd
from arcgis.gis import GIS

# ---------------------------------------------------------------------------
# Critical parameters — edit as needed
# ---------------------------------------------------------------------------

ROOT_DIR = r"C:\Automation\DispatchMapping"
AGOL_PROFILE = "agol"
PORTAL_PROFILE = "portal"
AGOL_URL = "https://www.arcgis.com"
PORTAL_URL = "https://arcgis.shelbycounty911.org/portal"
ENTERPRISE_URL = "https://arcgis.shelbycounty911.org"
AUTH_TIMEOUT = 30  # Seconds to wait for GIS authentication before giving up
LOCATOR_PATH = r"C:\Automation\DispatchMapping\Locators"

# # Layer-name keywords used to infer locator role via regex
# RCL_KEYWORDS  = ["rcl", "road", "centerline"]
# SSAP_KEYWORDS = ["ssap", "address", "structure"]
# POI_KEYWORDS  = ["poi", "point_of_interest", "marker", "mrk"]
# MLGW_KEYWORDS = ["mlgw", "utility", "unit"]

# ---------------------------------------------------------------------------
# Field mappings
# ---------------------------------------------------------------------------

SSAP_FIELD_MAPPING = [
    "PointAddress.FEATURE_ID AddressPoints.OBJECTID",
    "PointAddress.HOUSE_NUMBER AddressPoints.stnum",
    "PointAddress.STREET_PREFIX_DIR AddressPoints.predir",
    "PointAddress.STREET_PREFIX_TYPE AddressPoints.pretype",
    "PointAddress.STREET_NAME AddressPoints.name",
    "PointAddress.STREET_SUFFIX_TYPE AddressPoints.type",
    "PointAddress.STREET_SUFFIX_DIR AddressPoints.sufdir",
    "PointAddress.FULL_STREET_NAME AddressPoints.address",
    "PointAddress.SUB_ADDRESS_UNIT AddressPoints.unit_num",
    "PointAddress.SUB_ADDRESS_UNIT_TYPE AddressPoints.unit_type",
    "PointAddress.SUB_ADDRESS_LEVEL AddressPoints.floor",
    "PointAddress.SUB_ADDRESS_BUILDING_UNIT AddressPoints.building",
    "PointAddress.CITY AddressPoints.city",
    "PointAddress.SUBREGION AddressPoints.county",
    "PointAddress.REGION_ABBR AddressPoints.state",
    "PointAddress.POSTAL AddressPoints.zip",
    "PointAddress.POSTAL_EXT AddressPoints.zip4",
]

RCL_FIELD_MAPPING = [
    "StreetAddress.FEATURE_ID RoadCenterlines.OBJECTID",
    "StreetAddress.HOUSE_NUMBER_FROM_LEFT RoadCenterlines.l_f_add",
    "StreetAddress.HOUSE_NUMBER_TO_LEFT RoadCenterlines.l_t_add",
    "StreetAddress.HOUSE_NUMBER_FROM_RIGHT RoadCenterlines.r_f_add",
    "StreetAddress.HOUSE_NUMBER_TO_RIGHT RoadCenterlines.r_t_add",
    "StreetAddress.STREET_PREFIX_DIR RoadCenterlines.predir",
    "StreetAddress.STREET_PREFIX_TYPE RoadCenterlines.pretype",
    "StreetAddress.STREET_NAME RoadCenterlines.name",
    "StreetAddress.STREET_SUFFIX_TYPE RoadCenterlines.type",
    "StreetAddress.STREET_SUFFIX_DIR RoadCenterlines.sufdir",
    "StreetAddress.CITY_LEFT RoadCenterlines.city_l",
    "StreetAddress.CITY_RIGHT RoadCenterlines.city_r",
    "StreetAddress.SUBREGION_LEFT RoadCenterlines.county_l",
    "StreetAddress.SUBREGION_RIGHT RoadCenterlines.county_r",
    "StreetAddress.REGION_ABBR_LEFT RoadCenterlines.state_l",
    "StreetAddress.REGION_ABBR_RIGHT RoadCenterlines.state_r",
    "StreetAddress.POSTAL_LEFT RoadCenterlines.zip_l",
    "StreetAddress.POSTAL_RIGHT RoadCenterlines.zip_r",
]

# POI_FIELD_MAPPING = ["POI.PLACE_NAME DistanceMarkers.gcLabel4"]

MLGW_FIELD_MAPPING = [
    "PointAddress.FEATURE_ID MLGW_Units.OBJECTID",
    "PointAddress.HOUSE_NUMBER MLGW_Units.stnum",
    "PointAddress.STREET_PREFIX_DIR MLGW_Units.predir",
    "PointAddress.STREET_PREFIX_TYPE MLGW_Units.pretype",
    "PointAddress.STREET_NAME MLGW_Units.name",
    "PointAddress.STREET_SUFFIX_TYPE MLGW_Units.type",
    "PointAddress.STREET_SUFFIX_DIR MLGW_Units.sufdir",
    "PointAddress.FULL_STREET_NAME MLGW_Units.address",
    "PointAddress.SUB_ADDRESS_UNIT MLGW_Units.unit_num",
    "PointAddress.SUB_ADDRESS_UNIT_TYPE MLGW_Units.unit_type",
    "PointAddress.SUB_ADDRESS_LEVEL MLGW_Units.floor",
    "PointAddress.SUB_ADDRESS_BUILDING_UNIT MLGW_Units.building",
    "PointAddress.CITY MLGW_Units.city",
    "PointAddress.SUBREGION MLGW_Units.county",
    "PointAddress.REGION_ABBR MLGW_Units.state",
    "PointAddress.POSTAL MLGW_Units.zip",
    "PointAddress.POSTAL_EXT MLGW_Units.zip4",
]

# ---------------------------------------------------------------------------
# Derived paths — do not edit below this line unless necessary
# ---------------------------------------------------------------------------

LOCATOR_DIR = os.path.join(ROOT_DIR, "Locators")
LOC_DATA_DIR = os.path.join(LOCATOR_DIR, "Data")
STAGING_GDB  = os.path.join(LOC_DATA_DIR, "LocatorData.gdb")
TEMP_DIR     = os.path.join(os.path.expanduser("~"), "AppData", "Local", "Temp")

SSAP_LAYER_NAME = "AddressPoints"
RCL_LAYER_NAME  = "RoadCenterlines"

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

def _build_keyword_pattern(keywords: list[str]) -> re.Pattern:
    """Compile a case-insensitive OR pattern from a list of keywords."""
    return re.compile(
        r"(" + "|".join(re.escape(k) for k in keywords) + r")",
        flags=re.IGNORECASE,
    )


def _ensure_gdb(gdb_path: str) -> None:
    """Create a file GDB at *gdb_path* if it does not already exist."""
    if not arcpy.Exists(gdb_path):
        folder = os.path.dirname(gdb_path)
        name   = os.path.basename(gdb_path)
        arcpy.CreateFileGDB_management(folder, name)
        print(f"Created geodatabase: {gdb_path}")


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
    url = AGOL_URL if profile == AGOL_PROFILE else PORTAL_URL
    verify_cert = profile == AGOL_PROFILE  # False for internal portal
    gis = get_gis(profile=profile, url=url, verify_cert=verify_cert)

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


def download_files(gdb_name: str, layer_name: str, item_id: str, prof: str) -> None:
    """Download a hosted feature layer from AGOL into a local file GDB.

    Uses a spatial DataFrame to fetch and write the layer so that the
    spatial reference is enforced (WKID 2274).

    Args:
        gdb_name:   File name of the destination GDB (e.g. 'LocatorData.gdb').
        layer_name: Name to give the feature class inside the GDB.
        item_id:    AGOL item ID of the hosted feature layer to download.
        prof:       Profile name to authenticate with.
    """
    gdb_path = os.path.join(LOC_DATA_DIR, gdb_name)
    fc_path  = os.path.join(gdb_path, layer_name)
    arcpy.env.overwriteOutput = True

    try:
        item = check_hosted_layer(prof, item_id)
        if not item:
            raise ValueError(f"Could not find item with ID '{item_id}'.")

        sdf = pd.DataFrame.spatial.from_layer(item.layers[0])   # type: ignore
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
) -> None:
    """Copy a feature class from one GDB to another (staging helper).

    If the destination GDB does not exist it is created. An existing
    destination feature class is deleted before copying.

    Args:
        source_layer: Name of the source feature class.
        source_gdb:   Full path to the source file GDB.
        dest_layer:   Name to give the copied feature class.
        dest_gdb:     Full path to the destination file GDB.
    """
    if not arcpy.Exists(source_gdb):
        print(
            f"'{source_gdb}' does not exist. "
            "Source data must exist in order to proceed."
        )
        return

    source_fc = os.path.join(source_gdb, source_layer)
    dest_fc   = os.path.join(dest_gdb,   dest_layer)

    try:
        _ensure_gdb(dest_gdb)

        if arcpy.Exists(dest_fc):
            arcpy.management.Delete(dest_fc)

        arcpy.management.Copy(in_data=source_fc, out_data=dest_fc)
        print(f"Copied '{source_fc}' → '{dest_gdb}'")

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
        layer, 
        locname, 
        field_mapping, 
        locrole, 
        version = "CURRENT_VERSION"
        ):
    """Create or rebuild a local locator."""

    # Set local locator location and data.
    local_gdb_name = "LocatorData.gdb"
    locdata = os.path.join(ROOT_DIR, "Locators\\Data", local_gdb_name, layer)
    loc_dir = os.path.join(ROOT_DIR, "Locators")
    loc_path, _ = get_local_locator(search_dir=loc_dir, locname=locname)

    # # Fetch field mapping and their respective roles
    # # Then set up the primary reference table according to the role
    # ssap_re_pattern = r'(' + '|'.join(ssap_re_values) + r')'
    # rcl_re_pattern = r'(' + '|'.join(rcl_re_values) + r')'
    # poi_re_pattern = r'(' + '|'.join(poi_re_values) + r')'

    # # Use RegEx to automatically match the incoming layer name
    # if re.search(pattern=ssap_re_pattern, string=layer, flags=re.IGNORECASE):
    #     field_mapping = ssap_field_mapping
    #     field_mapping_role = 'PointAddress'
    # elif re.search(pattern=rcl_re_pattern, string=layer, flags=re.IGNORECASE):
    #     field_mapping = rcl_field_mapping
    #     field_mapping_role = 'StreetAddress'
    # elif re.search(pattern=poi_re_pattern, string=layer, flags=re.IGNORECASE):
    #     field_mapping = poi_field_mapping
    #     field_mapping_role = 'POI'
    # else:
    #     print(f"Could not match '{layer}' to any of these recognized "
    #           f"regex keywords:\n {ssap_re_pattern}, {rcl_re_pattern}.\n"
    #           f"Add appropriate values to the '<layer name>_field_mapping' "
    #           f"dict that's set at the beginning of the script")
    #     return

    # Format ref data. Needs to be in this specific format for arcpy
    primary_ref_data = f"{locdata} {locrole}"

    # Check for None types
    if not primary_ref_data:
        print(f"Problem fetching reference data when attempting to create the {locname!r} locator. \n"
              f"The expected format is: '<locator data> <locator role>'\n"
              f"Yet, this was provided: '{locdata} {locrole}'")
        print("Exiting tool...")
        return

    # Create a new locator if it doesn't already exist
    try:
        if loc_path is None:
            loc_path = os.path.join(LOCATOR_DIR, f"{locname}.loc")
            print(f"Locator '{locname}' not found. Creating at '{loc_path}'...")
            arcpy.geocoding.CreateLocator(
                country_code="USA",
                primary_reference_data=primary_ref_data,
                field_mapping=field_mapping,
                out_locator=loc_path,
                language_code="ENG",
                precision_type="GLOBAL_HIGH",
            )
            print(f"Created: {loc_path}")
        else:
            print(f"Rebuilding '{locname}'...")
            try:
                arcpy.geocoding.RebuildAddressLocator(loc_path)
                print(f"Rebuilt: {loc_path}")
            except Exception as exc:
                print(
                    f"Could not rebuild '{locname}'. "
                    "A lock may be preventing access — close ArcGIS Pro and retry.\n"
                    f"Error: {exc}"
                )
    except arcpy.ExecuteError:
        print(f"ArcPy error: {arcpy.GetMessages(2)}")


def create_composite_loc(name: str, input_locs: list[str]) -> None:
    """Assemble a composite address locator from a list of individual locators.

    Skips creation silently if the composite already exists. Raises
    ValueError if fewer than two input locators are provided.

    Args:
        name:       Output composite locator name (without extension).
        input_locs: Ordered list of full paths to individual .loc files.
    """
    if len(input_locs) < 2:
        raise ValueError(
            f"At least 2 locators required for a composite; "
            f"{len(input_locs)} provided."
        )

    composite_path = os.path.join(LOCATOR_DIR, f"{name}.loc")
    if os.path.exists(composite_path):
        print(f"Composite locator already exists — skipping: {composite_path}")
        return

    for loc in input_locs:
        if not arcpy.Exists(loc):
            raise FileNotFoundError(f"Missing input locator: {loc}")

    # Build the in_address_locators string (ref name capped at 14 chars)
    in_locators_str = ";".join(
        f"{loc} {os.path.splitext(os.path.basename(loc))[0][:14]}"
        for loc in input_locs
    )

    address_fields = [
        ("Address",      99, 100),
        ("Address2",     99, 100),
        ("Address3",     99, 100),
        ("Neighborhood", 49,  50),
        ("City",         49,  50),
        ("Subregion",    49,  25),  # displayed as "County"
        ("Region",       49,  25),  # displayed as "State"
        ("Postal",       19,   5),
        ("PostalExt",    19,   4),
        ("CountryCode",  99,   5),
    ]

    field_parts = []
    for field_name, field_len, display_len in address_fields:
        alias = "County" if field_name == "Subregion" else field_name
        header = (
            f'{field_name} "{alias}" true true false '
            f"{display_len} Text 0 0,First,#"
        )
        sources = ",".join(
            f"{loc},{field_name},0,{field_len}" for loc in input_locs
        )
        field_parts.append(f"{header},{sources};")

    field_mapping = "".join(field_parts).rstrip(";")

    try:
        print(in_locators_str)
        arcpy.geocoding.CreateCompositeAddressLocator(
            in_address_locators=in_locators_str,
            in_field_map=field_mapping,
            out_composite_address_locator=composite_path,
        )
        print(f"Composite locator created: {composite_path}")
    except Exception as exc:
        arcpy.AddError(f"Unexpected error creating composite locator: {exc}")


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
    url          = AGOL_URL if profile == AGOL_PROFILE else PORTAL_URL
    verify_cert  = profile == AGOL_PROFILE
    gis          = get_gis(profile=profile, url=url, verify_cert=verify_cert)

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

    except Exception as exc:
        arcpy.AddError(f"Error uploading service definition for '{locname}': {exc}")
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
        print(f"Locator '{locname}' published and shared successfully.")

    except Exception as exc:
        print(f"Error during sharing for '{locname}': {exc}")


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    SOURCE_GDB = r"C:\TCSTransport\Upload\TCSTransport.gdb"

    # ------------------------------------------------------------------
    # Step 1: Stage source data
    # ------------------------------------------------------------------
    print("Staging source layers for locator builds...")
    start_time = time.time()

    copy_files(
        source_layer="ROAD",
        source_gdb=SOURCE_GDB,
        dest_layer=RCL_LAYER_NAME,
        dest_gdb=STAGING_GDB,
    )
    copy_files(
        source_layer="ADDRESS",
        source_gdb=SOURCE_GDB,
        dest_layer=SSAP_LAYER_NAME,
        dest_gdb=STAGING_GDB,
    )
    download_files(
        gdb_name="LocatorData.gdb",
        layer_name="DistanceMarkers",
        item_id="3b8ff43116c04ddab019af4c40e87d92",
        prof=AGOL_PROFILE,
    )
end_time = time.time()  # End timing
print(f"Time lapsed: {(end_time - start_time)/60:.2f} minutes.\n") # type: ignore


#~~~~~~~~~~~~ Step 2: Search for and find all relevant locators ~~~~~~~~~~~~#
print("Step 2: Creating/rebuilding locators...")
start_time = time.time()  # Start timing

# Create, rebuild, and/or publish locators as needed
create_individual_loc(layer='AddressPoints', 
                      locname='PtAddress_General', 
                      field_mapping=SSAP_FIELD_MAPPING,
                      locrole='PointAddress')
create_individual_loc(layer='RoadCenterlines', 
                      locname='StAddress_General',
                      field_mapping=RCL_FIELD_MAPPING,
                      locrole='StreetAddress')
create_composite_loc(
    name='Composite_General', 
    input_locs=[
        os.path.join(LOCATOR_PATH, "PtAddress_General.loc"),
        os.path.join(LOCATOR_PATH, "StAddress_General.loc")]
    )

# Standalone batch locators
create_individual_loc(layer='RoadCenterlines', 
                      locname='StreetAddress_Standalone',
                      field_mapping=RCL_FIELD_MAPPING,
                      locrole='StreetAddress')
create_individual_loc(layer='AddressPoints', 
                      locname='PointAddress_Standalone', 
                      field_mapping=SSAP_FIELD_MAPPING,
                      locrole='PointAddress')
publish_locator(profile=PORTAL_PROFILE, 
                locname='StreetAddress_Standalone',
                locdata=os.path.join(LOCATOR_PATH, 
                                     'StreetAddress_Standalone.loc'),
                desc='Streets-only locator for use in batch geocoding',
                batchsize=5000, sharing='ORG', hosted_folder='Locators')
publish_locator(profile=PORTAL_PROFILE, 
                locname='PointAddress_Standalone',
                locdata=os.path.join(LOCATOR_PATH, 
                                     'PointAddress_Standalone.loc'),
                desc='Address-only locator for use in batch geocoding',
                batchsize=5000, sharing='ORG', hosted_folder='Locators')

'''~~~~POI locators~~~~'''
create_individual_loc(layer='DistanceMarkers', 
                      locname='POI_DistMrks1',
                      field_mapping='POI.PLACE_NAME DistanceMarkers.gcLabel1',
                      locrole='POI')
create_individual_loc(layer='DistanceMarkers', 
                      locname='POI_DistMrks2',
                      field_mapping='POI.PLACE_NAME DistanceMarkers.gcLabel2',
                      locrole='POI')
create_individual_loc(layer='DistanceMarkers', 
                      locname='POI_DistMrks3',
                      field_mapping='POI.PLACE_NAME DistanceMarkers.gcLabel3',
                      locrole='POI')
create_individual_loc(layer='DistanceMarkers', 
                      locname='POI_DistMrks4',
                      field_mapping='POI.PLACE_NAME DistanceMarkers.gcLabel4',
                      locrole='POI')
create_individual_loc(layer='DistanceMarkers', 
                      locname='POI_DistMrks5',
                      field_mapping='POI.PLACE_NAME DistanceMarkers.gcLabel5',
                      locrole='POI')
create_individual_loc(layer='DistanceMarkers', 
                      locname='POI_DistMrks6',
                      field_mapping='POI.PLACE_NAME DistanceMarkers.gcLabel6',
                      locrole='POI')
create_composite_loc(name='Composite_Distmarkers',
                     input_locs=[
                         os.path.join(LOCATOR_PATH, "POI_DistMrks1.loc"),
                         os.path.join(LOCATOR_PATH, "POI_DistMrks2.loc"),
                         os.path.join(LOCATOR_PATH, "POI_DistMrks3.loc"),
                         os.path.join(LOCATOR_PATH, "POI_DistMrks4.loc"),
                         os.path.join(LOCATOR_PATH, "POI_DistMrks5.loc"),
                         os.path.join(LOCATOR_PATH, "POI_DistMrks6.loc")]
                     )
publish_locator(profile=PORTAL_PROFILE, 
                locname='POI_DistanceMarkers',
                locdata=LOCATOR_PATH + r'\composite_distmarkers.loc',
                desc='Includes different combinations of distance marker '
                'names and types for searching purposes',
                batchsize=10000, sharing='ORG', hosted_folder='Locators')

# --- General composite (point + street) ---
create_individual_loc(
    layer=SSAP_LAYER_NAME, 
    locname="PtAddress_General", 
    field_mapping=SSAP_FIELD_MAPPING,
    locrole='PointAddress')
create_individual_loc(
    layer=RCL_LAYER_NAME, 
    locname="StAddress_General", 
    field_mapping=RCL_FIELD_MAPPING,
    locrole='StreetAddress')
create_composite_loc(
    name="Composite_General",
    input_locs=[
        os.path.join(LOCATOR_DIR, "PtAddress_General.loc"),
        os.path.join(LOCATOR_DIR, "StAddress_General.loc"),
    ],
)
publish_locator(
    profile=PORTAL_PROFILE,
    locname="Composite_General",
    locdata=os.path.join(LOCATOR_DIR, "Composite_General.loc"),
    desc=(
        "Composite of point and street address locators. "
        "Intended for use by call-plotting applications."
    ),
    batchsize=1000,
    sharing="ORG",
    hosted_folder="Locators",
)

# # --- Standalone batch locators ---
# create_individual_loc(
#     layer=RCL_LAYER_NAME,
#     locname="StreetAddress_Standalone",
#     version="CURRENT_VERSION",
# )
# create_individual_loc(
#     layer=SSAP_LAYER_NAME,
#     locname="PointAddress_Standalone",
#     version="CURRENT_VERSION",
# )
# publish_locator(
#     profile=PORTAL_PROFILE,
#     locname="StreetAddress_Standalone",
#     locdata=os.path.join(LOCATOR_DIR, "StreetAddress_Standalone.loc"),
#     desc="Streets-only locator for use in batch geocoding.",
#     batchsize=5000,
#     sharing="ORG",
#     hosted_folder="Locators",
# )
# publish_locator(
#     profile=PORTAL_PROFILE,
#     locname="PointAddress_Standalone",
#     locdata=os.path.join(LOCATOR_DIR, "PointAddress_Standalone.loc"),
#     desc="Address-only locator for use in batch geocoding.",
#     batchsize=5000,
#     sharing="ORG",
#     hosted_folder="Locators",
# )

# --- Distance marker and other POI locators ---
dist_marker_locs = [
    os.path.join(LOCATOR_DIR, f"POI_DistMrks{i}.loc") for i in range(1, 7)
]
for i, loc_path in enumerate(dist_marker_locs, start=1):
    create_individual_loc(
        layer="DistanceMarkers",
        locname=f"POI_DistMrks{i}",
        field_mapping=f"POI.PLACE_NAME DistanceMarkers.Label{i}",
        locrole='POI',
        version="CURRENT_VERSION",
    )

create_composite_loc(
    name="Composite_Distmarkers",
    input_locs=dist_marker_locs,
)
publish_locator(
    profile=PORTAL_PROFILE,
    locname="POI_DistanceMarkers",
    locdata=os.path.join(LOCATOR_DIR, "composite_distmarkers.loc"),
    desc=(
        "Includes different combinations of distance marker "
        "names and types for searching purposes."
    ),
    batchsize=10000,
    sharing="ORG",
    hosted_folder="Locators",
)

# --- MLGW Units locator ---
create_individual_loc(
    layer="MLGW_Units",
    locname="PointAddress_MLGW_Units",
    field_mapping=MLGW_FIELD_MAPPING,
    locrole="PointAddress",
    version="CURRENT_VERSION")
publish_locator(
    profile=PORTAL_PROFILE,
    locname="PointAddress_MLGW_Units",
    locdata=os.path.join(LOCATOR_DIR, "PointAddress_MLGW_Units.loc"),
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

print(f"Locator rebuild and publishing complete. "
        f"Elapsed: {(time.time() - start_time) / 60:.2f} min\n")