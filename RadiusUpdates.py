# Script that checks for the existence of locators and creates them if necessary. It rebuilds them as well.
# By Bruno Blanco for Shelby County TN Emergency Communications District


import re
from arcgis.gis import GIS
import os
import arcpy
import datetime
import logging
import time

# Critical parameters. Always make sure that they are correct
agol_url = 'https://scecd.maps.arcgis.com'
portal_url = 'https://arcgis.shelbycounty911.org/portal'
agol_profile_name = 'agol'
portal_profile_name = 'portal'
locator_folder = r"\\10.10.30.59\gis\Locators"  # Local directory where locators are saved
local_gdb_dir = r"\\10.10.30.59\gis\Locators\Data"  # Local directory where data for locators is saved
ags_conn = "C:\\GIS\\Automation\\Radius\\Radius Updates\\arcgis_server_connection.ags"

# Critical default parameters. Should always work, but can be changed as needed
rcl_re_values = ['rcl', 'road', 'centerline']
ssap_re_values = ['ssap', 'address', 'structure']
ssap_field_mapping = ['PointAddress.HOUSE_NUMBER AddressPoints.STNUM',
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
                      'PointAddress.POSTAL_EXT AddressPoints.ZIP4',
                      ]
rcl_field_mapping = ['StreetAddress.HOUSE_NUMBER_FROM_LEFT RoadCenterlines.L_F_ADD',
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
                     'StreetAddress.POSTAL_RIGHT RoadCenterlines.ZIP_R'
                     ]
home_dir = os.path.expanduser("~")
downloads_dir = f"{home_dir}\\AppData\\Local\\Temp"  # Temp downloads location

# Optional default parameters. Edit as needed
server_url = 'https://arcgis.shelbycounty911.org/server'
default_portal_username = "sc911admin"
default_agol_username = "Brunoblanco"
local_gdb_name = "LocatorData.gdb"
ssap_name = 'AddressPoints'  # Used when saving files in local GDBs
rcl_name = 'RoadCenterlines'  # Used when saving files in local GDBs


# Configure logging to output to the console
logging.basicConfig(
    level=logging.ERROR,  # Change to INFO if troubleshooting
    format="%(asctime)s - %(levelname)s - %(message)s")


def ask_yes_no(question):
    """Generic yes or no input function"""
    while True:
        response = input(question + " (yes/no): ").strip().lower()  # Get input and normalize it
        if response in ['yes', 'y']:
            return True
        elif response in ['no', 'n']:
            return False
        else:
            print("Invalid response. Please answer 'yes' or 'no'.")


def cleanup_local_files(dirpath, filetype, pattern):
    """Clean up local files in a given directory"""

    # List all files that match the file type in the given dir and filter the ones that match the re pattern
    re_pattern = re.compile(pattern)  # Define a RegEx pattern
    files = [file for file in os.listdir(dirpath) if file.endswith(filetype)]
    matching_files = [file for file in files if re_pattern.search(file)]

    # Proceed to deletion only if more than 1 file is returned
    if len(matching_files) > 1:
        # First sort by time in descending order
        matching_files.sort(key=lambda file: os.path.getmtime(os.path.join(dirpath, file)), reverse=True)
        for file_to_delete in matching_files[1:]:  # Then loop through the folder and remove the oldest files
            try:
                os.remove(os.path.join(dirpath, file_to_delete))
                # print(f"Removed old version named: {file_to_delete}")
            except Exception as exc:
                print(f"An error occurred while attempting to delete {file_to_delete}: {exc}")
    else:
        # print(f"Only 1 file found in {dirpath}. Proceeding...")
        return


def check_and_validate_profile(profile):
    """Check if an ArcGIS Online or Portal profile exists and is valid. Creates it if necessary."""
    try:
        # Determine profile type and validate connection
        if re.search(pattern=r'agol|portal', string=profile, flags=re.IGNORECASE):
            # Attempt to load and validate the profile
            gis = GIS(profile=profile)
            if gis.users.me:
                print(f"Connection to '{profile}' is valid")
                return True
            else:
                print(f"Could not connect to '{profile}'")
                return False
        else:
            # If profile type is unknown, prompt for credentials to create it
            print(f"'{profile}' did not match expected 'agol' or 'portal' naming conventions")
            url = input("Enter URL: ")
            username = input("Enter username: ")
            password = input("Enter password: ")
            GIS(url=url, username=username, password=password, profile=profile)
            print(f"Profile '{profile}' created and saved successfully.")
            return True

    except Exception as e:
        print(f"An error occurred while checking or creating the profile '{profile}':", e)
        return False


def check_hosted_layer(profile, item_id):
    """Check for the hosted layers that are needed to build geocoders"""
    # Note: 'prof' is included here to allow the user to download any data that lives in portal too

    # Load the saved profile
    gis = GIS(profile=profile)

    try:
        item = gis.content.get(item_id)     # Get item based on the item id

        # Print and return the item if it exists. Return error otherwise
        if "layers" in item:
            for layer in item.layers:
                print(f"Layer to download locally: {layer.properties.name} (Item ID: {item_id})")
                return item
        else:
            print(f"Error getting layer with item id: '{item_id}'")
    except Exception as e:
        print(f"An error occurred: {e}")


def download_files(path, gdb_name, layer_name, item_id):
    """Verify that the local gdb and layers exist. Create if not. Then copy"""

    # Set the gdb locations and layer names
    new_gdb_path = os.path.join(downloads_dir, gdb_name)  # Temp gdb for downloads. Deleted at the end
    new_fc = f"{new_gdb_path}\\{layer_name}"
    existing_gdb_path = os.path.join(path, gdb_name)  # Existing gdb where final local copies of the data reside
    existing_fc = f"{existing_gdb_path}\\{layer_name}"

    # Get hosted layers from previous functions and save them in a temp downloads folder
    try:
        # Fetch layer
        item = check_hosted_layer(agol_profile_name, item_id)
        new_layer = item.layers[0]
        feature_set = new_layer.query(where="1=1")  # Gets all features

        # Create the file gdb if it does not exist
        if not arcpy.Exists(new_gdb_path):
            arcpy.CreateFileGDB_management(downloads_dir, gdb_name)
            feature_set.save(new_gdb_path, layer_name)      # Save feature set (layer) in the new empty gdb
        else:   # Save feature set (layer) in the existing gdb
            if arcpy.Exists(new_fc):
                arcpy.Delete_management(new_fc)             # Delete the existing fc if it already exists
                feature_set.save(new_gdb_path, layer_name)  # And write the new fc
            else:
                feature_set.save(new_gdb_path, layer_name)
    except Exception as e:
        print(f"An error occurred: {e}")

    # Then copy these layers to the existing permanent repository
    try:
        # Make sure that the gdb exists. Create it if not
        if not arcpy.Exists(existing_gdb_path):
            print(f"'{existing_gdb_path}' does not exist. Creating it...")
            arcpy.CreateFileGDB_management(path, gdb_name)

            # Then copy the data we just downloaded from the temp location to the permanent location
            arcpy.management.Copy(in_data=new_fc, out_data=existing_fc)
            print(f"{layer_name} successfully saved to {existing_gdb_path}")
            # If gdb already exists, skip its creation and copy data directly
        else:
            arcpy.management.Delete(existing_fc)    # Delete the existing feature class (override = delete + add)
            arcpy.management.Copy(in_data=new_fc, out_data=existing_fc)     # Then copy & paste the new layer
            print(f"{layer_name} successfully saved to {existing_gdb_path}")
    except Exception as e:
        print(f"An error occurred: {e}")


def get_locator_field_mapping(layer):
    """Fetch field mapping and roles for locator creation"""

    # Take incoming lists and convert them to a RegEx "or" pattern
    ssap_re_pattern = r'(' + '|'.join(ssap_re_values) + r')'
    rcl_re_pattern = r'(' + '|'.join(rcl_re_values) + r')'

    # Use RegEx to automatically match the incoming layer name
    if re.search(pattern=ssap_re_pattern, string=layer, flags=re.IGNORECASE):
        field_mapping = ssap_field_mapping
        field_mapping_role = 'PointAddress'
    elif re.search(pattern=rcl_re_pattern, string=layer, flags=re.IGNORECASE):
        field_mapping = rcl_field_mapping
        field_mapping_role = 'StreetAddress'

    else:
        print(f"Could not match {layer} to any of the recognized regex keywords in: "
              f"{ssap_re_pattern}, {rcl_re_pattern}. "
              f"Add appropriate values to the '<layer name>_field_mapping' dict set at the beginning of the script")
        return None, None

    return field_mapping, field_mapping_role


def get_local_locator(path, locname):
    """Find and fetch local locator"""

    # Ensure the locator names include the correct file extensions
    loc = locname if locname.endswith('.loc') else locname + '.loc'
    loz = locname + '.loz' if not locname.endswith('.loz') else locname

    # Initialize full paths
    loc_full_path, loz_full_path = None, None

    # Search the directory for matching locators
    for root, dirs, files in os.walk(path):
        if loc in files:
            loc_full_path = os.path.join(root, loc)
        if loz in files:
            loz_full_path = os.path.join(root, loz)

        # If both files are found, return immediately
        if loc_full_path and loz_full_path:
            return loc_full_path, loz_full_path

    return loc_full_path, loz_full_path


def create_individual_loc(layer, locname):
    """Create or rebuild a local locator"""

    # Set local locator location and data. Fetch from other functions as necessary
    loc_data = os.path.join(local_gdb_dir, local_gdb_name, layer)
    loc, _ = get_local_locator(path=locator_folder, locname=locname)  # retrieving this way to avoid issues with Nones
    _, loz = get_local_locator(path=locator_folder, locname=locname)  # retrieving this way to avoid issues with Nones

    # Check if source data exists
    if loc_data is None:
        print(f"Expecting source data with a layer name of {layer}. Yet, a NoneType was returned")
        return

    # Fetch field mapping and their respective roles, then set up the primary reference table according to the role
    field_mapping, field_mapping_role = get_locator_field_mapping(layer)
    primary_ref_data = f"{loc_data} {field_mapping_role}"  # Needs to be in this specific format for the locator

    # Check for None types
    if field_mapping is None or primary_ref_data is None:
        print(f"Problem fetching parameters for {layer}. Returned values are: "
              f"Locator source data - {field_mapping}. Field mapping - {primary_ref_data}")
        print("Exiting tool...")
        return

    try:
        # Create a new locator if it doesn't already exist
        if loc is None:
            loc = os.path.join(locator_folder, f"{locname}.loc")
            print(f"Using default location of '{locator_folder}' for new '{locname}' locator")
            arcpy.geocoding.CreateLocator(
                country_code="USA",
                primary_reference_data=primary_ref_data,
                field_mapping=field_mapping,
                out_locator=loc,
                language_code="ENG",
                precision_type="GLOBAL_HIGH")
            print(f"{loc} created successfully.")

        # Assume that the locator already exists
        else:
            # Attempt to rebuild existing locator
            try:
                arcpy.geocoding.RebuildAddressLocator(loc)
                print(f"{loc} rebuilt successfully.")

            except Exception as exc:
                if ask_yes_no(f"Could not rebuild {loc}. Delete it and create a new one now?") is True:
                    print("Note: The locator being open in a Pro project would cause a lock & return this error.")
                    os.remove(loc)  # If yes, remove the existing .loc
                    os.remove(str(loz))  # ...and the .loz

                    # And create it again
                    arcpy.geocoding.CreateLocator(
                        country_code="USA",
                        primary_reference_data=primary_ref_data,
                        field_mapping=field_mapping,
                        out_locator=loc,
                        language_code="ENG",
                        precision_type="GLOBAL_HIGH")
                    print(f"{loc} rebuilt successfully.")
                else:
                    print(f"Could not rebuild {loc}. {exc}")
                    exit()

    except arcpy.ExecuteError:
        print(f"ArcPy error: {arcpy.GetMessages(2)}")


def create_composite_loc(name, loc_type, loc1, loc1_role, loc2, loc2_role):
    """Create composite locators"""

    # Set field mapping for expected scenarios. Some degree of hardcoding is unfortunately necessary here
    PointStreetComposite = [f'Address "Address or Place" true true false 100 Text 0 0,First,#,'
                            f'{loc1},Address,0,99,{loc2},Address,0,99;'
                            f'Address2 "Address2" true true false 100 Text 0 0,First,#,'
                            f'{loc1},Address2,0,99,{loc2},Address2,0,99;'
                            f'Address3 "Address3" true true false 100 Text 0 0,First,#,'
                            f'{loc1},Address3,0,99,{loc2},Address3,0,99;'
                            f'Neighborhood "Neighborhood" true true false 50 Text 0 0,First,#,'
                            f'{loc1},Neighborhood,0,49,{loc2},Neighborhood,0,49;'
                            f'City "City" true true false 50 Text 0 0,First,#,'
                            f'{loc1},City,0,49,{loc2},City,0,49;'
                            f'Subregion "County" true true false 25 Text 0 0,First,#,'
                            f'{loc1},Subregion,0,49,{loc2},Subregion,0,49;'
                            f'Region "State" true true false 25 Text 0 0,First,#,'
                            f'{loc1},Region,0,49,{loc2},Region,0,49;'
                            f'Postal "ZIP" true true false 5 Text 0 0,First,#,'
                            f'{loc1},Postal,0,19,{loc2},Postal,0,19;'
                            f'PostalExt "ZIP4" true true false 4 Text 0 0,First,#,'
                            f'{loc1},PostalExt,0,19,{loc2},PostalExt,0,19;'
                            f'CountryCode "Country" true true false 5 Text 0 0,First,#,'
                            f'{loc1},CountryCode,0,99,{loc2},CountryCode,0,99']
    PoiComposite = ['pending']

    # Check whether the locator already exists in the default locator folder. Create it if not
    composite_loc_path = os.path.join(locator_folder, f"{name}.loc")
    if os.path.exists(composite_loc_path):
        print(f"{composite_loc_path} already exists. Proceeding...")
        return composite_loc_path
    else:
        # Determine field mapping based on locator type
        if loc_type == "PointStreetComposite":
            field_mapping = "; ".join(PointStreetComposite)  # Necessary because Esri requires this as single string
        elif loc_type == "PoiComposite":
            field_mapping = "; ".join(PoiComposite)  # Necessary because Esri requires this as a single string
        else:
            print(f"Expecting 'PointStreetComposite' or 'PoiComposite', but {loc_type} was passed instead. "
                  f"Note: These values are used to determine which kind of composite to create")
            field_mapping = None

        # Attempt to create a composite locator from scratch
        if field_mapping is not None:
            try:
                arcpy.geocoding.CreateCompositeAddressLocator(
                    in_address_locators=f"{loc1} {loc1_role}; {loc2} {loc2_role}",
                    in_field_map=field_mapping,
                    out_composite_address_locator=composite_loc_path)
                print(f"Successfully created {composite_loc_path}")
                return composite_loc_path
            except Exception as exc:
                arcpy.AddError(f"An unexpected error occurred: {exc}")
        else:
            print(f"Failed to create composite '{name}' composite locator. Exiting tool...")
            return None


def publish_locator(profile, locname, loc_type, desc, batchsize, sharing, hosted_folder):
    """Publish individual or composite locators."""

    # Define paths
    sddraft_path = os.path.join(downloads_dir, locname + ".sddraft")
    sd_path = os.path.join(downloads_dir, locname + ".sd")

    try:
        # Fetch locator data
        if loc_type == 'Composite':
            locdata = create_composite_loc(
                name='Composite_CallRouting',
                loc_type='PointStreetComposite',
                loc1=r'\\10.10.30.59\gis\Locators\PointAddress_CallRouting.loc',
                loc1_role="PointAddress",
                loc2=r'\\10.10.30.59\gis\Locators\StreetAddress_CallRouting.loc',
                loc2_role="StreetAddress")
        elif loc_type == 'Individual':
            locdata, _ = get_local_locator(path=locator_folder, locname=locname)
        else:
            raise ValueError(f"Invalid loc_type '{loc_type}'. Expecting 'Composite' or 'Individual'.")

        # Step 1: Create a definition draft
        arcpy.CreateGeocodeSDDraft(
            loc_path=locdata, out_sddraft=sddraft_path, service_name=locname, connection_file_path=ags_conn,
            folder_name=hosted_folder, summary=desc, max_result_size=5, max_batch_size=batchsize,
            suggested_batch_size=batchsize, overwrite_existing_service=True)

        # Step 2: Stage the service definition
        arcpy.server.StageService(sddraft_path, sd_path)

        # Step 3: Upload the service definition
        arcpy.UploadServiceDefinition_server(sd_path, server_url)

    except Exception as exc:
        arcpy.AddError(f"An error occurred: {exc}")
        return None

    finally:
        # Clean up temporary files
        if os.path.exists(sddraft_path):
            os.remove(sddraft_path)
        if os.path.exists(sd_path):
            os.remove(sd_path)

    try:
        # Step 4: Share the item
        gis = GIS(profile=profile)
        search_result = gis.content.search(f"title:{locname}", item_type='Geocode Service', max_items=2)

        if not search_result:
            raise ValueError(f"Locator '{locname}' not found. Please check portal connection and permissions.")
        elif len(search_result) > 1:
            raise ValueError(f"Multiple services with the name '{locname}' found. Ensure unique naming.")

        item = search_result[0]
        item.move(hosted_folder)
        item.sharing.sharing_level = sharing
        print(f"Locator '{locname}' published and shared successfully.")

    except Exception as exc:
        print(f"An error occurred in sharing: {exc}")
        return None


def create_vtpk(proj_path, proj_name, map_index):
    """Recreate vector tile packages and publish them"""

    # Set up static params
    date_time = datetime.datetime.now().strftime("%Y%m%d%H%M%S")
    aprx_path = os.path.join(proj_path, proj_name)
    vtpk_folder = os.path.join(proj_path, "VectorTilePackage")
    tile_index = os.path.join(vtpk_folder, "VTPK_Data.gdb", "VTPK_Index")

    # Open the ArcGIS Pro project (.aprx) that contains the maps to package and prepare to create the vtpk file
    project = arcpy.mp.ArcGISProject(aprx_path)
    proj_map = project.listMaps()[map_index]
    new_vtpk = os.path.join(vtpk_folder, f"Version{map_index + 1}_{date_time}.vtpk")  # Eg: \Dir\Version1_20241113.vtpk

    # Set overwrite environment
    arcpy.env.overwriteOutput = True

    try:  # Create or update tile index
        start_time = time.time()  # Start timing
        if not os.path.exists(tile_index):
            arcpy.CreateFileGDB_management(out_folder_path=vtpk_folder, out_name='VTPK_Data.gdb')
        arcpy.CreateVectorTileIndex_management(in_map=proj_map, out_featureclass=tile_index)
        end_time = time.time()  # End timing
        # logging.info("Tile index created. Time lapsed: %.2f seconds", end_time - start_time)
    except arcpy.ExecuteError:
        logging.error("Error in creating vector tile index: %s", arcpy.GetMessages(2))
        return None

    try:  # Create new vtpk
        start_time = time.time()  # Start timing
        arcpy.CreateVectorTilePackage_management(
            in_map=proj_map,
            output_file=new_vtpk,
            tile_structure='INDEXED',
            min_cached_scale=295828763.7957775,
            max_cached_scale=141.062147,
            index_polygons=tile_index,
            summary=f"Shelby County 9-1-1 Vector Tile Package (Version{map_index + 1})",
            tags='Radius')
        end_time = time.time()  # End timing
        # logging.info("Vector tile package '%s' successfully saved to %s. Time lapsed: %.2f seconds",
        #              new_vtpk, vtpk_folder, end_time - start_time)
    except arcpy.ExecuteError:
        logging.error("Error creating vector tile package: %s", arcpy.GetMessages(2))
        return None
    return new_vtpk


def publish_vtpk(itemid, vtpk_version, sharing, description):
    """Publish vector tile packages and replace existing hosted tile layers to preserve ItemIDs"""

    # Connect to portal using a saved profile and set static params
    prof = 'portal'  # Could be made an argument if needed
    gis = GIS(profile=prof)
    date_time = datetime.datetime.now().strftime("%Y%m%d%H%M%S")  # Attached to svc name to avoid duplicate issues
    dirpath = r'\\10.10.30.59\gis\Radius\VectorTilePackage'  # Could be made an argument if needed
    pattern = re.compile(pattern=f"Version{vtpk_version}", flags=re.IGNORECASE)  # Example: "Version1"
    arcpy.env.overwriteOutput = True

    # Fetch local vtpk file
    vtpk_files = [file for file in os.listdir(dirpath) if file.endswith('.vtpk')]
    matching_file = [file for file in vtpk_files if pattern.search(file)]

    # Return the matching file
    if len(matching_file) != 1:
        print(f"Error: Expecting exactly ONE vector tile package in {dirpath}. Got {len(matching_file)} instead")
        return None
    vtpk_path = os.path.join(dirpath, matching_file[0])

    # Upload vector tile package file to portal
    item_properties = {
        "title": f"RadiusBasemap_Version{vtpk_version}_{date_time}",  # Example: RadiusBasemap_Version1_20241115113701
        "tags": 'Radius',
        "type": 'Vector Tile Package',
        "description": description,
        "access": 'public'}
    vtpk_item = gis.content.add(item_properties=item_properties, data=vtpk_path)
    vtpk_service_item = vtpk_item.publish()

    search_results = gis.content.search(query=f"id:{itemid}", max_items=1)
    print(search_results)
    if len(search_results) > 0:
        try:
            # Replace existing item in portal. Old version is archived. Set Sharing to Public
            gis.content.replace_service(itemid, vtpk_service_item.id)
            vtpk_item.sharing.sharing_level = sharing
            print(f"Successfully published 'RadiusBasemap_Version{vtpk_version}_{date_time}'")
        except Exception as exc:
            print(f"Error publishing vector tile package: {exc}")
    else:
        vtpk_service_item.sharing.sharing_level = sharing
        print(f"ItemID: '{itemid}' not found. Leaving new item (ItemID: '{vtpk_service_item.id}') as is")
        print("WARNING: Applications that depend on static ItemIDs may break")


def portal_file_cleanup(re_pattern, layer_type, folder):
    """Function specifically built to clean up old vector tile packages from Portal"""

    # Connect to portal and list all services based on layer type
    gis = GIS(profile='portal')     # Could be made into an argument if needing to use this function for AGOL
    results = gis.content.search(query="*", item_type=layer_type, max_items=100)

    # Filter results using regex and sort by title in descending order
    pattern = re.compile(re_pattern, re.IGNORECASE)
    filtered_items = [item for item in results if pattern.search(item.title.strip())]
    sorted_items = sorted(filtered_items, key=lambda x: x.title, reverse=True)

    if not sorted_items:
        print("No matching items found.")
        return

    # Split items into one to keep and the rest to delete
    items_to_keep = sorted_items[0]
    items_to_delete = sorted_items[1:]

    # Delete older items
    for item in items_to_delete:
        try:
            item.delete()
            print(f"Deleted old item(s): {item.title}")
        except Exception as e:
            print(f"Error deleting item {item.title}: {e}")

    # Move the remaining item to the specified folder
    try:
        # Get folder or create if it does not exist
        hosted_folder = gis.content.folders.get(folder=folder)
        if not hosted_folder:
            gis.content.create_folder(folder)
            print(f"Created folder: {folder}")

        # Then move the item to the folder
        items_to_keep.move(folder)    # Needs name in string format or the id
        print(f"Moved '{items_to_keep.title}' to folder: '{folder}'")
    except Exception as e:
        print(f"Error moving item {items_to_keep.title} to folder '{folder}': {e}")


# NEXT UP: Create quick function to move items to folder.
# Read "Using folders to organize your content here:
# https://developers.arcgis.com/python/latest/guide/accessing-and-creating-content/


# # Step 1: Verify that both the ArcGIS Online and Portal profiles exist and can validate correctly
# print("Step 1: Verifying existence of arcgis profiles and validating connectivity...")
# check_and_validate_profile(agol_profile_name)
# check_and_validate_profile(portal_profile_name)
# print(" ")  # Printing space for legibility of returned text


# # Step 2: Download a copy of hosted layers that are needed for the locators
# print("Step 2: Downloading a copy of hosted layers that are needed for the locators...")
# download_files(path=local_gdb_dir, gdb_name=local_gdb_name, layer_name=ssap_name,
#                item_id='ab59956e886f403e8f427c2d675af4c3')
# download_files(path=local_gdb_dir, gdb_name=local_gdb_name, layer_name=rcl_name,
#                item_id='075860be1be94e8785afd6da1b75944e')
# print(" ")  # Printing space for legibility of returned text


# # Step 3: Search for and find all relevant locators both in the local file system and the hosting server
# print("Step 3: Create or rebuild locators...")
#
# '''Locator to rebuild: PointAddress_CallRouting.loc'''  # No Need to publish this. Composite published instead
# create_individual_loc(layer='RoadCenterlines', locname='PointAddress_CallRouting')
#
# '''Locator to rebuild: StreetAddress_CallRouting.loc'''  # No Need to publish this. Composite published instead
# create_individual_loc(layer='AddressPoints', locname='StreetAddress_CallRouting')
#
# '''Locator to rebuild: Composite_CallRouting.loc'''  # No need to rebuild composites
# publish_locator(profile=portal_profile_name, locname='Composite_CallRouting', loc_type='Composite',
#                 desc='Composite locator for use in call routing/call plotting applications. '
#                      'Composed of individual point and street address locators',
#                 batchsize=1000, sharing='ORG',
#                 hosted_folder='Locators')
#
# '''Locator to rebuild: StreetAddress_Standalone'''
# create_individual_loc(layer='RoadCenterlines', locname='StreetAddress_Standalone')
# publish_locator(profile=portal_profile_name, locname='StreetAddress_Standalone', loc_type='Individual',
#                 desc='Streets-only locator for use in batch geocoding', batchsize=5000, sharing='ORG',
#                 hosted_folder='Locators')
#
# '''Locator to rebuild: PointAddress_Standalone'''
# create_individual_loc(layer='AddressPoints', locname='PointAddress_Standalone')
# publish_locator(profile=portal_profile_name, locname='PointAddress_Standalone', loc_type='Individual',
#                 desc='Address-only locator for use in batch geocoding', batchsize=5000, sharing='ORG',
#                 hosted_folder='Locators')

# Next up are:
# POI_DistanceMarkers
# POI_Parks
# POI_RailPosts -- merge with dist markers
# POI_Parcels
# Composite_POI
# print(" ")  # Printing space for legibility of returned text


# Step 4: Rebuild and publish VTPK files
print("Step 4: Rebuilding and publishing vector tile packages...")
# create_vtpk(proj_path=r'\\10.10.30.59\gis\Radius', proj_name=f'Radius Dispatch Map.aprx', map_index=0)
# cleanup_local_files(dirpath=r'\\10.10.30.59\gis\Radius\VectorTilePackage', filetype=r'.vtpk', pattern='Version1')
# publish_vtpk(itemid='kjhghsdg98667hs', vtpk_version=1, sharing='EVERYONE',
#              description='Vector tile package intended to be used WITHOUT imagery')

# create_vtpk(proj_path=r'\\10.10.30.59\gis\Radius', proj_name=f'Radius Dispatch Map.aprx', map_index=1)
cleanup_local_files(dirpath=r'\\10.10.30.59\gis\Radius\VectorTilePackage', filetype=r'.vtpk', pattern='Version2')
publish_vtpk(itemid='ae7323f084cc4f768da6fc3c256eda61', vtpk_version=2, sharing='EVERYONE',
             description='Vector tile package intended to be used WITH imagery')
print(" ")  # Printing space for legibility of returned text


# Step 5: Clean up old files locally and in Portal
print("Step 5: Cleaning up old files locally and in portal...")
# IMPORTANT. Be sure to test ReGex prior to changing re_pattern
# portal_file_cleanup(re_pattern=r"Version1_\d{14}", layer_type="Vector Tile Package", folder='Vector Tile Packages')
# portal_file_cleanup(re_pattern=r"Version1_\d{14}", layer_type="Vector Tile Layer", folder='Vector Tile Packages')
portal_file_cleanup(re_pattern=r"Version2_\d{14}", layer_type="Vector Tile Package", folder='Vector Tile Packages')
portal_file_cleanup(re_pattern=r"Version2_\d{14}", layer_type="Vector Tile Layer", folder='Vector Tile Packages')
print("Done cleaning up old files")
print(" ")  # Printing space for legibility of returned text
