# Script that checks for the existence of locators and creates them if necessary. It rebuilds them as well.
# By Bruno Blanco for Shelby County TN Emergency Communications District


import re
from arcgis.gis import GIS
import os
import arcpy
from nose.plugins import prof

# Default ArcGIS Online parameters
agol_url = 'https://scecd.maps.arcgis.com'
agol_profile_name = 'agol'
default_agol_username = "Brunoblanco"
ssap_itemid = 'ab59956e886f403e8f427c2d675af4c3'  # Item ID of address point layer
rcl_itemid = '075860be1be94e8785afd6da1b75944e'  # Item ID of road centerlines layer

# Default Portal parameters
portal_url = 'https://arcgis.shelbycounty911.org/portal'
portal_profile_name = 'portal'
default_portal_username = "sc911admin"

# Local files parameters
locator_folder = r"\\10.10.30.59\gis\Locators"  # Local directory where locators are saved
local_gdb_dir = r"\\10.10.30.59\gis\Locators\Data"
local_gdb_name = "LocatorData.gdb"
ssap_name = 'AddressPoints'  # Used when saving files in local GDBs
rcl_name = 'RoadCenterlines'  # Used when saving files in local GDBs

# RegEx search parameters
rcl_re_values = ['rcl', 'road', 'centerline']  # Patterns to be searched against using regex
ssap_re_values = ['ssap', 'address', 'structure']  # Patterns to be searched against using regex

# Field mapping. Edit as necessary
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


def profile_exists(prof_name):
    """Check if a profile exists"""
    try:
        # Attempt to load the GIS object with the profile
        GIS(profile=prof_name)
        # print(f"Profile '{prof_name}' exists.")
        return True
    except Exception as e:
        # If there is an exception, the profile likely doesn't exist
        print(f"Profile '{prof_name}' does not exist: {e}")
        return False


def create_profile(url, username, password, prof_name):
    """Create a profile if it doesn't exist"""
    try:
        # Create a GIS object with the given credentials
        GIS(url=url, username=username, password=password, profile=prof_name)
        print(f"Profile '{prof_name}' created and saved successfully.")
        return True
    except Exception as e:
        print(f"Failed to create profile '{prof_name}': {e}")
        return False


def check_profile(prof):
    """Check if a profile exists for ArcGIS Online and Portal. Creates them if they don't exist"""
    try:
        # If found, return success message, and proceed
        if profile_exists(prof) is True:
            # print(f"The profile '{prof}' already exists \U0001F44D.")  # that's a thumbs up in unicode!
            return True

        # If not found, create it using the create_profile function that was previously set
        else:
            print(f"Profile '{prof}' not found. Creating...")

            # But first make sure that the parameters are being passed down accordingly for each different profile
            if re.search(pattern=r'agol', string=prof, flags=re.IGNORECASE):

                # Set the variables
                url = agol_url
                username = (input(f"Enter ArcGIS Online username (default is '{default_agol_username}'): ")
                            or default_agol_username)
                password = input("Enter ArcGIS Online password: ")

                # Now create the profile
                create_profile(url, username, password, prof)
                print(f"Profile '{prof}' created and saved successfully.")

            # Then check portal
            elif re.search(pattern=r'portal', string=prof, flags=re.IGNORECASE):

                # Set the variables
                url = portal_url
                username = (input(f"Enter Portal username (default is '{default_portal_username}'): ")
                            or default_portal_username)
                password = input("Enter Portal password: ")

                # Now create the profile
                create_profile(url, username, password, prof)
                print(f"Profile '{prof}' created and saved successfully.")

            # Catch scenarios where the profile name given did not match what the script was looking for
            else:
                print(f"Failed to create profile named {prof}. This script specifically requires a profile named "
                      f"{agol_profile_name} for ArcGIS Online and one named {portal_profile_name} for Portal")

    except Exception as e:
        print(f"Failed to create profile {prof}: ", e)


def validate_connection(prof):
    """Validate connection using a saved ArcGIS profile"""
    try:
        # Verify connectivity for ArcGIS Online first (looking for "agol")
        if re.search(pattern=prof, string=prof, flags=re.IGNORECASE):

            # Load the profile
            gis = GIS(profile=prof)

            # Check if the profile has successfully loaded by verifying user information
            if gis.users.me:
                print(f"Connection to {prof} is valid")
                return True
            else:
                print(f"Could not connect to {prof}. Make sure that the '.arcgisprofile' file under "
                      f"'C:\\Users\\<User>' has the appropriate permissions. If not, delete the profile and re-run this"
                      f" script")
                return False
        else:
            print(f"Could not verify connectivity to either ArcGIS Online or Portal using the profile {prof}.")

    except Exception as e:
        print(f"An error occurred: {e}")
        return False


def download_files(path, gdb_name, layer_name, item_id):
    """Verify that the local gdb and layers exist. Create if not. Then copy"""

    # Get current user and set temp download location
    home_dir = os.path.expanduser("~")
    downloads_dir = f"{home_dir}\\AppData\\Local\\Temp"  # Temp downloads location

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


def check_hosted_locator(prof, loc):
    """Connect to the ArcGIS Portal using a saved profile and find geocoding services"""
    try:
        # Load the saved profile
        gis = GIS(profile=prof)

        # Return list of all geocode services in the hosting server
        search_result = gis.content.search(query='type:Geocode Service', item_type='Service', max_items=50)

        # Search list for a specified name
        list_search = [sv_name for sv_name in search_result if
                       re.search(pattern=loc, string=str(sv_name), flags=re.IGNORECASE)]

        # Catch the None scenario for results
        if len(list_search) == 0 or list_search is None or list_search == []:
            print(f"No geocode services with the name '{loc}' found in '{portal_url}'"
                  f"Note: Expected if specifying a profile name that does not lead to a hosted server (like 'agol')")

        # Catch  the "too many" scenario for results
        elif len(list_search) > 1:
            print(f"More than one geocode service with a name similar to '{loc}' found. "
                  f"Make the names of these services more unique or make the search code word more exclusive")
            print(f"Exiting tool...")
            exit()

        else:
            print(f"Found '{list_search[0]}' in '{portal_url}'")
            return list_search[0]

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

    # Print message if neither (or only one file) is found
    print(f"Could not find both files {loc} or {loz} in: {path}. A new locator will be created")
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

            except Exception:
                if ask_yes_no("Could not rebuild {loc}. Delete it and create a new one now?") is True:
                    # Note: locks can cause this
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
                    print(f"Could not rebuild {loc}.")

    except arcpy.ExecuteError:
        print(f"ArcPy error: {arcpy.GetMessages(2)}")


def check_hosted_layer(prof, item_id):
    """Check for the hosted layers that are needed to build geocoders"""
    # Note: 'prof' is included here to allow the user to download any data that lives in portal too

    # Load the saved profile
    gis = GIS(profile=prof)

    try:
        # Get item based on the item id
        item = gis.content.get(item_id)

        # Print and return the item if it exists. Return error otherwise
        if "layers" in item:
            for layer in item.layers:
                print(f"Layer to download locally: {layer.properties.name} (Item ID: {item_id})")
                return item
        else:
            print(f"Error getting layer with item id: '{item_id}'")

    except Exception as e:
        print(f"An error occurred: {e}")


def publish_locator(prof):  # Possibly generalize it to also upload VTPKs
    """Upload or replace a located to the specified hosted location"""

    gis = GIS(prof)     # Fetch profile and connect to portal (must be portal for locator work)
    try:
        gis.content.replace_service()

    except arcpy.ExecuteError:
        print(f"ArcPy error: {arcpy.GetMessages(0)}")


# # Step 1: Verify that both the ArcGIS Online and Portal profiles exist and can validate correctly
# print("Step 1: Verifying existence of arcgis profiles and validating connectivity...")
# check_profile(agol_profile_name)
# validate_connection(agol_profile_name)
#
# check_profile(portal_profile_name)
# validate_connection(portal_profile_name)
# print(" ")  # Printing space for legibility of returned text


# # Step 2: Download a copy of hosted layers that are needed for the locators
# print("Step 2: Downloading a copy of hosted layers that are needed for the locators...")
#
# download_files(path=local_gdb_dir, gdb_name=local_gdb_name, layer_name=ssap_name,
#                item_id='ab59956e886f403e8f427c2d675af4c3')
# download_files(path=local_gdb_dir, gdb_name=local_gdb_name, layer_name=rcl_name,
#                item_id='075860be1be94e8785afd6da1b75944e')
#
# print(" ")  # Printing space for legibility of returned text


# Step 3: Search for and find all relevant locators both in the local file system and the hosting server
print("Step 3: Create or rebuild locators...")

hosted_locator = check_hosted_locator(prof=portal_profile_name, loc='StreetAddressStandalone')
create_local_locator(layer=rcl_name, locname='StreetAddressStandalone')

# Next publish the resulting geocoding service

print(" ")  # Printing space for legibility of returned text

# Step 4
