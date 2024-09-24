# Script that checks for the existence of locators and creates them if necessary. It rebuilds them as well.
# By Bruno Blanco for Shelby County 9-1-1, TN


#####  THIS SCRIPT IS A WORK IN PROGRESS #####

import re
from arcgis.gis import GIS
import os

# Set parameters that are needed throughout the script
# locator_url = 'https://arcgis.shelbycounty911.org/server/rest/services/Radius_Locator/GeocodeServer'
agol_url = 'https://scecd.maps.arcgis.com'
portal_url = 'https://arcgis.shelbycounty911.org/portal'
text_search_name = r"StreetAddressStandalone"  # Name of the geocode service in ArcGIS Server. Not case-sensitive
# locator_folder = r"\\10.10.30.59\gis\Locators"
# locator_name = "StreetAddressStandalone"
default_agol_username = "Brunoblanco"
default_portal_username = "sc911admin"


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
            print(f"The profile '{prof}' already exists \U0001F44D. Proceeding...")  # that's a thumbs up in unicode!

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
                portal_conn = create_profile(url, username, password, prof)
                print(f"Profile '{prof}' created and saved successfully.")

            # Catch scenarios where the profile name given did not match what the script was looking for
            else:
                print(f"Failed to create profile named {prof}. This script specifically requires a profile named "
                      f"'agol' for ArcGIS Online and one named 'portal' for Portal")

    except Exception as e:
        print(f"Failed to create profile {prof}: ", e)


def validate_connection(prof):
    """Validate connection using a saved ArcGIS profile"""
    try:
        # Verify connectivity for ArcGIS Online first (looking for "agol")
        if re.search(pattern=r'agol', string=prof, flags=re.IGNORECASE):

            # Load the profile
            gis = GIS(profile=prof)

            # Check if the profile has successfully loaded by verifying user information
            if gis.users.me:
                print("Connection to ArcGIS Online is valid. Proceeding...")
                return True
            else:
                print("Could not connect to ArcGIS Online. Make sure that the '.arcgisprofile' file under "
                      "'C:\\Users\\<User>' has the appropriate permissions. If not, delete the profile and re-run this "
                      "script")
                return False

        # Then do the same for Portal
        elif re.search(pattern=r'portal', string=prof, flags=re.IGNORECASE):

            # Load the profile
            gis = GIS(profile=prof)

            # Check if the profile has successfully loaded by verifying user information
            if gis.users.me:
                print("Connection to Portal is valid. Proceeding...")
                return True
            else:
                print("Could not connect to Portal. Make sure that the '.arcgisprofile' file under "
                      "'C:\\Users\\<User>' has the appropriate permissions. If not, delete the profile and re-run "
                      "this script. Note that single-sign-on credentials will need to be verified through the SSO "
                      "provider")
                return False

        # Catch scenarios where the profile name given did not match what the script was looking for
        else:
            print(f"Could not verify connectivity to either ArcGIS Online or Portal using the profile {prof}.")

    except Exception as e:
        print(f"An error occurred: {e}")
        return False


# Step 1: Verify that both the ArcGIS Online and Portal profiles exist. If not, create them
print("Step 1: Verify existence of ArcGIS Online and Portal credentials (arcgis profiles)")
check_profile("agol")
check_profile("portal")

# Step 2: Verify that the connection to both profiles is valid. Return the connection if valid
print("Step 2: Verify connectivity to ArcGIS Online and Portal")
validate_connection("agol")
validate_connection("portal")


def check_hosted_locator(prof):
    """Connect to the ArcGIS Portal using a saved profile and list all services"""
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


# Step 3: Search for and find all relevant locators both in the local file system and the hosting server
print("Step 3: Find locator(s) on hosting server")
locator = check_hosted_locator("portal")
print(f"Hosted locator found: {locator}")


def check_local_locator(searchpath, searchname, filetype):
    """Find locator files locally. No need to load the files. We're only verifying their existence here"""

    # If the provided locator name has a file type, find a match and return it
    if searchname.endswith(filetype):
        for path, dirnames, filenames in os.walk(searchpath):
            loc = os.path.join(path, searchname)
            full_loc = loc + filetype
            print(f"Local locator found: {full_loc}")
            return full_loc  # Returned as a string

    # If no file type is provided, do the same but append a file type
    elif not searchname.endswith(filetype):
        for path, dirnames, filenames in os.walk(searchpath):
            loc = os.path.join(path, searchname)
            full_loc = loc + filetype
            print(f"Local locator found: {full_loc}")
            return full_loc  # Returned as a string

    else:
        print(f"Could not find {searchname} locator in {searchpath}.")


# CONTINUE HERE
check_local_locator(searchpath=r"\\10.10.30.59\gis\Locators", searchname="StreetAddressStandalone", filetype=".loc")
check_local_locator(searchpath=r"\\10.10.30.59\gis\Locators", searchname="StreetAddressStandalone", filetype=".loz")

# locator_path = locator_folder + "\RadiusComposite.loc"
# sd_draft_path = locator_folder + "\RadiusComposite.sddraft"
# sd_path = locator_folder + "\RadiusComposite.sd"
# summary = 'Locator service to be used by Radius Plus'

# arcpy.env.overwriteOutput = True
# sd_draft = arcpy.CreateGPSDDraft(locator_path, out_sddraft=sd_draft_path, service_name="RadiusLocator",
#                                  summary=summary, maxInstances=8)

# arcpy.StageService_server(sd_draft_path, sd_draft)
