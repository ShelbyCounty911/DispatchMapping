# Script that checks for the existence of locators and creates them if necessary. It rebuilds them as well.
# By Bruno Blanco for Shelby County TN Emergency Communications District

#####  THIS SCRIPT IS A WORK IN PROGRESS #####
import re
import win32api
from arcgis.gis import GIS
import os
import arcpy
import win32security


# Set parameters that are needed throughout the script
# locator_url = 'https://arcgis.shelbycounty911.org/server/rest/services/Radius_Locator/GeocodeServer'
agol_url = 'https://scecd.maps.arcgis.com'
portal_url = 'https://arcgis.shelbycounty911.org/portal'
text_search_name = r"StreetAddressStandalone"  # Name of the geocode service in ArcGIS Server. Not case-sensitive
# locator_folder = r"\\10.10.30.59\gis\Locators"
# locator_name = "StreetAddressStandalone"
default_agol_username = "Brunoblanco"   # Optional
default_portal_username = "sc911admin"  # Optional
local_gdb_dir = r"\\10.10.30.59\gis\Locators\Data"
local_gdb_name = r"LocatorData.gdb"
agol_profile_name = 'agol'
portal_profile_name = 'portal'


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


def check_hosted_locator(prof):
    """Connect to the ArcGIS Portal using a saved profile and find geocoding services"""
    try:
        # Load the saved profile
        gis = GIS(profile=prof)

        # Return list of all geocode services in the hosting server
        search_result = gis.content.search(query='type:Geocode Service', item_type='Service', max_items=50)

        # Search list for a specified name
        list_search = [sv_name for sv_name in search_result if
                       re.search(pattern=text_search_name, string=str(sv_name), flags=re.IGNORECASE)]

        # Catch the None scenario for results
        if len(list_search) == 0 or list_search is None:
            # Then see if a geocode service with that name exists
            print(f"No geocode services found in {portal_url}")
            print("Exiting tool...")

        # Catch  the "too many" scenario for results
        elif len(list_search) > 1:
            print(f"More than one geocode service with a name similar to {text_search_name} found. "
                  f"Make the names of these services more unique or make the search code word more exclusive")
            print("Exiting tool...")

        else:
            return list_search[0]

    except Exception as e:
        print(f"An error occurred: {e}")


def check_local_locator(searchpath, searchname, filetype):
    """Find locator files locally. No need to load the files. We're only verifying their existence here"""

    # If the provided locator name has a file type, find a match and return it
    if searchname.endswith(filetype):
        for path, dirnames, filenames in os.walk(searchpath):
            loc = os.path.join(path, searchname)
            full_loc = loc
            return full_loc  # Returned as a string

    # If no file type is provided, do the same but append a file type
    elif not searchname.endswith(filetype):
        for path, dirnames, filenames in os.walk(searchpath):
            loc = os.path.join(path, searchname)
            full_loc = loc + filetype
            return full_loc  # Returned as a string

    else:
        print(f"Could not find {searchname} locator in {searchpath}.")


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


# def get_display_name():     # Credit to 'mhlester' in stackoverflow
#     GetUserNameEx = ctypes.windll.secur32.GetUserNameExW
#     NameDisplay = 3
#
#     size = ctypes.pointer(ctypes.c_ulong(0))
#     GetUserNameEx(NameDisplay, None, size)
#
#     nameBuffer = ctypes.create_unicode_buffer(size.contents.value)
#     GetUserNameEx(NameDisplay, nameBuffer, size)
#     return nameBuffer.value

def download_files(path, gdb_name, layer_name, item_id):
    """Verify that the local gdb and layers exist. Create if not. Then copy"""

    # Get current user and set temp download location
    home_dir = os.path.expanduser("~")
    downloads_dir = f"{home_dir}\\AppData\\Local\\Temp"   # Temp downloads location

    # Set the gdb locations and layer names
    new_gdb_path = os.path.join(downloads_dir, gdb_name)    # Temp gdb for downloads. Deleted at the end
    new_fc = f"{new_gdb_path}\\{layer_name}"
    existing_gdb_path = os.path.join(path, gdb_name)    # Existing gdb where final local copies of the data reside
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


# def delete_temp_data():


# Step 1: Verify that both the ArcGIS Online and Portal profiles exist and can validate correctly
print("Step 1: Verifying existence of arcgis profiles and validating connectivity...")
check_profile(agol_profile_name)
validate_connection(agol_profile_name)

check_profile(portal_profile_name)
validate_connection(portal_profile_name)
print(" ")  # Printing space for legibility of returned text


# Step 2: Download a copy of hosted layers that are needed for the locators
print("Step 2: Downloading a copy of hosted layers that are needed for the locators...")
download_files(path=local_gdb_dir, gdb_name=local_gdb_name, layer_name="AddressPoints",
               item_id='ab59956e886f403e8f427c2d675af4c3')
download_files(path=local_gdb_dir, gdb_name=local_gdb_name, layer_name="RoadCenterlines",
               item_id='075860be1be94e8785afd6da1b75944e')
print(" ")  # Printing space for legibility of returned text


# # Step 3: Search for and find all relevant locators both in the local file system and the hosting server
# print("Step 3: Find locator(s) on hosting server and local file system...")
# hosted_locator = check_hosted_locator("portal")
# local_locator = check_local_locator(searchpath=r"\\10.10.30.59\gis\Locators", searchname="StreetAddressStandalone",
#                                     filetype=".loc")
# print(f"Hosted locator found: {hosted_locator}")
# print(f"Local locator found: {local_locator}")
# print(" ")  # Printing space for legibility of returned text








# locator_path = locator_folder + "\RadiusComposite.loc"
# sd_draft_path = locator_folder + "\RadiusComposite.sddraft"
# sd_path = locator_folder + "\RadiusComposite.sd"
# summary = 'Locator service to be used by Radius Plus'

# arcpy.env.overwriteOutput = True
# sd_draft = arcpy.CreateGPSDDraft(locator_path, out_sddraft=sd_draft_path, service_name="RadiusLocator",
#                                  summary=summary, maxInstances=8)

# arcpy.StageService_server(sd_draft_path, sd_draft)
