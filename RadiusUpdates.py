# Script that checks for the existence of locators and creates them if necessary. It rebuilds them as well.
# By Bruno Blanco for Shelby County TN Emergency Communications District


import re

import arcgis.gis
from arcgis.gis import GIS
import os
import arcpy

# Critical parameters. Always make sure that they are correct
agol_url = 'https://scecd.maps.arcgis.com'
portal_url = 'https://arcgis.shelbycounty911.org/portal'
agol_profile_name = 'agol'
portal_profile_name = 'portal'
ssap_itemid = 'ab59956e886f403e8f427c2d675af4c3'  # Item ID of address point layer
rcl_itemid = '075860be1be94e8785afd6da1b75944e'  # Item ID of road centerlines layer
locator_folder = r"\\10.10.30.59\gis\Locators"  # Local directory where locators are saved
local_gdb_dir = r"\\10.10.30.59\gis\Locators\Data"  # Local directory where data for locators is saved
ags_conn = f"C:\\GIS\\Automation\\Radius\\Radius Updates\\arcgis_server_connection.ags"

# Critical default parameters. Should always work, but can be changed as needed
rcl_re_values = ['rcl', 'road', 'centerline']
ssap_re_values = ['ssap', 'address', 'structure']
ssap_field_mapping = ['PointAddress.FEATURE_ID AddressPoints.OIRID',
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
                      'PointAddress.POSTAL_EXT AddressPoints.ZIP4',
                      ]
rcl_field_mapping = ['StreetAddress.FEATURE_ID RoadCenterlines.OIRID',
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
                     'StreetAddress.POSTAL_RIGHT RoadCenterlines.ZIP_R'
                     ]

# Optional default parameters. Edit as needed
default_portal_username = "sc911admin"
default_agol_username = "Brunoblanco"
local_gdb_name = "LocatorData.gdb"
ssap_name = 'AddressPoints'  # Used when saving files in local GDBs
rcl_name = 'RoadCenterlines'  # Used when saving files in local GDBs
home_dir = os.path.expanduser("~")
downloads_dir = f"{home_dir}\\AppData\\Local\\Temp"  # Temp downloads location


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

            # Save feature set (layer) in the new empty gdb
            feature_set.save(new_gdb_path, layer_name)

        # Save feature set (layer) in the existing gdb
        else:
            # But first make sure to delete the existing fc if it already exists
            if arcpy.Exists(new_fc):
                arcpy.Delete_management(new_fc)

                # Now write the new fc
                feature_set.save(new_gdb_path, layer_name)

            else:
                # Now write the new fc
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
            # First delete the existing feature class (override = delete + add)
            arcpy.management.Delete(existing_fc)

            # Then copy the new layer to the existing location
            arcpy.management.Copy(in_data=new_fc, out_data=existing_fc)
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


def create_local_locator(layer, locname):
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
                precision_type="GLOBAL_HIGH"
            )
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
                    os.remove(loz)  # ...and the .loz

                    # And create it again
                    arcpy.geocoding.CreateLocator(
                        country_code="USA",
                        primary_reference_data=primary_ref_data,
                        field_mapping=field_mapping,
                        out_locator=loc,
                        language_code="ENG",
                        precision_type="GLOBAL_HIGH"
                    )
                    print(f"{loc} rebuilt successfully.")
                else:
                    print(f"Could not rebuild {loc}. {exc}")
                    exit()

    except arcpy.ExecuteError:
        print(f"ArcPy error: {arcpy.GetMessages(2)}")


def check_hosted_layer(profile, item_id):
    """Check for the hosted layers that are needed to build geocoders"""
    # Note: 'prof' is included here to allow the user to download any data that lives in portal too

    # Load the saved profile
    gis = GIS(profile=profile)

    try:
        # Get item based on the item id
        item = gis.content.get(item_id)

        # Print and return the item if it exists. Return error otherwise
        if "layers" in item:
            for layer in item.layers:
                # print(f"Layer to download locally: {layer.properties.name} (Item ID: {item_id})")
                return item
        else:
            print(f"Error getting layer with item id: '{item_id}'")

    except Exception as e:
        print(f"An error occurred: {e}")


def publish_locator(profile, locname, desc, batchsize, sharing, hosted_folder):
    """Check portal for a matching hosting locator. Return the local item and its Item ID if found"""

    # Set variables to be used for locator creation
    locdata, _ = get_local_locator(path=locator_folder, locname=locname)        # Fetching local .loc file
    sddraft_path = os.path.join(downloads_dir, locname + ".sddraft")            # Path to service draft (.sddraft)
    sd_path = os.path.join(downloads_dir, locname + ".sd")                      # Path to final service draft (.sd)

    # Step 1: Create a definition draft (.sddraft)
    arcpy.CreateGeocodeSDDraft(loc_path=locdata,
                               out_sddraft=sddraft_path,    # Creates {locname}.sddraft file
                               service_name=locname,
                               connection_file_path=ags_conn,
                               folder_name=hosted_folder,
                               summary=desc,                    # Made an argument to allow for customizable metadata
                               max_result_size=5,               # Max number returned for single address geocodes
                               max_batch_size=batchsize,        # Limit for batch processing (default is 1000)
                               suggested_batch_size=batchsize,  # Limit for batch processing (default is 1000)
                               overwrite_existing_service=True)

    # Step 2: Stage the service definition (convert the .sddraft to .sd)
    arcpy.server.StageService(in_service_definition_draft=sddraft_path, out_service_definition=sd_path)
    # Troubleshooting tip: Number changes with enterprise updates

    # Step 3: Upload the service definition
    arcpy.UploadServiceDefinition_server(in_sd_file=sddraft_path,
                                         in_server='https://arcgis.shelbycounty911.org/server',)
    # Also delete .sd and .sddraft files now that they're no longer needed
    os.remove(sddraft_path)
    os.remove(sd_path)

    # Step 4: Search for item in portal, move it to the appropriate folder, and share it with the org or public
    try:    # Note: This is needed because these settings are not honored when sharing a draft to ArcGIS Server
        gis = GIS(profile=profile)  # Load the saved profile and search for the locator
        search_result = gis.content.search(query=f"title:{locname}", item_type='Geocode Service', max_items=5)

        # Handle scenarios based on the number of matching results
        if search_result is None:
            print(f"Error: Could not find '{locname}'. Exciting tool...")
            print(f"Troubleshooting tips: 1) make sure that the connection to portal using the {profile} is valid; "
                  f"2) verify that the service exists; "
                  f"3) Make sure that the user used to sign in has permissions to access the service")
            exit()
        elif len(search_result) > 1:    # This should not be possible, but adding just in case
            print(f"Warning: Multiple geocode services with a name similar to '{locname}' found. Exiting tool...")
            exit()
        else:
            item = search_result[0]     # Only expect 1 result at this point. Fetch it
            # print(f"Fetching item: '{item}'")
            item.move(hosted_folder)
            item.sharing.sharing_level = sharing
            print(f"Locator '{locname}' saved successfully.")

    except Exception as exc:
        print(f"An error occurred: {exc}")


# # Step 1: Verify that both the ArcGIS Online and Portal profiles exist and can validate correctly
# print("Step 1: Verifying existence of arcgis profiles and validating connectivity...")
# check_and_validate_profile(agol_profile_name)
# check_and_validate_profile(portal_profile_name)
# print(" ")  # Printing space for legibility of returned text


# Step 2: Download a copy of hosted layers that are needed for the locators
print("Step 2: Downloading a copy of hosted layers that are needed for the locators...")
download_files(path=local_gdb_dir, gdb_name=local_gdb_name, layer_name=ssap_name,
               item_id='ab59956e886f403e8f427c2d675af4c3')
download_files(path=local_gdb_dir, gdb_name=local_gdb_name, layer_name=rcl_name,
               item_id='075860be1be94e8785afd6da1b75944e')
print(" ")  # Printing space for legibility of returned text


# Step 3: Search for and find all relevant locators both in the local file system and the hosting server
print("Step 3: Create or rebuild locators...")

'''Locator to rebuild: StreetAddressStandalone'''
create_local_locator(layer='RoadCenterlines', locname='StreetAddressStandalone')
publish_locator(profile=portal_profile_name, locname='StreetAddressStandalone',
                desc='Streets-only locator for use in batch geocoding', batchsize=5000, sharing='ORG',
                hosted_folder='Locators')

'''Locator to rebuild: PointAddressStandalone'''
create_local_locator(layer='AddressPoints', locname='PointAddressStandalone')
publish_locator(profile=portal_profile_name, locname='PointAddressStandalone',
                desc='Address-only locator for use in batch geocoding', batchsize=5000, sharing='ORG',
                hosted_folder='Locators')

# '''Locator to rebuild: PointAddressStandalone'''
# create_local_locator(layer='AddressPoints', locname='PointAddressStandalone')
# publish_locator(profile=portal_profile_name, locname='PointAddressStandalone',
#                 desc='Address-only locator for use in batch geocoding', batchsize=5000, sharing='ORG',
#                 hosted_folder='Locators')
print(" ")  # Printing space for legibility of returned text

# Step 4
