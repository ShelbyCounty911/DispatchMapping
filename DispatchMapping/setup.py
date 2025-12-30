## Script to set up and validate connections and credentials that are needed
## for the Dispatch Mapping project.
## This is intended to be run once at the start of the project setup
## or whenever connection issues arise (including expired credentials) 

from arcgis.gis import GIS
import time
import msvcrt
import sys

#~~~~~~ User-defined variables ~~~~~~#
agol_profile_name = "agol"
portal_profile_name = "portal"
default_agol_url = 'https://scecd.maps.arcgis.com/home'
default_portal_url = 'https://arcgis.shelbycounty911.org/portal/home/'


def ask_yes_no(question):
    """Generic yes or no input function"""
    while True:
        response = input(question + " (yes or no): ").strip().lower()
        if response in ['yes', 'y', 'aye']:
            return True
        elif response in ['no', 'n', 'nay']:
            return False
        else:
            print("Invalid response. Please answer 'yes' or 'no'")


def get_password_masked(prompt="Enter password: "):
    print(prompt, end='', flush=True)
    password = ""
    while True:
        # Get a single character without printing it to the screen
        char = msvcrt.getch()
        
        # Check for Enter key (carriage return)
        if char in [b'\r', b'\n']:
            print() # Move to the next line
            return password
        
        # Check for Backspace
        elif char == b'\x08':
            if len(password) > 0:
                password = password[:-1]
                # Erase the star from the screen
                sys.stdout.write('\b \b')
                sys.stdout.flush()
        
        # Add character to password and print a star
        else:
            try:
                password += char.decode('utf-8')
                sys.stdout.write('*')
                sys.stdout.flush()
            except UnicodeDecodeError:
                pass # Ignore non-decodable keys


def validate_profile(profile):
    '''Validate existing profiles'''
    try:
        gis = GIS(profile=profile)
        if gis.users.me:
            print(f"Successfully connected to {profile}")
            return True
        return False
    except Exception as e:
        print(f"Could not connect using '{profile}': {e}")
        print("Reminder: profiles are saved in the .arcgisprofile file "
              "that can be found in 'C:\\Users\\<User Name>'\n")
        return False


def create_profile(profile):
    """Check if an ArcGIS Online or Portal profile exists and is valid. """

    # Initialize with a default value
    url = None
    username = None
    password = None

    try:
        if validate_profile(profile) == False:
            print(f"Creating '{profile}' profile...")

            # Autofill URL for AGOL 
            if profile == agol_profile_name:    
                print(f"The default ArcGIS Online URL is: {default_agol_url}")
                if ask_yes_no("Use the default ArcGIS Online URL?"):
                    url = default_agol_url
                else:
                    url = input("Enter alternative ArcGIS Online URL: ")

            # Autofill URL for Portal
            elif profile == portal_profile_name:    
                print(f"The default ArcGIS Portal URL is: {default_portal_url}")
                if ask_yes_no("Use the default Portal URL?"):
                    url = default_portal_url
                else:
                    url = input("Enter alternative ArcGIS Portal URL: ")

            # Handle unexpected profile names
            else:
                print(f"Unexpected profile name of '{profile}'")
                url = input("Enter the URL for this profile: ")

            # Now prompt for username and password
            username = input(f"Enter '{profile}' username: ")
            password = get_password_masked("Enter password: ")
            print(f"Successfully created '{profile}' profile.")

        else:
            pass    # Profile has been validated. Continue...

    except Exception as e:
        print(f"Failed to create '{profile}' profile: {e}")
        return False

    # And try validate the new profile
    try:
        gis = GIS(url=url, 
                    username=username, 
                    password=password, 
                    profile=profile, 
                    verify_cert=True)
        if gis and gis.users.me:
            print(f"Profile '{profile}' verified successfully.")
            return True
        else:
            print(f"Failed to validate profile '{profile}'. "
                    f"Please check your credentials and try again.")
            return False
    except Exception as e:
        print(f"Failed to validate profile '{profile}': {e}")
        return False


#~~~~~~ Step 1: Verify that profiles exist and can validate correctly ~~~~~~#
print("Step 1: Validating connectivity...")
start_time = time.time()
create_profile(agol_profile_name)
create_profile(portal_profile_name)
end_time = time.time()
print(f"Time lapsed: {(end_time - start_time)/60:.2f} minutes.\n")