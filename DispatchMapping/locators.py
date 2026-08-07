### Script that creates/rebuilds locators for use in dispatch mapping apps
### Requires arcpy and an ArcGIS Pro license
### For documentation, see https://github.com/ShelbyCounty911/DispatchMapping

import arcpy
import os
import re
import pandas as pd
from arcgis.gis import GIS
import time


# Critical parameters. Edit as needed
root_dir = 'C:\\Automation\\DispatchMapping'
agol_profile_name = 'agol'
portal_profile_name = 'portal'
# rcl_re_values = ['rcl', 'road', 'centerline']
# ssap_re_values = ['ssap', 'address', 'structure']
# poi_re_values = ['poi', 'point_of_interest', "marker", "mrk"]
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
# poi_field_mapping = ['POI.PLACE_NAME DistanceMarkers.gcLabel1']

# Optional/default parameters. Edit as needed
enterprise_url = 'https://arcgis.shelbycounty911.org'
locator_path = os.path.join(root_dir, "Locators")
loc_download_path = os.path.join(locator_path, 'Data')
ssap_name = 'AddressPoints'  # Used when saving files in local GDBs
rcl_name = 'RoadCenterlines'  # Used when saving files in local GDBs
home_dir = os.path.expanduser("~")
downloads_dir = f"{home_dir}\\AppData\\Local\\Temp"  # Temp downloads location


def check_hosted_layer(profile, item_id):
    """Check for the hosted layers that are needed to build geocoders"""
    # Note: 'prof' is included here to allow for downloads in multiple portals

    gis = GIS(profile=profile, verify_cert=True)  # Load saved profile

    try:    # Get item based on item id
        item = gis.content.get(item_id)     # Get item based on the item id
        if "layers" in item:    # Print and return the item if it exists
            for layer in item.layers:
                print(f"Layer to download locally: {layer.properties.name} "
                      f"(Item ID: {item_id})")
                return item
        else:
            print(f"Error getting layer with item id: '{item_id}'")
    except Exception as e:
        print(f"An error occurred: {e}")


def download_files(gdb_name, layer_name, item_id):
    """Downloads and saves a hosted feature layer using a spatial dataframe"""

    # Set paths and evironment parameters
    loc_data_path = os.path.join(root_dir, 'Locators', 'Data')
    gdb_path = os.path.join(loc_data_path, gdb_name)
    fc_path = os.path.join(gdb_path, layer_name)
    arcpy.env.overwriteOutput = True

    try:
        # Fetch layer if it exists and is accessible
        item = check_hosted_layer(agol_profile_name, item_id)
        if not item:
            raise ValueError(f"Could not find item with ID {item_id}")
        new_layer = item.layers[0]

        # Set up spatial dataframe from the hosted feature layer
        # sdf = fetch_all_features_by_chunks(new_layer)
        sdf = pd.DataFrame.spatial.from_layer(new_layer)
        sdf.spatial.set_geometry('SHAPE', sr=2274)  # Set spatial reference

        # Download layer using a spatial dataframe. Create gdb if needed
        if not arcpy.Exists(gdb_path):
            arcpy.CreateFileGDB_management(loc_data_path, gdb_name)
            print(f"Geodatabase at '{gdb_path}' did not exist previously"
                  f"Creating it and procceeding with download...")
        else:
            print(f"Saving '{layer_name}' to '{gdb_name}'...")

        sdf.spatial.to_featureclass(location=fc_path)
        print(f"'{layer_name}' successfully downloaded to '{fc_path}'\n")

    except Exception as e:
        print(f"[Download Error] {e}")
        return


def copy_files(source_layer, source_gdb, dest_layer, dest_gdb):
    """Copy files from existing directory to temp 'staging' folder"""

    # Set up layers for handling layer on
    dest_gdb_name = os.path.basename(dest_gdb)
    dest_gdb_path = os.path.dirname(dest_gdb)
    source_fc = os.path.join(source_gdb, source_layer)
    dest_fc = os.path.join(dest_gdb, dest_layer)

    if not arcpy.Exists(source_gdb):
        print(f"'{source_gdb}' does not exist. "
              f"Source data must exist in order to proceed.")
        return
    try:
        if not arcpy.Exists(dest_gdb):
            print(f"'{dest_gdb}' does not exist. Creating it...")
            arcpy.CreateFileGDB_management(out_folder_path=dest_gdb_path, 
                                           out_name=dest_gdb_name)
        if arcpy.Exists(dest_fc):
            arcpy.management.Delete(dest_fc)
        arcpy.management.Copy(in_data=source_fc, out_data=dest_fc)
        print(f"{source_fc} successfully copied to {dest_gdb}")
    except Exception as e:
        print(f"An error occurred while attempting to copy "
              f"{source_fc} to {dest_gdb}: {e}")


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
    locdata = os.path.join(root_dir, "Locators\\Data", local_gdb_name, layer)
    loc_dir = os.path.join(root_dir, "Locators")
    loc, _ = get_local_locator(dpath=loc_dir, locname=locname)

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
        if loc is None:
            loc = os.path.join(loc_dir, f"{locname}.loc")
            print("Locator does not exist currently. "
                  f"Using default location of '{loc_dir}' "
                  f"for new '{locname}' locator")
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
                print(f"Could not rebuild locator named '{locname}'. "
                      f"A lock may cause this. Close all applications"
                      f"like ArcGIS Pro and try again. Error message:{exc}")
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
    for loc in input_locs:  # ref_name has a character limit of 14
        ref_name = os.path.splitext(os.path.basename(loc))[0][:14]  
        in_address_locators.append(f"{loc} {ref_name}")

    # Define the field mapping. Make this an argument if needed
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
        header = (f'{field_name} "{alias}" true true false '
                  f'{field_display_len} Text 0 0,First,#')

        # Append all locators for this field in one line
        field_sources = ','.join(f"{locator},{field_name},0,{field_len}" 
                                 for locator in input_locs)
        field_map_parts.append(f"{header},{field_sources};")
    field_mapping = ''.join(field_map_parts).rstrip(';')

    # Create the composite if it does not already exist. Skip otherwise
    composite_loc_path = os.path.join(root_dir, "Locators", f"{name}.loc")
    if os.path.exists(composite_loc_path):
        print(f"{composite_loc_path} already exists. Skipping...")
        return
    if len(input_locs) < 2:
        print(f"At least two locators are required to create a composite "
              f"locator. Yet {len(input_locs)} were provided.")
        raise ValueError("At least two locators are required to create "
                         "a composite locator.")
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


def publish_locator(profile, locname, locdata, desc, batchsize, 
                    sharing, hosted_folder):
    """Publish individual or composite locators."""

    # Define paths and connect to portal
    sddraft_path = os.path.join(downloads_dir, locname + ".sddraft")
    sd_path = os.path.join(downloads_dir, locname + ".sd")
    gis = GIS(profile=profile, verify_cert=True)

    try:    # Attempt to publish locator
        # Step 1: Create a definition draft
        arcpy.CreateGeocodeSDDraft(
            loc_path=locdata, 
            out_sddraft=sddraft_path, 
            service_name=locname, 
            server_type='ARCGIS_SERVER',
            copy_data_to_server=True,
            folder_name=hosted_folder, 
            summary=desc, 
            max_result_size=5,
            max_batch_size=batchsize, 
            suggested_batch_size=batchsize, 
            overwrite_existing_service=True)

        # Step 2: Stage and upload the service definition
        arcpy.server.StageService(sddraft_path, sd_path)
        server_url = enterprise_url + '/server'
        arcpy.UploadServiceDefinition_server(in_sd_file=sd_path, 
                                             in_server=server_url)
    except Exception as exc:
        arcpy.AddError(f"An error occurred while trying to upload "
                       f"service definition. {exc}")
        return None

    finally:    # Step 3: Clean up temporary files
        if os.path.exists(sddraft_path):
            os.remove(sddraft_path)
        if os.path.exists(sd_path):
            os.remove(sd_path)

    try:    # Step 4: Share the item
        search_result = gis.content.search(f"title:{locname}", 
                                           item_type='Geocode Service', 
                                           max_items=2)
        if not search_result:
            raise ValueError(f"Locator '{locname}' not found. Please check "
                             f"the connection and permissions.")
        elif len(search_result) > 1:
            raise ValueError(f"Multiple services with the name "
                             f"'{locname}' found. Ensure unique naming.")
        item = search_result[0]

        # Step 5: Move item to folder and set sharing
        item.move(hosted_folder)
        item.sharing.sharing_level = sharing
        print(f"Locator '{locname}' published and shared successfully.")
    except Exception as exc:
        print(f"An error occurred in sharing: {exc}")
        return None


#~~~~~~ Step 1: Download/copy layers that are needed for the locators ~~~~~~#
print("Step 1: Downloading/copying layers that are needed for the locators..")
start_time = time.time()  # Start timing
download_files(
    gdb_name = "LocatorData.gdb", layer_name = ssap_name,
    item_id = 'ab59956e886f403e8f427c2d675af4c3'
    )
download_files(
    gdb_name = "LocatorData.gdb", layer_name = rcl_name,
    item_id = '075860be1be94e8785afd6da1b75944e'
    )
copy_files(
    source_layer = r'MapData\DistanceMarkers',
    source_gdb = 'E:\\Data\\Production.gdb',
    dest_layer = 'DistanceMarkers',
    dest_gdb = os.path.join(root_dir, "Locators", "Data", "LocatorData.gdb"),
    )
end_time = time.time()  # End timing
print(f"Time lapsed: {(end_time - start_time)/60:.2f} minutes.\n")


#~~~~~~~~~~~~ Step 2: Search for and find all relevant locators ~~~~~~~~~~~~#
print("Step 2: Creating/rebuilding locators...")
start_time = time.time()  # Start timing

# Create, rebuild, and/or publish locators as needed
create_individual_loc(layer='AddressPoints', 
                      locname='PtAddress_General', 
                      field_mapping=ssap_field_mapping,
                      locrole='PointAddress')
create_individual_loc(layer='RoadCenterlines', 
                      locname='StAddress_General',
                      field_mapping=rcl_field_mapping,
                      locrole='StreetAddress')
create_composite_loc(
    name='Composite_General', 
    input_locs=[
        os.path.join(locator_path, "PtAddress_General.loc"),
        os.path.join(locator_path, "StAddress_General.loc")]
    )
publish_locator(profile=portal_profile_name, locname='Composite_General',
                locdata=os.path.join(locator_path, 'Composite_General.loc'),
                desc='Composite of point and street address locators. '
                'Intended to be used by call plotting applications',
                batchsize=1000, sharing='ORG',
                hosted_folder='Locators')

# Standalone batch locators
create_individual_loc(layer='RoadCenterlines', 
                      locname='StreetAddress_Standalone',
                      field_mapping=rcl_field_mapping,
                      locrole='StreetAddress')
create_individual_loc(layer='AddressPoints', 
                      locname='PointAddress_Standalone', 
                      field_mapping=ssap_field_mapping,
                      locrole='PointAddress')
publish_locator(profile=portal_profile_name, 
                locname='StreetAddress_Standalone',
                locdata=os.path.join(locator_path, 
                                     'StreetAddress_Standalone.loc'),
                desc='Streets-only locator for use in batch geocoding',
                batchsize=5000, sharing='ORG', hosted_folder='Locators')
publish_locator(profile=portal_profile_name, 
                locname='PointAddress_Standalone',
                locdata=os.path.join(locator_path, 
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
                         os.path.join(locator_path, "POI_DistMrks1.loc"),
                         os.path.join(locator_path, "POI_DistMrks2.loc"),
                         os.path.join(locator_path, "POI_DistMrks3.loc"),
                         os.path.join(locator_path, "POI_DistMrks4.loc"),
                         os.path.join(locator_path, "POI_DistMrks5.loc"),
                         os.path.join(locator_path, "POI_DistMrks6.loc")]
                     )
publish_locator(profile=portal_profile_name, 
                locname='POI_DistanceMarkers',
                locdata=locator_path + r'\composite_distmarkers.loc',
                desc='Includes different combinations of distance marker '
                'names and types for searching purposes',
                batchsize=10000, sharing='ORG', hosted_folder='Locators')

end_time = time.time()  # End timing
print(f"Time lapsed: {(end_time - start_time)/60:.2f} minutes.\n")