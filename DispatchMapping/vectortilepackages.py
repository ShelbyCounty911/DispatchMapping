### Script that rebuilds vector tile packages for use in dispatch mapping apps
### For documentation and requirements, see:
### https://github.com/ShelbyCounty911/DispatchMapping


import arcpy
import os
import datetime
import time
import logging
from arcgis.gis import GIS
from arcgis.gis import SharingLevel
import re


# Critical parameters. Edit as needed
root_dir = 'C:\\Automation\\DispatchMapping'
proj_path = 'E:\\DispatchMapping'


# Configure logging to output to the console
logging.basicConfig(level=logging.ERROR,    # Change to INFO, etc. as needed
                    format="%(asctime)s - %(levelname)s - %(message)s")
# Set overwrite env to true
arcpy.env.overwriteOutput = True


def cleanup_local_files(dirpath, filetype, pattern, del_index):
    """Clean up local files in a given directory based on pattern and index"""

    # Search dir for matching files using regex
    re_pattern = re.compile(pattern, flags=re.IGNORECASE)
    matching_files = [
        file for file in os.listdir(dirpath)
        if file.endswith(filetype) and re_pattern.search(file)]

    if len(matching_files) > del_index:     # del_index==0 means "delete all."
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
                print(f"An error occurred while attempting to delete "
                      f"{file_to_delete}: {exc}")


def create_vtpk(proj_path, proj_name, map_index, vtpkname):
    """Recreate vector tile packages and publish them"""
    # Set up static params
    date_time = datetime.datetime.now().strftime("%Y%m%d%H%M%S")
    aprx_path = os.path.join(proj_path, proj_name)
    vtpk_folder = os.path.join(proj_path, "VectorTilePackages")
    tile_index = os.path.join(vtpk_folder, "VTPK_Data.gdb", "VTPK_Index")

    # Open the ArcGIS Pro project (.aprx) that contains the maps to package
    project = arcpy.mp.ArcGISProject(str(aprx_path))
    proj_map = project.listMaps()[map_index]
    new_vtpk = os.path.join(vtpk_folder, f"{vtpkname}_{date_time}.vtpk")

    # Create vector tile index. Overwrite existing file if necessary
    arcpy.CreateVectorTileIndex_management(in_map=proj_map, 
                                           service_type="ONLINE", 
                                           out_featureclass=tile_index)

    try:    # Create new vtpk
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
        logging.error("Error creating vector tile package: %s", 
                      arcpy.GetMessages(2))
        return None
    return new_vtpk


def publish_vtpk(itemid, name, description, prof):
    '''Publish and replace existing hosted tile layers to preserve ItemIDs'''

    # Connect to arcgis online using a saved profile and set static params
    gis = GIS(profile=prof, verify_cert=True)
    date_time = datetime.datetime.now().strftime("%Y%m%d%H%M%S")
    dirpath = os.path.join(proj_path, "VectorTilePackages")
    arcpy.env.overwriteOutput = True

    # Fetch local vtpk file
    vtpk_files = [file for file in os.listdir(dirpath) 
                  if file.endswith('.vtpk')]
    matching_file = [f for f in vtpk_files if name in f]

    # Return the matching file
    if len(matching_file) != 1:
        print(f"Error: Expecting exactly ONE vector tile package in "
              f"{dirpath}. Got {len(matching_file)} instead")
        return None
    full_vtpk_path = os.path.join(dirpath, matching_file[0])

    # Upload vector tile package file to agol or enterprise
    item_properties = {
        "title": f"Basemap_{name}_{date_time}",
        "tags": 'VTPK',
        "type": 'Vector Tile Package',
        "category": 'Vector Tile Package',
        "description": description,
        "override": True}

    # Create folder if it doesn't already exist
    folder_name = "Vector Tile Layers"
    existing_folder = gis.content.folders.get(folder_name)
    folder = (gis.content.folders.create(folder_name) 
              if existing_folder is None 
              else existing_folder)

    # Upload vtpk to arcgis online
    vtpk_item = folder.add(item_properties, full_vtpk_path)

    # Publish new item, replace existing, and share with org
    if vtpk_item:
        vtpk_item = (vtpk_item.result() 
                     if hasattr(vtpk_item, 'result') 
                     else vtpk_item)
        vtpk_service_item = vtpk_item.publish()
        time.sleep(3)  # Wait for publish to complete
        
        # Get the service ID, not the package ID
        service_id = vtpk_service_item.id  # Use the newly published service ID
    
        search_results = gis.content.search(query=f"id:{itemid}", max_items=1)
        desired_title = f"Basemap_{name}"  # Title without date suffix

        if len(search_results) > 0:
            try:
                # Replace existing item in arcgis online
                gis.content.replace_service(itemid, service_id)
                # Set service sharing after replacement
                vtpk_service_item.sharing.sharing_level = SharingLevel.ORG

                # Strip date from title of replaced item
                try:
                    existing_item = gis.content.get(itemid)
                    if existing_item:
                        existing_item.update({'title': desired_title})
                        # Also update the service title:
                        vtpk_service_item.update({'title': desired_title})
                        existing_item.sharing.sharing_level = SharingLevel.ORG
                except Exception as exc:
                    print(f"Warning: could not update title "
                          f"for replaced item: {exc}")

                print(f"Successfully published "
                      f"'RadiusBasemap_{name}_{date_time}' in {prof.lower()}")
            except arcpy.ExecuteError:
                print(f"Error publishing vector tile package: "
                      f"{arcpy.GetMessages(1)}")
        else:
            # No existing item to replace
            vtpk_service_item.sharing.sharing_level = SharingLevel.ORG
            # Ensure that the newly uploaded item has the date removed
            try:
                vtpk_item.update({'title': desired_title})
                # Also update the service title:
                vtpk_service_item.update({'title': desired_title})
            except Exception as exc:
                print(f"Warning: could not update title for new item: {exc}")

            vtpk_item.sharing.sharing_level = SharingLevel.ORG
            print(f"ItemID '{itemid}' not found. Leaving new item as is")
            print("WARNING: Apps that depend on static ItemIDs may break")


def hosted_file_cleanup(pattern, layer_type, start_index, prof):
    """Clean up old vector tile packages from arcgis online"""

    # Connect to arcgis online and list all services based on layer type
    gis = GIS(profile=prof, verify_cert=True)
    results = gis.content.search(query="*", 
                                 item_type=layer_type, 
                                 max_items=100)

    # Filter results using regex and sort by title in descending order
    pattern = re.compile(pattern, re.IGNORECASE)
    filtered_items = [item for item in results 
                      if pattern.search(item.title.strip())]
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



#~~~~~~~~~~~~~~~~~~ Step 1: Rebuild and publish VTPK files ~~~~~~~~~~~~~~~~~~#
print("Step 1: Rebuilding and publishing vector tile packages...")
start_time = time.time()  # Start timing
vtpk_path = os.path.join(proj_path, "VectorTilePackages")
desc = (
    "Basemap of Shelby County, TN in the form of a vector tile layer. "
    "This basemap includes layers like address points and road centerlines "
    "that are critical for 9-1-1 call taking. \n"
    "This basemap is intended to be used as a background for "
    "dispatch mapping applications"
)

create_vtpk(proj_path=proj_path, 
            proj_name='Dispatch Map.aprx', 
            map_index=0, 
            vtpkname='WithoutImagery')
cleanup_local_files(dirpath=vtpk_path, 
                    filetype='.vtpk', 
                    pattern='WithoutImagery', 
                    del_index=1)
publish_vtpk(itemid='e39d1c8c10e9469d8c66f1d2745f12aa', 
             name='WithoutImagery', 
             description=desc,
             prof='agol')

create_vtpk(proj_path=proj_path, 
            proj_name='Dispatch Map.aprx', 
            map_index=1, vtpkname='WithImagery')
cleanup_local_files(dirpath=vtpk_path, 
                    filetype='.vtpk', 
                    pattern='WithImagery', 
                    del_index=1)
publish_vtpk(itemid='45e01684cb5d43179521d03b4cdec3a2', 
             name='WithImagery', 
             description=desc,
             prof='agol')

create_vtpk(proj_path=proj_path, 
            proj_name='Dispatch Map.aprx', 
            map_index=2, vtpkname='RapidSOS_Style')
cleanup_local_files(dirpath=vtpk_path, 
                    filetype='.vtpk', 
                    pattern='RapidSOS_Style', 
                    del_index=1)
publish_vtpk(itemid='e3ff47bdfb7f4bf797f1916a35361b6a', 
             name='RapidSOS_Style', 
             description=desc,
             prof='agol')

publish_vtpk(itemid='198e58fbd36b44f595734a36785a3c5a', 
             name='RapidSOS_Style',
             description=desc,
             prof='portal')

publish_vtpk(itemid='', 
             name='WithImagery',
             description=desc,
             prof='portal')

end_time = time.time()  # End timing
print(f"Time lapsed: {(end_time - start_time)/60:.2f} minutes.\n")


#~~~~~~~~~~~~~~~~~ Step 2: Clean up any remaining old files ~~~~~~~~~~~~~~~~~#
print("Step 2: Cleaning up old files locally and in portal...")
start_time = time.time()  # Start timing

# Note: Using RegEx and sorting to find old layers to delete in arcgis online.
# Be careful with RegEx edits.
hosted_file_cleanup(pattern=r"WithoutImagery_\d{14}", 
                    layer_type=r"Vector Tile Package", 
                    start_index=0,
                    prof='agol')
hosted_file_cleanup(pattern=r"WithoutImagery_\d{4}_\d{2}_\d{2}_\d{2}_\d{2}", 
                    layer_type=r"Vector Tile Service", 
                    start_index=0,
                    prof='agol')
hosted_file_cleanup(pattern=r"WithImagery_\d{14}", 
                    layer_type=r"Vector Tile Package", 
                    start_index=0,
                    prof='agol')
hosted_file_cleanup(pattern=r"With_Imagery_\d{4}_\d{2}_\d{2}_\d{2}_\d{2}", 
                    layer_type=r"Vector Tile Service", 
                    start_index=0,
                    prof='agol')
hosted_file_cleanup(pattern=r"rapidsos_style_\d{14}", 
                    layer_type=r"vector tile package", 
                    start_index=0,
                    prof='agol')
hosted_file_cleanup(pattern=r"rapidsos_style_\d{4}_\d{2}_\d{2}_\d{2}_\d{2}", 
                    layer_type=r"vector tile service", 
                    start_index=0,
                    prof='agol')
hosted_file_cleanup(pattern=r"RapidSOS_Style", 
                    layer_type=r"Vector Tile Package", 
                    start_index=0,
                    prof='portal')
hosted_file_cleanup(pattern=r"RapidSOS_Style", 
                    layer_type=r"Vector Tile Service", 
                    start_index=1,
                    prof='portal')
hosted_file_cleanup(pattern=r"WithImagery", 
                    layer_type=r"Vector Tile Package", 
                    start_index=0,
                    prof='portal')
hosted_file_cleanup(pattern=r"With_Imagery", 
                    layer_type=r"Vector Tile Service", 
                    start_index=1,
                    prof='portal')
print("Done cleaning up old files")

end_time = time.time()  # End timing
print(f"Time lapsed: {(end_time - start_time)/60:.2f} minutes.\n")