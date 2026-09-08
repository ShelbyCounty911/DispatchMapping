"""
Builds/rebuilds vector tile packages for use in dispatch mapping apps.

By Bruno Blanco for Shelby County 9-1-1 of TN.
Assisted by several Claude, Gemini, Copilot, and Chat GPT models.

For full documentation, see:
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
import requests

import arcpy
from arcgis.gis import GIS, SharingLevel


# ---------------------------------------------------------------------------
# Critical parameters — edit as needed
# ---------------------------------------------------------------------------

ROOT_DIR = "C:\\Automation\\DispatchMapping"
PROJ_PATH = r"\\sc911-gis01\gis\DispatchMapping"  # Different location because of space considerations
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
        "itemid": "83e53d1924b34a63a3d99752e6c297ff",
        "prof": "agol",
    },
    {
        "vtpkname": "WithImagery",
        "map_index": 1,
        "itemid": "7980f41ad89442129a2f1c1e29a980b8",
        "prof": "agol",
    },
    {
        "vtpkname": "RapidSOS_Style",
        "map_index": 2,
        "itemid": "4e4e5af53c1c415bb0b20f79c592993a",
        "prof": "agol",
    },
]

# Portal-only publishes run after the main VTPK loop
PORTAL_PUBLISH_CONFIGS = [
    {
        "itemid": "354ba12331c24227afc4577d3de2498e",
        "vtpkname": "RapidSOS_Style",
        "prof": "portal",
    },
    {
        "itemid": "1ccc46285df14be3be2468ecf67c0feb",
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

# (prof, layer_type) — drives which (profile, type) combinations cleanup
# walks. The actual decision of *which items to delete* lives in
# _CLEANUP_TARGETS, which is derived from the publish configs below so
# that cleanup is additive: only items matching a configured pattern are
# eligible for deletion. Anything unrelated is safe by default.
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
# Cleanup target derivation
# ---------------------------------------------------------------------------

def _build_cleanup_targets(
    *config_lists: list[dict],
) -> dict[str, dict[str, list[dict]]]:
    """Derive cleanup match patterns from the publish configs.

    For each (prof, vtpkname) pair, register two patterns:
      - Vector Tile Package items: match on filename '<vtpkname>.vtpk'
        (item.name on a published VTPK is its source filename)
      - Vector Tile Layer items: match on title prefix
        'Basemap_<vtpkname>_' which catches transient staging titles
        like 'Basemap_WithImagery_20260506121530'.

    The protected production items (whose desired_title is exactly
    'Basemap_<vtpkname>' with no trailing underscore) do not match the
    title_prefix pattern, so they're naturally excluded. They're also
    filtered out explicitly via _STABLE_SERVICE_IDS as belt-and-suspenders.
    """
    targets: dict[str, dict[str, list[dict]]] = {}
    seen: set[tuple[str, str]] = set()

    for cfg_list in config_lists:
        for cfg in cfg_list:
            key = (cfg["prof"], cfg["vtpkname"])
            if key in seen:
                continue
            seen.add(key)

            prof_targets = targets.setdefault(cfg["prof"], {
                "Vector Tile Package": [],
                "Vector Tile Layer":   [],
            })
            prof_targets["Vector Tile Package"].append(
                {"match": "name", "value": f"{cfg['vtpkname']}.vtpk"}
            )
            prof_targets["Vector Tile Layer"].append(
                {"match": "title_prefix", "value": f"Basemap_{cfg['vtpkname']}_"}
            )

    return targets


_CLEANUP_TARGETS = _build_cleanup_targets(
    AGOL_PUBLISH_CONFIGS, PORTAL_PUBLISH_CONFIGS,
)


def _item_matches_targets(item, patterns: list[dict]) -> bool:
    """Return True if an item matches any of the configured cleanup patterns.

    Match kinds:
      - 'name':         item.name equals the configured value exactly
      - 'title_prefix': item.title starts with the configured value
    """
    item_name  = getattr(item, "name", None)  or ""
    item_title = getattr(item, "title", None) or ""

    for pattern in patterns:
        match_kind = pattern["match"]
        value      = pattern["value"]

        if match_kind == "name" and item_name == value:
            return True
        if match_kind == "title_prefix" and item_title.startswith(value):
            return True

    return False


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
            result["gis"] = GIS(    # type: ignore
                url=url,
                profile=profile,
                verify_cert=verify_cert,
            )
        except Exception as exc:
            result["error"] = exc   # type: ignore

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

    return result["gis"]    # type: ignore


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

    The VTPK filename is intentionally NOT timestamped. The published
    AGOL service inherits its name from the filename, and webmaps embed
    the resulting service URL in their JSON. A stable filename gives
    a stable URL, which is what dependent webmaps need to keep working
    across rebuilds.
    """
    aprx_path = os.path.join(proj_path, proj_name)
    vtpk_folder = os.path.join(proj_path, "VectorTilePackages")
    tile_index = os.path.join(vtpk_folder, "VTPK_Data.gdb", "VTPK_Index")
    project = arcpy.mp.ArcGISProject(str(aprx_path))
    proj_map = project.listMaps()[map_index]
    new_vtpk = os.path.join(vtpk_folder, f"{vtpkname}.vtpk")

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


def replace_service_via_rest(gis, to_replace_id, replacement_id):
    """Call the AGOL/Portal /replaceService REST endpoint directly.

    The Python SDK's gis.content.replace_service() does not expose the
    'replacedServiceName' parameter. When omitted, AGOL archives the
    production service by appending a timestamp to its name, which mutates
    the URL on the production item. Webmaps that embed that URL (vector
    tile basemap styleUrls, in particular) then break on every run.

    Calling the REST endpoint directly with an explicit replacedServiceName
    of "" suppresses the timestamp-archive behavior, leaving the production
    item's URL stable across runs.

    Token retrieval (gis.session.auth.token) and session URL (gis.url) are
    public, documented attributes of the GIS object — no use of private
    SDK internals.

    Args:
        gis (GIS):              Authenticated GIS object.
        to_replace_id (str):    REST 'toReplaceItemId' — the production item
                                whose content is being updated.
        replacement_id (str):   REST 'replacementItemId' — the staging item
                                providing the new content. Consumed by AGOL
                                on success.

    Returns:
        dict: The parsed JSON response from the REST endpoint.

    Raises:
        RuntimeError: If the HTTP call fails or the JSON response indicates
                      an error.
    """
    token = gis.session.auth.token
    username = gis.users.me.username
    endpoint = f"{gis.url}/sharing/rest/content/users/{username}/replaceService"

    payload = {
        "toReplaceItemId":     to_replace_id,
        "replacementItemId":   replacement_id,
        "replacedServiceName": "",
        "replaceMetadata":     "false",
        "createNewItem":       "false",
        "f":                   "json",
        "token":               token,
    }

    resp = requests.post(endpoint, data=payload, timeout=60)
    resp.raise_for_status()
    body = resp.json()

    # AGOL returns 200 OK with an embedded error object on logical failures.
    if "error" in body:
        err = body["error"]
        raise RuntimeError(
            f"replaceService returned error: code={err.get('code')} "
            f"message={err.get('message')!r} details={err.get('details')!r}"
        )
    if not body.get("success", False):
        raise RuntimeError(f"replaceService returned non-success body: {body!r}")

    return body


def replace_service_with_retry(gis, service_id, itemid, name, max_attempts=10, base_wait=15):
    """Attempt replace_service up to max_attempts times with exponential backoff.

    The ArcGIS Online replace_service endpoint occasionally returns Error Code 0
    (a transient server-side failure) even when the new service is fully ready.
    Retrying with a short sleep resolves this in practice.

    Calls the REST endpoint directly via replace_service_via_rest rather than
    through gis.content.replace_service(), so that replacedServiceName="" can
    be passed and the production service URL stays stable across runs.

    Args:
        gis (GIS):          Authenticated GIS object.
        service_id (str):   Item ID of the newly published (staging) service.
        itemid (str):       Item ID of the stable production service to preserve.
        name (str):         Human-readable VTPK name, used in log messages.
        max_attempts (int): Total number of tries before giving up.
        base_wait (int):    Seconds to wait before the first retry; doubles each attempt.

    Returns:
        bool: True if replacement succeeded, False if all attempts failed.
    """
    wait = base_wait
    for attempt in range(1, max_attempts + 1):
        try:
            replace_service_via_rest(
                gis=gis,
                to_replace_id=itemid,
                replacement_id=service_id,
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

        # The VTPK filename is intentionally not timestamped (see create_vtpk).
        # AGOL derives the published service name from this filename, and
        # webmaps embed the resulting URL in their JSON; a stable filename
        # produces a stable URL.
        expected_filename = f"{name}.vtpk"
        full_vtpk_path = os.path.join(dirpath, expected_filename)

        if not os.path.isfile(full_vtpk_path):
            print(f"Error: Expected VTPK file not found: {full_vtpk_path}")
            return None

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

        # Publish. The service name is derived from the VTPK filename, which
        # is stable across runs by design — see create_vtpk.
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
                # 60-120 seconds after a previous replace_service completes.
                # This lock is not reflected in item.status() - the item reports
                # 'completed' immediately - so there is no way to poll for it.
                # A flat pre-sleep is the most reliable workaround: it ensures
                # the lock has cleared before the first replace attempt, avoiding
                # wasted retries against a server that will reject us regardless.
                pre_replace_wait = 60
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
                        f"'Basemap_{name}_{date_time}' in {gis.url}"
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


def hosted_file_cleanup(layer_type, gis, targets, protected_ids=frozenset()):
    """Delete hosted items matching configured cleanup patterns.

    Only items whose name or title matches one of the supplied target
    patterns are eligible for deletion. Items in protected_ids are
    skipped even if they would otherwise match — those are the stable
    production services that apps reference by fixed ItemID.

    This is an additive cleanup model: anything not explicitly named in
    the publish configs is left alone, so accidental deletion of unrelated
    layers in the same AGOL/Portal account is not possible.

    Args:
        layer_type (str):    The item type to target (e.g. 'Vector Tile Package').
        gis (GIS):           An already-authenticated GIS object. Must be
                             instantiated on the main thread. See publish_vtpk
                             docstring for details.
        targets (list[dict]): Pattern list from _CLEANUP_TARGETS for this
                              (profile, layer_type). Empty list = no-op.
        protected_ids (set):  Item IDs to preserve regardless of pattern match.
    """
    if not targets:
        print(f"No cleanup targets configured for '{layer_type}'. Skipping.")
        return

    # Restrict to items owned by the current user. An owner-scoped query is
    # more predictable than a wildcard '*' across AGOL/Portal versions.
    username = gis.users.me.username
    results = gis.content.search(
        query=f"owner:{username}",
        item_type=layer_type,
        max_items=500,
    )

    if not results:
        print(f"No items found of type '{layer_type}'.")
        return

    for item in results:
        # Skip stable services that apps depend on via their fixed ItemID.
        if item.id in protected_ids:
            print(f"Skipping protected item: {item.title} ({item.id})")
            continue

        # Only touch items that match the configured cleanup patterns.
        # Anything else (manual uploads, unrelated layers, future additions
        # not yet wired into the publish configs) is left alone by default.
        if not _item_matches_targets(item, targets):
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
            print(f"Deleted: {item.title} ({item.type})")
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
        args (tuple): (prof, layer_type, gis, targets, protected_ids)
    """
    prof, layer_type, gis, targets, protected_ids = args
    hosted_file_cleanup(
        layer_type=layer_type,
        gis=gis,
        targets=targets,
        protected_ids=protected_ids,
    )
    return f"{prof}/{layer_type}"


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
        Walk each (profile, layer_type) combination concurrently, deleting
        only items that match the cleanup patterns derived from the publish
        configs (see _CLEANUP_TARGETS). Stable production ItemIDs are
        always preserved.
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
    # Cleanup is additive: items are only deleted if they match a pattern
    # derived from the publish configs (see _CLEANUP_TARGETS). Unrelated
    # items in the same AGOL/Portal account are left untouched.
    print(f"Cleaning up old remote files (up to {MAX_WORKERS} threads)...")
    start_time = time.time()

    cleanup_tasks = [
        (
            prof,
            layer_type,
            gis_map[prof],
            _CLEANUP_TARGETS.get(prof, {}).get(layer_type, []),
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