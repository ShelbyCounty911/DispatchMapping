# Script that automates the update process for Radius Plus.
# By Bruno Blanco for Shelby County TN Emergency Communications District
# Version 1.0.0 released to production on Nov 25th, 2024.

import re
from arcgis.gis import GIS
from arcgis.gis import SharingLevel
import os
import arcpy
import datetime
import logging
import time
import requests
import pandas as pd

# Critical parameters. Edit as needed
root_dir = '\\\\sc911-gis01.int.shelbycounty911.org\\gis'  # Local directory where locators are saved
ags_conn = 'C:\\GIS\\Automation\\Radius\\RadiusUpdates\\arcgis_server_connection.ags'
agol_profile_name = 'agol'
portal_profile_name = 'portal'
rcl_re_values = ['rcl', 'road', 'centerline']
ssap_re_values = ['ssap', 'address', 'structure']
poi_re_values = ['poi', 'point_of_interest', "marker", "mrk"]
ssap_field_mapping = ['PointAddress.FEATURE_ID AddressPoints.OBJECTID',
                      'PointAddress.HOUSE_NUMBER AddressPoints.stnum',
                      'PointAddress.STREET_PREFIX_DIR AddressPoints.predir',
                      'PointAddress.STREET_PREFIX_TYPE AddressPoints.pretype',
                      'PointAddress.STREET_NAME AddressPoints.name',
                      'PointAddress.STREET_SUFFIX_TYPE AddressPoints.type',
                      'PointAddress.STREET_SUFFIX_DIR AddressPoints.sufdir',
                      'PointAddress.FULL_STREET_NAME AddressPoints.address',
                      'PointAddress.SUB_ADDRESS_UNIT AddressPoints.unit_num',
                      'PointAddress.SUB_ADDRESS_UNIT_TYPE AddressPoints.unit_type',
                      'PointAddress.SUB_ADDRESS_LEVEL AddressPoints.floor',
                      'PointAddress.SUB_ADDRESS_BUILDING_UNIT AddressPoints.building',
                      'PointAddress.CITY AddressPoints.city',
                      'PointAddress.SUBREGION AddressPoints.county',
                      'PointAddress.REGION_ABBR AddressPoints.state',
                      'PointAddress.POSTAL AddressPoints.zip',
                      'PointAddress.POSTAL_EXT AddressPoints.zip4']
rcl_field_mapping = ['StreetAddress.FEATURE_ID RoadCenterlines.OBJECTID',
                     'StreetAddress.HOUSE_NUMBER_FROM_LEFT RoadCenterlines.l_f_add',
                     'StreetAddress.HOUSE_NUMBER_TO_LEFT RoadCenterlines.l_t_add',
                     'StreetAddress.HOUSE_NUMBER_FROM_RIGHT RoadCenterlines.r_f_add',
                     'StreetAddress.HOUSE_NUMBER_TO_RIGHT RoadCenterlines.r_t_add',
                     'StreetAddress.STREET_PREFIX_DIR RoadCenterlines.predir',
                     'StreetAddress.STREET_PREFIX_TYPE RoadCenterlines.pretype',
                     'StreetAddress.STREET_NAME RoadCenterlines.name',
                     'StreetAddress.STREET_SUFFIX_TYPE RoadCenterlines.type',
                     'StreetAddress.STREET_SUFFIX_DIR RoadCenterlines.sufdir',
                     'StreetAddress.CITY_LEFT RoadCenterlines.city_l',
                     'StreetAddress.CITY_RIGHT RoadCenterlines.city_r',
                     'StreetAddress.SUBREGION_LEFT RoadCenterlines.county_l',
                     'StreetAddress.SUBREGION_RIGHT RoadCenterlines.county_r',
                     'StreetAddress.REGION_ABBR_LEFT RoadCenterlines.state_l',
                     'StreetAddress.REGION_ABBR_RIGHT RoadCenterlines.state_r',
                     'StreetAddress.POSTAL_LEFT RoadCenterlines.zip_l',
                     'StreetAddress.POSTAL_RIGHT RoadCenterlines.zip_r']
poi_field_mapping = ['POI.PLACE_NAME DistanceMarkers.gcLabel4']

# Optional/default parameters. Edit as needed
default_portal_username = "sc911admin"
default_agol_username = "Brunoblanco"
enterprise_url = 'https://arcgis.shelbycounty911.org'
agol_url = 'https://scecd.maps.arcgis.com/home'
locator_path = os.path.join(root_dir, "Locators")
loc_download_path = os.path.join(locator_path, 'Data')
ssap_name = 'AddressPoints'  # Used when saving files in local GDBs
rcl_name = 'RoadCenterlines'  # Used when saving files in local GDBs
home_dir = os.path.expanduser("~")
downloads_dir = f"{home_dir}\\AppData\\Local\\Temp"  # Temp downloads location

# Configure logging to output to the console
logging.basicConfig(level=logging.ERROR, format="%(asctime)s - %(levelname)s - %(message)s") # Change to INFO as needed

# Set overwrite env to true
arcpy.env.overwriteOutput = True


def ask_yes_no(question):
    """Generic yes or no input function"""
    while True:
        response = input(question + " (yes/no): ").strip().lower()  # Get input and normalize it
        if response in ['yes', 'y']:
            return True
        elif response in ['no', 'n']:
            return False
        else:
            print("Invalid response. Please answer 'yes' or 'no'")


def cleanup_local_files(dirpath, filetype, pattern, del_index):
    """Clean up local files in a given directory based on pattern and index"""

    # Search dir for matching files using regex
    re_pattern = re.compile(pattern, flags=re.IGNORECASE)
    matching_files = [
        file for file in os.listdir(dirpath)
        if file.endswith(filetype) and re_pattern.search(file)]

    if len(matching_files) > del_index:     # a del_index of 0 means "delete all." Ignored if no files found
        # Sort by last modified time (newest first)
        matching_files.sort(
            key=lambda file: os.path.getmtime(os.path.join(dirpath, file)),
            reverse=True)

        # Delete files starting from del_index
        for file_to_delete in matching_files[del_index:]:
            full_path = os.path.join(dirpath, file_to_delete)
            try:
                os.remove(full_path)
            except Exception as exc:
                print(f"An error occurred while attempting to delete {file_to_delete}: {exc}")


def check_and_validate_profile(profile):
    """Check if an ArcGIS Online or Portal profile exists and is valid. Creates it if necessary."""
    # Try to create a GIS object using the profile
    try:
        gis = GIS(profile=profile, verify_cert=False)
        if gis and gis.users.me:
            print(f"Successfully connected to '{profile}'. Proceeding...")
            return True
    except Exception as e:
        print(f"Connection using profile '{profile}' is invalid. Error: {e}. Proceeding with profile creation...")

    # Prompt for manual credentials if the profile is invalid or not found
    print(f"Profile '{profile}' not found or is invalid. Please enter credentials to create it.")
    url = input("Enter URL: ")
    username = input("Enter username: ")
    password = input("Enter password: ")

    try:
        gis = GIS(url=url, username=username, password=password, profile=profile, verify_cert=False)
        if gis and gis.users.me:
            print(f"Profile '{profile}' created and saved successfully.")
            return True
        else:
            print(f"Failed to create profile '{profile}'. Please check your details.")
    except Exception as e:
        print(f"Failed to create profile '{profile}': {e}")
    return False


def check_hosted_layer(profile, item_id):
    """Check for the hosted layers that are needed to build geocoders"""
    # Note: 'prof' is included here to allow the user to download any data that lives in portal too

    gis = GIS(profile=profile, verify_cert=False)  # Load saved profile

    try:    # Get item based on item id
        item = gis.content.get(item_id)     # Get item based on the item id
        if "layers" in item:    # Print and return the item if it exists. Return error otherwise
            for layer in item.layers:
                print(f"Layer to download locally: {layer.properties.name} (Item ID: {item_id})")
                return item
        else:
            print(f"Error getting layer with item id: '{item_id}'")
    except Exception as e:
        print(f"An error occurred: {e}")


def check_local_conn(conn_type, dirpath):
    """Check connectivity of local layers like SQL and shared folders"""
    # Standardize connection type
    conn_type = conn_type.upper()

    # Verify connections
    if conn_type in ['SHARED', 'SHARED_FOLDER', 'SHARED_DIR', 'FOLDER', 'DIR']:
        try:
            if os.listdir(dirpath):
                print(f"Connection to shared directory '{dirpath}' is valid")
                return True
            else:
                raise ValueError(f"Could not connect to shared directory '{dirpath}'. "
                                 f"Verify connectivity and try again.")
        except Exception as e:
            print(f"Error accessing shared directory: {e}")
    else:
        print(f"{conn_type} is not a valid connection type. If intended, add it to the list in 'check_local_conn'")


def fetch_all_features_by_chunks(layer, chunk_size=10000, retry_chunk_size=2000):
    """Fetches all features from a hosted feature layer in chunks, with retry on smaller ranges if needed."""
    stats = layer.query(out_statistics=[
        {"statisticType": "MAX", "onStatisticField": "OBJECTID", "outStatisticFieldName": "max_id"}
    ])
    max_id = stats.features[0].attributes["max_id"]     # Gets max number of objects to download

    dfs = []    # Empty list to append chunks to
    failed_chunks = []      # Empty list to report *failed* chunks

    def try_query(query_start, query_end):
        where = f"OBJECTID >= {query_start} AND OBJECTID < {query_end}"
        try:
            chunk = layer.query(where=where, out_sr=2274)
            if hasattr(chunk, 'sdf') and not chunk.sdf.empty:
                return chunk.sdf
        except Exception as e:
            print(f"[Chunk Error] Skipping {where} — {e}")
        return None

    for oid_start in range(0, max_id + 1, chunk_size):
        oid_end = min(oid_start + chunk_size, max_id + 1)
        print(f"Querying: OBJECTID >= {oid_start} AND OBJECTID < {oid_end}")

        df = try_query(oid_start, oid_end)

        if df is not None:
            dfs.append(df)
        else:
            # Retry with smaller sub-chunks
            print(f"⚠️ Retrying with smaller chunks: {retry_chunk_size}")
            for sub_start in range(oid_start, oid_end, retry_chunk_size):
                sub_end = min(sub_start + retry_chunk_size, oid_end)
                print(f"Retrying: OBJECTID >= {sub_start} AND OBJECTID < {sub_end}")
                sub_df = try_query(sub_start, sub_end)
                if sub_df is not None:
                    dfs.append(sub_df)
                else:
                    failed_chunks.append((sub_start, sub_end))

    if failed_chunks:
        print(f"\n⚠️ {len(failed_chunks)} sub-chunk(s) failed:")
        for start, end in failed_chunks:
            print(f"- OBJECTID range: {start} to {end - 1}")

    if dfs:
        return pd.concat(dfs, ignore_index=True)
    else:
        raise ValueError("No features retrieved from the layer.")


def download_files(dpath, gdb_name, layer_name, item_id):
    """Downloads and saves a hosted feature layer using a spatial dataframe"""

    new_gdb_path = os.path.join(str(downloads_dir), gdb_name)       # gdb to save temp data
    new_fc = os.path.join(new_gdb_path, layer_name)                 # name of fc in temp gdb
    existing_gdb_path = os.path.join(str(dpath), gdb_name)          # gdb to save final data
    existing_fc = os.path.join(existing_gdb_path, layer_name)       # name of fc in final gdb

    try:
        item = check_hosted_layer(agol_profile_name, item_id)
        if not item:
            raise ValueError(f"Could not find item with ID {item_id}")

        new_layer = item.layers[0]
        sdf = fetch_all_features_by_chunks(new_layer)

        # Ensure temp gdb exists
        if not arcpy.Exists(new_gdb_path):
            arcpy.CreateFileGDB_management(downloads_dir, gdb_name)
        elif arcpy.Exists(new_fc):
            arcpy.Delete_management(new_fc)

        # Save spatial dataframe to feature class
        sdf.spatial.to_featureclass(location=new_fc)

    except Exception as e:
        print(f"[Download Error] {e}")
        return

    try:
        # Ensure that destination gdb exists
        if not arcpy.Exists(existing_gdb_path):
            arcpy.CreateFileGDB_management(dpath, gdb_name)
        elif arcpy.Exists(existing_fc):
            arcpy.Delete_management(existing_fc)

        # Copy the downloaded fc to the final destination
        arcpy.management.Copy(new_fc, existing_fc)
        print(f"{layer_name} successfully saved to {existing_gdb_path}")

        # Delete temp gdb when finished copying data
        arcpy.Delete_management(new_gdb_path)
        print(f"Temporary gdb in {new_gdb_path} has been deleted")

    except Exception as e:
        print(f"[Copy Error] {e}")


def copy_files(source_layer, source_gdb, dest_layer, dest_gdb):
    """Copy files from existing directory in the file system to temp 'staging' folder"""

    # Set up layers for handling layer on
    dest_gdb_name = os.path.basename(dest_gdb)
    dest_gdb_path = os.path.dirname(dest_gdb)
    source_fc = os.path.join(source_gdb, source_layer)  # Needs to be passed as a full path
    dest_fc = os.path.join(dest_gdb, dest_layer)    # Needs to be passed as a full path

    if not arcpy.Exists(source_gdb):
        print(f"'{source_gdb}' does not exist. Source data must exist in order to proceed.")
        return
    try:
        if not arcpy.Exists(dest_gdb):
            print(f"'{dest_gdb}' does not exist. Creating it...")
            arcpy.CreateFileGDB_management(out_folder_path=dest_gdb_path, out_name=dest_gdb_name)
        if arcpy.Exists(dest_fc):
            arcpy.management.Delete(dest_fc)
        arcpy.management.Copy(in_data=source_fc, out_data=dest_fc)
        print(f"{source_fc} successfully copied to {dest_gdb}")
    except Exception as e:
        print(f"An error occurred while attempting to copy {source_fc} to {dest_gdb}: {e}")


def get_local_locator(dpath, locname):
    """Find and fetch local locator files (.loc and .loz)"""
    # Append extensions if not already present
    loc = locname if locname.endswith('.loc') else f"{locname}.loc"
    loz = locname if locname.endswith('.loz') else f"{locname}.loz"

    # Walk through the directory and search for both files
    loc_full_path, loz_full_path = None, None
    for root, _, files in os.walk(dpath):
        if loc in files:
            loc_full_path = os.path.join(root, loc)
        if loz in files:
            loz_full_path = os.path.join(root, loz)
        if loc_full_path and loz_full_path:
            break  # Exit early if both files are found
    return loc_full_path, loz_full_path # return both paths


def create_individual_loc(layer, locname, version):
    """Create or rebuild a local locator."""

    # Set local locator location and data.
    local_gdb_name = "LocatorData.gdb"
    loc_data = os.path.join(root_dir, "Locators", "Data", local_gdb_name, layer)
    folder = os.path.join(root_dir, "Locators")
    loc, _ = get_local_locator(dpath=folder, locname=locname)  # retrieving this way to avoid issues with Nones

    # Fetch field mapping and their respective roles, then set up the primary reference table according to the role
    ssap_re_pattern = r'(' + '|'.join(ssap_re_values) + r')'
    rcl_re_pattern = r'(' + '|'.join(rcl_re_values) + r')'
    poi_re_pattern = r'(' + '|'.join(poi_re_values) + r')'

    # Use RegEx to automatically match the incoming layer name
    if re.search(pattern=ssap_re_pattern, string=layer, flags=re.IGNORECASE):
        field_mapping = ssap_field_mapping
        field_mapping_role = 'PointAddress'
    elif re.search(pattern=rcl_re_pattern, string=layer, flags=re.IGNORECASE):
        field_mapping = rcl_field_mapping
        field_mapping_role = 'StreetAddress'
    elif re.search(pattern=poi_re_pattern, string=layer, flags=re.IGNORECASE):
        field_mapping = poi_field_mapping
        field_mapping_role = 'POI'
    else:
        print(f"Could not match {layer} to any of the recognized regex keywords in: "
              f"{ssap_re_pattern}, {rcl_re_pattern}. "
              f"Add appropriate values to the '<layer name>_field_mapping' dict set at the beginning of the script")
        return

    # Format ref data. Needs to be in this specific format for arcpy
    primary_ref_data = f"{loc_data} {field_mapping_role}"

    # Check for None types
    if field_mapping is None or primary_ref_data is None:
        print(f"Problem fetching parameters for {layer}. Returned values are: "
              f"Locator source data - {field_mapping}. Field mapping - {primary_ref_data}")
        print("Exiting tool...")
        return

    # Create a new locator if it doesn't already exist
    try:
        if loc is None:
            loc = os.path.join(folder, f"{locname}.loc")
            print("Locator does not exist currently. "
                  f"Using default location of '{folder}' for new '{locname}' locator")
            arcpy.geocoding.CreateLocator(
                country_code="USA",
                primary_reference_data=primary_ref_data,
                field_mapping=field_mapping,
                out_locator=loc,
                language_code="ENG",
                precision_type="GLOBAL_HIGH",
                version_compatibility=version)
            print(f"\n{loc} created successfully.")
        # Else assume that the locator already exists
        else:
            # And attempt to rebuild it
            try:
                arcpy.geocoding.RebuildAddressLocator(loc)
                print(f"{loc} rebuilt successfully.")
            except Exception as exc:
                print(f"Could not rebuild locator named '{locname}'. A lock may cause this. Close all applications"
                      f"like ArcGIS Pro and try again."
                      f"Error message:{exc}")
    except arcpy.ExecuteError:
        print(f"ArcPy error: {arcpy.GetMessages(2)}")


def create_composite_loc(name, input_locs):
    """Create composite address locator from a list of individual locators"""

    # Make sure that the input locators exist before proceeding
    for loc in input_locs:
        if not arcpy.Exists(loc):
            raise FileNotFoundError(f"Missing locator: {loc}")

    # Format list of locators properly
    in_address_locators = []
    for loc in input_locs:
        ref_name = os.path.splitext(os.path.basename(loc))[0][:14]  # ref_name has a character limit of 14
        in_address_locators.append(f"{loc} {ref_name}")

    # Define the field mapping. Consider making this an argument if needing to customize it
    address_field_mapping = [
        ("Address", 99, 100),
        ("Address2", 99, 100),
        ("Address3", 99, 100),
        ("Neighborhood", 49, 50),
        ("City", 49, 50),
        ("Subregion", 49, 25),  # Alias of "County"
        ("Region", 49, 25), # Alias of "State"
        ("Postal", 19, 5),
        ("PostalExt", 19, 4),
        ("CountryCode", 99, 5)]

    # Set up the final field mapping
    field_map_parts = []
    for field_name, field_len, field_display_len in address_field_mapping:
        alias = "County" if field_name == "Subregion" else field_name
        header = f'{field_name} "{alias}" true true false {field_display_len} Text 0 0,First,#'

        # Append all locators for this field in one line
        field_sources = ','.join(f"{locator},{field_name},0,{field_len}" for locator in input_locs)
        field_map_parts.append(f"{header},{field_sources};")
    field_mapping = ''.join(field_map_parts).rstrip(';')

    # Create the composite if it does not already exist. Skip otherwise
    composite_loc_path = os.path.join(root_dir, "Locators", f"{name}.loc")
    if os.path.exists(composite_loc_path):
        print(f"{composite_loc_path} already exists. Skipping...")
        return
    if len(input_locs) < 2:
        print(f"At least two locators are required to create a composite locator. Yet {len(input_locs)} were provided.")
        raise ValueError("At least two locators are required to create a composite locator.")
    else:
        try:
            in_address_locators_str = ';'.join(in_address_locators).strip(';')
            print(in_address_locators_str)
            arcpy.geocoding.CreateCompositeAddressLocator(
                in_address_locators=in_address_locators_str,
                in_field_map=field_mapping,
                out_composite_address_locator=composite_loc_path)
            print(f"Successfully created {composite_loc_path}")
        except Exception as exc:
            arcpy.AddError(f"An unexpected error occurred: {exc}")


def publish_locator(profile, locname, locdata, desc, batchsize, sharing, hosted_folder):
    """Publish individual or composite locators."""

    # Define paths and connect to portal
    sddraft_path = os.path.join(downloads_dir, locname + ".sddraft")
    sd_path = os.path.join(downloads_dir, locname + ".sd")
    gis = GIS(profile=profile, verify_cert=False)

    try:    # Attempt to publish locator
        # Step 1: Create a definition draft
        arcpy.CreateGeocodeSDDraft(
            loc_path=locdata, out_sddraft=sddraft_path, service_name=locname, server_type='ARCGIS_SERVER',
            connection_file_path=ags_conn, folder_name=hosted_folder, summary=desc, max_result_size=5,
            max_batch_size=batchsize, suggested_batch_size=batchsize, overwrite_existing_service=True)
        # Step 2: Stage and upload the service definition
        arcpy.server.StageService(sddraft_path, sd_path)
        arcpy.UploadServiceDefinition_server(in_sd_file=sd_path, in_server=enterprise_url + '/server')
    except Exception as exc:
        arcpy.AddError(f"An error occurred while trying to upload service definition. {exc}")
        return None

    finally:    # Step 3: Clean up temporary files
        if os.path.exists(sddraft_path):
            os.remove(sddraft_path)
        if os.path.exists(sd_path):
            os.remove(sd_path)

    try:    # Step 4: Share the item
        search_result = gis.content.search(f"title:{locname}", item_type='Geocode Service', max_items=2)

        if not search_result:
            raise ValueError(f"Locator '{locname}' not found. Please check portal connection and permissions.")
        elif len(search_result) > 1:
            raise ValueError(f"Multiple services with the name '{locname}' found. Ensure unique naming.")
        item = search_result[0]

        # Step 5: Move item to folder and set sharing
        item.move(hosted_folder)
        item.sharing.sharing_level = sharing
        print(f"Locator '{locname}' published and shared successfully.")
    except Exception as exc:
        print(f"An error occurred in sharing: {exc}")
        return None


def create_vtpk(proj_path, proj_name, map_index, vtpkname):
    """Recreate vector tile packages and publish them"""
    # Set up static params
    date_time = datetime.datetime.now().strftime("%Y%m%d%H%M%S")
    aprx_path = os.path.join(proj_path, proj_name)
    vtpk_folder = os.path.join(proj_path, "VectorTilePackages")
    tile_index = os.path.join(vtpk_folder, "VTPK_Data.gdb", "VTPK_Index")

    # Open the ArcGIS Pro project (.aprx) that contains the maps to package and prepare to create the vtpk file
    project = arcpy.mp.ArcGISProject(str(aprx_path))
    proj_map = project.listMaps()[map_index]
    new_vtpk = os.path.join(vtpk_folder, f"{vtpkname}_{date_time}.vtpk")  # Eg: \dir\WithImagery_20241113.vtpk

    # Create vector tile index. Overwrite existing file if necessary
    arcpy.CreateVectorTileIndex_management(in_map=proj_map, service_type="ONLINE", out_featureclass=tile_index)

    # Create new vtpk
    try:
        arcpy.CreateVectorTilePackage_management(
            in_map=proj_map,
            output_file=new_vtpk,
            tile_structure='INDEXED',
            min_cached_scale=295828763.7957775,
            max_cached_scale=141.062147,
            index_polygons=tile_index,
            summary=f"Shelby County 9-1-1 Vector Tile Package ({vtpkname})",
            tags='Radius')
        print(f"Successfully created {new_vtpk}")
    except arcpy.ExecuteError:
        logging.error("Error creating vector tile package: %s", arcpy.GetMessages(2))
        return None
    return new_vtpk


def publish_vtpk(itemid, name, description):
    """Publish vector tile packages and replace existing hosted tile layers to preserve ItemIDs"""

    # Connect to arcgis online using a saved profile and set static params
    gis = GIS(profile='agol', verify_cert=False)
    date_time = datetime.datetime.now().strftime("%Y%m%d%H%M%S")  # Attached to svc name to avoid duplicate issues
    dirpath = f"{root_dir}\\Radius\\VectorTilePackages"  # Could be made an argument if needed
    arcpy.env.overwriteOutput = True

    # # Preemptively restart publishing services to avoid bug with Enterprise 11.4
    # restart_url_base = f"{enterprise_url}/admin/services/System/PublishingTools.GPServer"
    # headers = {"Content-Type": "application/x-www-form-urlencoded"}
    # params = {"f": "json", "token": gis._con.token}     # Necessary if we don't want to hardcode credentials
    # requests.post(url=f"{restart_url_base}/stop", data=params, headers=headers, verify=False)
    # requests.post(url=f"{restart_url_base}/start", data=params, headers=headers, verify=False)

    # Fetch local vtpk file
    vtpk_files = [file for file in os.listdir(dirpath) if file.endswith('.vtpk')]
    matching_file = [f for f in vtpk_files if name in f]

    # Return the matching file
    if len(matching_file) != 1:
        print(f"Error: Expecting exactly ONE vector tile package in {dirpath}. Got {len(matching_file)} instead")
        return None
    full_vtpk_path = os.path.join(dirpath, matching_file[0])

    # Upload vector tile package file to arcgis online
    item_properties = {
        "title": f"RadiusBasemap_{name}_{date_time}",  # Example: RadiusBasemap_WithImagery_20241115113701
        "tags": 'Radius',
        "type": 'Vector Tile Package',
        "category": 'Vector Tile Package',
        "description": description,
        "override": True}

    # Create folder if it doesn't already exist
    folder_name = "Vector Tile Layers"
    existing_folder = gis.content.folders.get(folder_name)
    folder = gis.content.folder.create(folder_name) if existing_folder is None else existing_folder

    # Upload vtpk to arcgis online
    vtpk_item = folder.add(item_properties, full_vtpk_path)

    # Publish new item, replace existing, and share with org
    if vtpk_item:   # Ensure that the add operation completes before proceeding
        # Using a Future object, make sure that it has been resolved:
        vtpk_item = vtpk_item.result() if hasattr(vtpk_item, 'result') else vtpk_item
        vtpk_service_item = vtpk_item.publish()
        search_results = gis.content.search(query=f"id:{itemid}", max_items=1)
        desired_title = f"RadiusBasemap_{name}"  # Title without date suffix

        if len(search_results) > 0:
            try:
                # Replace existing item in arcgis online. Old version is archived. Set Sharing to Org
                gis.content.replace_service(itemid, vtpk_service_item.id)

                # Ensure the resulting portal item uses the name without the date suffix
                try:
                    existing_item = gis.content.get(itemid)
                    if existing_item:
                        existing_item.update({'title': desired_title})
                        existing_item.sharing.sharing_level = SharingLevel.ORG
                except Exception as exc:
                    print(f"Warning: could not update title for replaced item: {exc}")

                print(f"Successfully published 'RadiusBasemap_{name}_{date_time}'")
            except arcpy.ExecuteError:
                print(f"Error publishing vector tile package: {arcpy.GetMessages(1)}")
        else:
            # No existing item to replace — ensure the newly uploaded item has the date removed
            try:
                vtpk_item.update({'title': desired_title})
            except Exception as exc:
                print(f"Warning: could not update title for new item: {exc}")

            vtpk_item.sharing.sharing_level = SharingLevel.ORG
            print(f"ItemID '{itemid}' not found. Leaving new item as is")
            print("WARNING: Applications that depend on static ItemIDs may break")


def hosted_file_cleanup(re_pattern, layer_type, start_index):
    """Function specifically built to clean up old vector tile packages from arcgis online"""

    # Connect to arcgis online and list all services based on layer type
    gis = GIS(profile='agol', verify_cert=False)
    results = gis.content.search(query="*", item_type=layer_type, max_items=100)

    # Filter results using regex and sort by title in descending order
    pattern = re.compile(re_pattern, re.IGNORECASE)
    filtered_items = [item for item in results if pattern.search(item.title.strip())]
    sorted_items = sorted(filtered_items, key=lambda x: x.title, reverse=True)
    if not sorted_items:
        print("No matching items found.")
        return

    # Depending on the type of service, delete all or only older items
    index = 1 if start_index == 1 else 0
    items_to_delete = sorted_items[index:]
    for item in items_to_delete:
        try:
            item.delete(permanent=True)
            print(f"Deleted old item: {item.title}")
        except Exception as e:
            print(f"Error deleting item {item.title}: {e}")


# Step 1: Verify that both the ArcGIS Online and Portal profiles exist and can validate correctly
print("Step 1: Validating connectivity...")
start_time = time.time()
check_and_validate_profile(agol_profile_name)
check_and_validate_profile(portal_profile_name)
check_local_conn(conn_type='SHARED', dirpath=root_dir)
end_time = time.time()
print(f"Time lapsed: {(end_time - start_time)/60:.2f} minutes")
print(" ")  # Printing space for legibility of console messages


# Step 2: Download or copy layers that are needed for the locators
print("Step 2: Downloading/copying layers that are needed for the locators...")
start_time = time.time()  # Start timing
download_files(
    dpath=loc_download_path,
    gdb_name="LocatorData.gdb",
    layer_name=ssap_name,
    item_id='ab59956e886f403e8f427c2d675af4c3'
    )
download_files(
    dpath=loc_download_path,
    gdb_name="LocatorData.gdb",
    layer_name=rcl_name,
    item_id='075860be1be94e8785afd6da1b75944e'
    )
copy_files(
    source_layer=r'MapData\DistanceMarkers',
    source_gdb=os.path.join(root_dir, "Data", "Production.gdb"),
    dest_layer='DistanceMarkers',
    dest_gdb=os.path.join(root_dir, "Locators", "Data", "LocatorData.gdb"),
    )
end_time = time.time()  # End timing
print(f"Time lapsed: {(end_time - start_time)/60:.2f} minutes")
print(" ")  # Printing space for legibility of console messages


# Step 3: Search for and find all relevant locators both in the local file system and the hosting server
print("Step 3: Creating/rebuilding locators...")
start_time = time.time()  # Start timing

'''~~~~Call plotting locators. Rebuild individual ones, create composite if needed, and republish composite~~~~'''
create_individual_loc(layer='AddressPoints', locname='PtAddress_General', version="CURRENT_VERSION")
create_individual_loc(layer='RoadCenterlines', locname='StAddress_General', version="CURRENT_VERSION")
create_composite_loc(name='Composite_General', input_locs=[os.path.join(locator_path, "PtAddress_General.loc"),
                                                               os.path.join(locator_path, "StAddress_General.loc")])
publish_locator(profile=portal_profile_name, locname='Composite_General',
                locdata=locator_path + r'\Composite_General.loc',
                desc='Composite locator for use in call plotting applications. '
                     'Composed of individual point and street address locators',
                batchsize=1000, sharing='ORG',
                hosted_folder='Locators')

'''~~~~Standalone batch locators~~~~'''
create_individual_loc(layer='RoadCenterlines', locname='StreetAddress_Standalone', version="CURRENT_VERSION")
create_individual_loc(layer='AddressPoints', locname='PointAddress_Standalone', version="CURRENT_VERSION")
publish_locator(profile=portal_profile_name, locname='StreetAddress_Standalone',
                locdata=locator_path + r'\StreetAddress_Standalone.loc',
                desc='Streets-only locator for use in batch geocoding',
                batchsize=5000, sharing='ORG', hosted_folder='Locators')
publish_locator(profile=portal_profile_name, locname='PointAddress_Standalone',
                locdata=locator_path + r'\PointAddress_Standalone.loc',
                desc='Address-only locator for use in batch geocoding',
                batchsize=5000, sharing='ORG', hosted_folder='Locators')

'''~~~~POI locators~~~~'''
create_individual_loc(layer='DistanceMarkers', locname='POI_DistMrks1', version="CURRENT_VERSION")
create_individual_loc(layer='DistanceMarkers', locname='POI_DistMrks2', version="CURRENT_VERSION")
create_individual_loc(layer='DistanceMarkers', locname='POI_DistMrks3', version="CURRENT_VERSION")
create_individual_loc(layer='DistanceMarkers', locname='POI_DistMrks4', version="CURRENT_VERSION")
create_individual_loc(layer='DistanceMarkers', locname='POI_DistMrks5', version="CURRENT_VERSION")
create_individual_loc(layer='DistanceMarkers', locname='POI_DistMrks6', version="CURRENT_VERSION")
create_composite_loc(name='Composite_Distmarkers',
                     input_locs=[os.path.join(locator_path, "POI_DistMrks1.loc"),
                                 os.path.join(locator_path, "POI_DistMrks2.loc"),
                                 os.path.join(locator_path, "POI_DistMrks3.loc"),
                                 os.path.join(locator_path, "POI_DistMrks4.loc"),
                                 os.path.join(locator_path, "POI_DistMrks5.loc"),
                                 os.path.join(locator_path, "POI_DistMrks6.loc"),])
publish_locator(profile=portal_profile_name, locname='POI_DistanceMarkers',
                locdata=locator_path + r'\composite_distmarkers.loc',
                desc='includes different variations of distance marker names and types',
                batchsize=10000, sharing='ORG', hosted_folder='Locators')

end_time = time.time()  # End timing
print(f"Time lapsed: {(end_time - start_time)/60:.2f} minutes")
print(" ")  # Printing space for legibility of console messages

# Next up are:
# POI_Parks
# POI_RailPosts
# POI_Railroad
# POI_Parcels
# Add aliases to street address locators


# Step 4: Rebuild and publish VTPK files
print("Step 4: Rebuilding and publishing vector tile packages...")
start_time = time.time()  # Start timing
download_path = os.path.join(root_dir, "Radius")
vtpk_path = os.path.join(download_path, "VectorTilePackages")

# Note: the itemIDs to replace are the vector tile packages themselves, NOT the hosted layers
create_vtpk(proj_path=download_path, proj_name=f'Radius Dispatch Map.aprx', map_index=0, vtpkname='WithoutImagery')
cleanup_local_files(dirpath=vtpk_path, filetype=r'.vtpk', pattern='WithoutImagery', del_index=1)
publish_vtpk(itemid='e39d1c8c10e9469d8c66f1d2745f12aa', name='WithoutImagery',
             description='Basemap of Shelby County, TN in the form of a vector tile layer. '
             'This basemap includes layers like address points and road centerlines that are critical for 9-1-1 call taking. '
             'This basemap is intended to be used as a background for dispatch mapping applications '
             '- with this version being specifically designed to be used WITHOUT an imagery layer.')

create_vtpk(proj_path=download_path, proj_name=f'Radius Dispatch Map.aprx', map_index=1, vtpkname='WithImagery')
cleanup_local_files(dirpath=vtpk_path, filetype=r'.vtpk', pattern='WithImagery', del_index=1)
publish_vtpk(itemid='45e01684cb5d43179521d03b4cdec3a2', name='WithImagery',
             description='Basemap of Shelby County, TN in the form of a vector tile layer. '
             'This basemap includes layers like address points and road centerlines that are critical for 9-1-1 call taking. '
             'This basemap is intended to be used as a background for dispatch mapping applications - '
             'with this version being specifically designed to be used WITHOUT an imagery layer.')

end_time = time.time()  # End timing
print(f"Time lapsed: {(end_time - start_time)/60:.2f} minutes")
print(" ")  # Printing space for legibility of returned text


# Step 5: Clean up any remaining old files locally and in Portal
print("Step 5: Cleaning up old files locally and in portal...")
start_time = time.time()  # Start timing

# Note: Using RegEx and sorting to find old layers to delete in arcgis online. Be careful with RegEx edits.
hosted_file_cleanup(re_pattern=r"WithoutImagery_\d{14}", layer_type="Vector Tile Package", start_index=0)
hosted_file_cleanup(re_pattern=r"Without_Imagery_\d{4}_\d{2}_\d{2}_\d{2}_\d{2}", layer_type="Vector Tile Service", start_index=0)
hosted_file_cleanup(re_pattern=r"WithImagery_\d{14}", layer_type="Vector Tile Package", start_index=0)
hosted_file_cleanup(re_pattern=r"With_Imagery_\d{4}_\d{2}_\d{2}_\d{2}_\d{2}", layer_type="Vector Tile Service", start_index=0)
print("Done cleaning up old files")

end_time = time.time()  # End timing
print(f"Time lapsed: {(end_time - start_time)/60:.2f} minutes")
print(" ")  # Printing space for legibility of returned text

