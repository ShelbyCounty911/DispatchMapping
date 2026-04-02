"""
Rebuilds vector tile packages for use in dispatch mapping apps.
For documentation and requirements, see:
https://github.com/ShelbyCounty911/DispatchMapping
"""

import datetime
import logging
import os
import re
import time
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
import traceback

import arcpy
from arcgis.gis import GIS, SharingLevel


# ---------------------------------------------------------------------------
# Critical parameters — edit as needed
# ---------------------------------------------------------------------------

ROOT_DIR = "C:\\Automation\\DispatchMapping"
PROJ_PATH = "E:\\DispatchMapping"  # Different location because of space considerations
MAX_WORKERS = 8                    # For multithreading - adjust as needed
AUTH_TIMEOUT = 30                  # Seconds to wait for GIS authentication before giving up

AGOL_URL = "https://www.arcgis.com"
PORTAL_URL = "https://arcgis.shelbycounty911.org/portal"

# Configure logging to output to the console
logging.basicConfig(
    level=logging.ERROR,  # Change to INFO, etc. as needed
    format="%(asctime)s - %(levelname)s - %(message)s",
)

arcpy.env.overwriteOutput = True

# ---------------------------------------------------------------------------
# Configurations
# ---------------------------------------------------------------------------

AGOL_PUBLISH_CONFIGS = [
    {
        "vtpkname": "WithoutImagery",
        "map_index": 0,
        "itemid": "719e1a2a399d45f6b80b2f2fe929237d",
        "prof": "agol",
    },
    {
        "vtpkname": "WithImagery",
        "map_index": 1,
        "itemid": "fdb1b8af509445c69c58cdd7520e73fe",
        "prof": "agol",
    },
    {
        "vtpkname": "RapidSOS_Style",
        "map_index": 2,
        "itemid": "6f5fd62e989d4533a50be0db5cc4a03c",
        "prof": "agol",
    },
]

# Portal-only publishes run after the main VTPK loop
PORTAL_PUBLISH_CONFIGS = [
    {
        "itemid": "83e0c5a2893743e984c9d72d4a939630",
        "vtpkname": "RapidSOS_Style",
        "prof": "portal",
    },
    {
        "itemid": "3fb9db41ec2c45f3b0df32c2ccc78519",
        "vtpkname": "WithImagery",
        "prof": "portal",
    },
]

# Stable service item IDs that must never be deleted, keyed by profile.
# These are the ItemIDs whose tile content gets replaced in-place each run
# so that apps referencing them by ID continue to work.
_STABLE_SERVICE_IDS: dict[str, frozenset] = {
    prof: frozenset(
        cfg["itemid"]
        for cfg in (*AGOL_PUBLISH_CONFIGS, *PORTAL_PUBLISH_CONFIGS)
        if cfg["prof"] == prof
    )
    for prof in ("agol", "portal")
}

# (prof, layer_type) — one entry per item type per profile to clean up.
# Vector Tile Packages are deleted unconditionally (all are transient upload
# artifacts). Vector Tile Layer services are deleted except for the stable
# ItemIDs listed in _STABLE_SERVICE_IDS.
CLEANUP_CONFIGS = [
    ("agol",   "Vector Tile Package"),
    ("agol",   "Vector Tile Layer"),
    ("portal", "Vector Tile Package"),
    ("portal", "Vector Tile Layer"),
]

DESC = (
    "Basemap of Shelby County, TN in the form of a vector tile layer. "
    "This basemap includes layers like address points and road centerlines "
    "that are critical for 9-1-1 call taking. \n"
    "This basemap is intended to be used as a background for "
    "dispatch mapping applications"
)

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
            result["gis"] = GIS(
                url=url,
                profile=profile,
                verify_cert=verify_cert,
            )
        except Exception as exc:
            result["error"] = exc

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

    return result["gis"]


# ---------------------------------------------------------------------------
# Functions
# ---------------------------------------------------------------------------

def cleanup_local_files(dirpath, filetype, pattern, del_index):
    """Clean up local files in a given directory based on pattern and index."""
    re_pattern = re.compile(pattern, flags=re.IGNORECASE)
    matching_files = [
        f for f in os.listdir(dirpath)
        if f.endswith(filetype) and re_pattern.search(f)
    ]

    if len(matching_files) <= del_index:  # del_index==0 means "delete all"
        return

    matching_files.sort(
        key=lambda f: os.path.getmtime(os.path.join(dirpath, f)),
        reverse=True,
    )

    # Delete files from del_index onward, keeping the most recent ones
    for file_to_delete in matching_files[del_index:]:
        full_path = os.path.join(dirpath, file_to_delete)
        try:
            os.remove(full_path)
        except Exception as exc:
            print(
                f"An error occurred while attempting to delete "
                f"{file_to_delete}: {exc}"
            )


def create_vtpk(proj_path, proj_name, map_index, vtpkname):
    """Recreate a vector tile package from an ArcGIS Pro project map.

    NOTE: arcpy is not thread-safe. This function must always be called
    sequentially, never inside a thread pool.
    """
    date_time = datetime.datetime.now().strftime("%Y%m%d%H%M%S")
    aprx_path = os.path.join(proj_path, proj_name)
    vtpk_folder = os.path.join(proj_path, "VectorTilePackages")
    tile_index = os.path.join(vtpk_folder, "VTPK_Data.gdb", "VTPK_Index")
    project = arcpy.mp.ArcGISProject(str(aprx_path))
    proj_map = project.listMaps()[map_index]
    new_vtpk = os.path.join(vtpk_folder, f"{vtpkname}_{date_time}.vtpk")

    # Create the tile index feature class from the map's layers.
    # Required for "INDEXED" tile structure.
    arcpy.CreateVectorTileIndex_management(
        in_map=proj_map,
        service_type="ONLINE",
        out_featureclass=tile_index,
    )

    try:
        arcpy.CreateVectorTilePackage_management(
            in_map=proj_map,
            output_file=new_vtpk,
            tile_structure="INDEXED",
            min_cached_scale=295828763.7957775,
            max_cached_scale=141.062147,
            index_polygons=tile_index,
            summary=f"Shelby County 9-1-1 Vector Tile Package ({vtpkname})",
            tags="Radius",
        )
        print(f"Successfully created {new_vtpk}")
    except arcpy.ExecuteError:
        logging.error(
            "Error creating vector tile package: %s", arcpy.GetMessages(2)
        )
        return None

    return new_vtpk


def replace_service_with_retry(gis, service_id, itemid, name, max_attempts=10, base_wait=15):
    """Attempt replace_service up to max_attempts times with exponential backoff.

    The ArcGIS Online replace_service endpoint occasionally returns Error Code 0
    (a transient server-side failure) even when the new service is fully ready.
    Retrying with a short sleep resolves this in practice.

    Args:
        gis (GIS):          Authenticated GIS object.
        service_id (str):   Item ID of the newly published (temporary) service.
        itemid (str):       Item ID of the stable existing service to preserve.
        name (str):         Human-readable VTPK name, used in log messages.
        max_attempts (int): Total number of tries before giving up.
        base_wait (int):    Seconds to wait before the first retry; doubles each attempt.

    Returns:
        bool: True if replacement succeeded, False if all attempts failed.
    """
    wait = base_wait
    for attempt in range(1, max_attempts + 1):
        try:
            gis.content.replace_service(
                replace_item=service_id,
                new_item=itemid,
                replace_metadata=False,
            )
            print(f"replace_service succeeded for '{name}' on attempt {attempt}.")
            return True
        except Exception as exc:
            print(
                f"replace_service attempt {attempt}/{max_attempts} failed for '{name}': {exc}"
            )
            if attempt < max_attempts:
                print(f"  Waiting {wait}s before retry...")
                time.sleep(wait)
                wait *= 2  # Exponential backoff: 15s, 30s, 60s, 120s...

    print(f"ERROR: replace_service failed for '{name}' after {max_attempts} attempts.")
    return False


def publish_vtpk(itemid, name, description, gis):
    """Publish and replace existing hosted tile layers to preserve ItemIDs.

    Args:
        itemid (str):      The existing portal item ID to replace, or empty
                           string for a fresh publish.
        name (str):        The VTPK name used to locate the local file and
                           title the item.
        description (str): Description text for the published item.
        gis (GIS):         An already-authenticated GIS object. Must be
                           instantiated on the main thread before being passed
                           here. The arcgis profile system is not thread-safe
                           and will corrupt the profile file if GIS() is called
                           from within a thread pool worker.
    """
    try:
        date_time = datetime.datetime.now().strftime("%Y%m%d%H%M%S")
        dirpath = os.path.join(PROJ_PATH, "VectorTilePackages")

        vtpk_files = [f for f in os.listdir(dirpath) if f.endswith(".vtpk")]
        matching_file = [f for f in vtpk_files if name in f]

        if len(matching_file) != 1:
            print(
                f"Error: Expecting exactly ONE vector tile package matching "
                f"'{name}' in {dirpath}. Got {len(matching_file)} instead."
            )
            return None

        full_vtpk_path = os.path.join(dirpath, matching_file[0])
        desired_title = f"Basemap_{name}"

        item_properties = {
            "title": f"Basemap_{name}_{date_time}",
            "tags": "VTPK",
            "type": "Vector Tile Package",
            "category": "Vector Tile Package",
            "description": description,
            "override": True,
        }

        # Create hosted folder if needed
        folder_name = "Vector Tile Layers"
        existing_folder = gis.content.folders.get(folder_name)
        folder = (
            gis.content.folders.create(folder_name)
            if existing_folder is None
            else existing_folder
        )

        vtpk_item = folder.add(item_properties, full_vtpk_path)
        if not vtpk_item:
            print(f"ERROR: Could not upload '{full_vtpk_path}'")
            return None

        # Unwrap Job -> Item before any further operations
        vtpk_item = (
            vtpk_item.result() if hasattr(vtpk_item, "result") else vtpk_item
        )

        # Publish with timestamped name to avoid service name conflicts,
        # then rename the source VTPK item immediately after
        vtpk_service_item = vtpk_item.publish()

        if vtpk_service_item is None:
            print(f"ERROR: publish() returned None for '{name}'. Aborting.")
            return None
        vtpk_item.update({"title": desired_title})

        # Wait for the service to be fully ready before replacing
        service_id = vtpk_service_item.id
        max_wait_attempts = 18
        wait_interval = 10
        service_ready = False

        for attempt in range(max_wait_attempts):
            try:
                service_item = gis.content.get(service_id)
                if service_item and getattr(service_item, "title", None) is not None:
                    service_ready = True
                    print(f"Service '{name}' is ready after {attempt * wait_interval} seconds.")
                    break
            except Exception as exc:
                print(f"Attempt {attempt + 1}: Service not ready yet -- {exc}")

            if attempt < max_wait_attempts - 1:
                time.sleep(wait_interval)

        if not service_ready:
            print(
                f"WARNING: Service '{name}' may not be fully initialized "
                f"after {max_wait_attempts * wait_interval} seconds. Proceeding anyway."
            )

        if itemid:
            search_results = gis.content.search(query=f"id:{itemid}", max_items=1)
            if search_results:
                # AGOL holds an internal lock on a service item for roughly
                # 90-120 seconds after a previous replace_service completes.
                # This lock is not reflected in item.status() - the item reports
                # 'completed' immediately - so there is no way to poll for it.
                # A flat pre-sleep is the most reliable workaround: it ensures
                # the lock has cleared before the first replace attempt, avoiding
                # wasted retries against a server that will reject us regardless.
                pre_replace_wait = 120
                print(f"Waiting {pre_replace_wait}s for AGOL lock to clear on '{name}'...")
                time.sleep(pre_replace_wait)

                replaced_ok = replace_service_with_retry(
                    gis=gis,
                    service_id=service_id,
                    itemid=itemid,
                    name=name,
                )

                if replaced_ok:
                    # Delete the now-orphaned temporary service item
                    temp_service = gis.content.get(service_id)
                    if temp_service:
                        try:
                            temp_service.delete(permanent=True)
                        except Exception as exc:
                            print(f"Warning: Could not delete temp service item '{service_id}': {exc}")

                    # Re-fetch the now-replaced item by the original stable itemid
                    # after replace_service() consumes it.
                    replaced_item = gis.content.get(itemid)
                    if replaced_item:
                        replaced_item.update({"title": desired_title})
                        replaced_item.sharing.sharing_level = SharingLevel.ORG

                    print(
                        f"Successfully published "
                        f"'RadiusBasemap_{name}_{date_time}' in {gis.url}"
                    )
                # If all retries failed, the temp service is left in place and
                # the error has already been printed by replace_service_with_retry.
            else:
                print(f"ItemID '{itemid}' not found. Leaving new item as is.")
                print("WARNING: Apps that depend on static ItemIDs may break.")
        else:
            # No itemid — fresh publish path
            try:
                vtpk_service_item.update({"title": desired_title})
                vtpk_service_item.sharing.sharing_level = SharingLevel.ORG
                vtpk_item.sharing.sharing_level = SharingLevel.ORG

                print(
                    f"Successfully published fresh layer "
                    f"'{desired_title}' in {gis.url} "
                    f"with new ItemID: {service_id}"
                )
            except Exception as exc:
                print(f"Warning: Could not finalize fresh publish for '{name}': {exc}")
                traceback.print_exc()

    except Exception as exc:
        print(f"[ERROR] publish_vtpk failed for '{name}':")
        traceback.print_exc()
        return None


def hosted_file_cleanup(layer_type, gis, protected_ids=frozenset()):
    """Delete hosted items of a given type from ArcGIS Online / Portal.

    For "Vector Tile Package" items every result is deleted — they are all
    transient upload artifacts and none should be kept after publishing.

    For "Vector Tile Layer" (service) items, any item whose ID appears in
    protected_ids is skipped. Those are the stable services whose content was
    replaced in-place and must not be removed.

    Args:
        layer_type (str):    The item type to target (e.g. 'Vector Tile Package').
        gis (GIS):           An already-authenticated GIS object. Must be
                             instantiated on the main thread. See publish_vtpk
                             docstring for details.
        protected_ids (set): Item IDs to preserve. Only meaningful for service
                             types; ignored for package types.
    """
    results = gis.content.search(query="*", item_type=layer_type, max_items=100)

    if not results:
        print(f"No items found of type '{layer_type}'.")
        return

    for item in results:
        # Skip stable services that apps depend on via their fixed ItemID.
        if item.id in protected_ids:
            print(f"Skipping stable service: {item.title} ({item.id})")
            continue
        try:
            # Re-fetch by ID before deleting. publish_vtpk may have already
            # deleted this item inline (e.g. the temp service after a successful
            # replace), so the search snapshot can be stale by the time we get here.
            live_item = gis.content.get(item.id)
            if live_item is None:
                print(f"Skipping already-deleted item: {item.title}")
                continue
            live_item.delete(permanent=True)
            print(f"Deleted old item: {item.title}")
        except Exception as exc:
            print(f"Error deleting item {item.title}: {exc}")


def _publish_task(cfg, description, gis_map):
    """Worker wrapper for publish_vtpk, used by the thread pool.

    Args:
        cfg (dict):      A VTPK config entry with 'itemid', 'vtpkname',
                         and 'prof' keys.
        description str: Description text forwarded to publish_vtpk.
        gis_map (dict):  Map of profile name -> authenticated GIS object.
    """
    gis = gis_map[cfg["prof"]]
    publish_vtpk(
        itemid=cfg["itemid"],
        name=cfg["vtpkname"],
        description=description,
        gis=gis,
    )
    return cfg["vtpkname"]


def _cleanup_task(args):
    """Worker wrapper for hosted_file_cleanup, used by the thread pool.

    Args:
        args (tuple): (prof, layer_type, gis, protected_ids)
    """
    prof, layer_type, gis, protected_ids = args
    hosted_file_cleanup(layer_type=layer_type, gis=gis, protected_ids=protected_ids)
    return layer_type


def run_with_thread_pool(tasks, worker_fn, label):
    """Submit a list of tasks to a ThreadPoolExecutor and surface any errors.

    Args:
        tasks:     Iterable of task arguments passed individually to worker_fn.
        worker_fn: Callable that accepts a single task argument.
        label:     Human-readable label used in progress/error messages.
    """
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        futures = {executor.submit(worker_fn, task): task for task in tasks}
        for future in as_completed(futures):
            try:
                result = future.result()
                print(f"[{label}] Completed: {result}")
            except Exception as exc:
                print(f"[{label}] Task failed: {exc}")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    """Orchestrate the full VTPK rebuild pipeline.

    Execution order
    ---------------
    Step 0 - Authentication (sequential, main thread only):
        Instantiate one GIS object per profile. The arcgis profile system is
        NOT thread-safe. Calling GIS(profile=...) from inside a thread pool
        will cause concurrent writes to the .arcgisprofile file, corrupting or
        wiping saved credentials. All GIS objects must be created here and
        passed into worker functions rather than constructed inside threads.

    Step 1 - Build phase (sequential, arcpy is not thread-safe):
        For each VTPK config: create the package, then prune old local files.

    Step 2 - Publish phase (sequential, network-bound):
        Upload and replace all AGOL-hosted tile layers, then do the same for
        the portal-only items.

    Step 3 - Remote cleanup phase (parallel, network-bound):
        Delete all Vector Tile Package items (transient upload artifacts) and
        any orphaned Vector Tile Layer service items from AGOL / Portal
        concurrently. Stable service ItemIDs defined in the publish configs
        are always preserved.
    """

    # ~~~~~~~~~~~~~~~~~~~~~~~ Step 0: Authenticate ~~~~~~~~~~~~~~~~~~~~~~~~~~~#
    # GIS objects must be created sequentially on the main thread.
    # They are passed into all thread pool workers to avoid profile corruption.
    print("Authenticating profiles (main thread)...")
    gis_map = {
        "agol": get_gis(
            profile="agol",
            url=AGOL_URL,
            verify_cert=True,
        ),
        "portal": get_gis(
            profile="portal",
            url=PORTAL_URL,
            verify_cert=False,  # Internal portal uses a self-signed cert
        ),
    }
    print("Authentication successful.\n")

    # ~~~~~~~~~~~~~~~~~~~~~~~~~~~ Step 1: Build ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~#
    # arcpy is not thread-safe, so creation must remain sequential.
    print("Building vector tile packages (sequential)...")
    start_time = time.time()

    vtpk_path = os.path.join(PROJ_PATH, "VectorTilePackages")

    for cfg in AGOL_PUBLISH_CONFIGS:
        create_vtpk(
            proj_path=PROJ_PATH,
            proj_name="Dispatch Map.aprx",
            map_index=cfg["map_index"],
            vtpkname=cfg["vtpkname"],
        )
        cleanup_local_files(
            dirpath=vtpk_path,
            filetype=".vtpk",
            pattern=cfg["vtpkname"],
            del_index=1,
        )

    print(f"Time lapsed: {(time.time() - start_time) / 60:.2f} minutes.\n")

    # ~~~~~~~~~~~~~~~~~~~~~~~~~~ Step 2: Publish ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~#
    # Publish tasks run sequentially. The server can get overloaded if too
    # many publish requests are made at once, causing some to fail.
    print("Publishing VTPKs...")
    start_time = time.time()

    for cfg in AGOL_PUBLISH_CONFIGS:
        _publish_task(cfg, DESC, gis_map)

    for cfg in PORTAL_PUBLISH_CONFIGS:
        _publish_task(cfg, DESC, gis_map)

    print(f"Time lapsed: {(time.time() - start_time) / 60:.2f} minutes.\n")

    # ~~~~~~~~~~~~~~~~~~~~~~~~~~ Step 3: Cleanup ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~#
    # GIS objects are injected from gis_map - never instantiated inside workers.
    print(f"Cleaning up old remote files (up to {MAX_WORKERS} threads)...")
    start_time = time.time()

    cleanup_tasks = [
        (
            prof,
            layer_type,
            gis_map[prof],
            # Protect stable service IDs for service types;
            # packages need no protection.
            _STABLE_SERVICE_IDS[prof] if layer_type == "Vector Tile Layer" else frozenset(),
        )
        for prof, layer_type in CLEANUP_CONFIGS
    ]

    run_with_thread_pool(
        tasks=cleanup_tasks,
        worker_fn=_cleanup_task,
        label="Remote cleanup",
    )

    print("Done cleaning up old files.")
    print(f"Time lapsed: {(time.time() - start_time) / 60:.2f} minutes.\n")


if __name__ == "__main__":
    main()