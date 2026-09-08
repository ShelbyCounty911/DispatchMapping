# Dispatch Mapping Automation

Automated pipeline for building, publishing, and maintaining vector tile packages and address locators for Shelby County 911 dispatch mapping applications.

![Internal use](https://img.shields.io/badge/Note-Internal%20use-red)

---

This project orchestrates the complete lifecycle of geospatial data products required by dispatch operations, including:
- **Vector Tile Packages (VTPKs)**: Web-optimized basemaps with critical 9-1-1 infrastructure data
- **Address Locators**: Geocoding services for address lookup and routing
- **Hosted Services**: Publishing and maintaining tile layers on ArcGIS Online and internal Portal

## Table of Contents

- [Quick Start](#quick-start)
- [Project Structure](#project-structure)
- [What This Project Does](#what-this-project-does)
- [Configuration](#configuration)
- [Usage](#usage)
- [Key Concepts](#key-concepts)
- [Troubleshooting](#troubleshooting)
- [Core Functions](#core-functions)
- [Contributing](#contributing)

## Quick Start

### Prerequisites

- **ArcGIS Pro** 2.8+ (provides Python, arcpy, the ArcGIS Python API, and the other libraries used by these scripts)
- Saved ArcGIS authentication profiles for AGOL and Portal
- Access to ArcGIS Enterprise (Portal) AND ArcGIS Online with publishing privileges
- Source data layers: Address Points, Road Centerlines, and other required basemap layers

### Installation

1. **Clone the repository**:
   ```powershell
   git clone https://github.com/ShelbyCounty911/DispatchMapping.git
   cd DispatchMapping
   ```

2. **Use the ArcGIS Pro Python environment**:
   - Run the workflows with the Python environment included with ArcGIS Pro. No separate Python or package installation is required.
   - The batch wrappers use `C:\Program Files\ArcGIS\Pro\bin\Python\envs\arcgispro-py3\python.exe` by default.

3. **Configure authentication profiles**:
   - Run `python scripts\setup.py` to create or refresh saved profiles for AGOL and Portal
   - Credentials are stored securely in the ArcGIS configuration directory
   - Verify access to both ArcGIS Online and ArcGIS Enterprise (Portal)

4. **Prepare ArcGIS Pro project**:
   - Open `Dispatch Map.aprx` in ArcGIS Pro (or equivalent project)
   - Verify maps are properly configured with required layers:
     - Map Index 0: Map 1
     - Map Index 1: Map 2
     - ... and so on...
   - Ensure all source layers are accessible (Address Points, Road Centerlines, etc.)
   - Save the project

5. **Create the local locator configuration**:
   ```powershell
   Copy-Item scripts\templates\config.yaml scripts\config.yaml
   ```
   - Replace every `REPLACE_ME_*` value in `scripts\config.yaml`.
   - The locator script resolves relative source and destination paths relative to the configuration file.
   - The VTPK section in the template is reserved and is not currently used.

6. **Configure the VTPK workflow**: 

   >Note: this section is actively being ported to the same process that's used for the locators section. The configuration below will become obsolete when this process is complete.
   
   - Open `scripts\vectortilepackages.py` and update the constants and publish configuration for the deployment:
	 - `ROOT_DIR`: Automation root directory (e.g., `C:\Automation\DispatchMapping`)
	 - `PROJ_PATH`: Path to the ArcGIS Pro project directory (the current default is a network path)
	 - `AGOL_URL` and `PORTAL_URL`: Service endpoints
	 - `AGOL_PUBLISH_CONFIGS` and `PORTAL_PUBLISH_CONFIGS`: map indexes, package names, profiles, and stable ItemIDs
	 - `MAX_WORKERS`: Thread pool size for cleanup tasks (default: 8)
	 - `AUTH_TIMEOUT`: Authentication timeout in seconds (default: 30)

7. **Run the pipeline**:
   
   >Note: showing these as running in parallel here, but they can be ran individually as well

   ```powershell 
   Start-Process C:\Program Files\ArcGIS\Pro\bin\Python\envs\arcgispro-py3\python.exe scripts\locators.py
   Start-Process C:\Program Files\ArcGIS\Pro\bin\Python\envs\arcgispro-py3\python.exe scripts\vectortilepackages.py
   ```

## Project Structure

```
DispatchMapping/
├── README.md                          # This file — project documentation
├── scripts/
│   ├── locators.py                    # YAML-driven address locator workflow
│   ├── vectortilepackages.py          # Main VTPK rebuild pipeline
│   ├── setup.py                       # Authentication and connection setup
│   ├── *.bat                          # Windows workflow wrappers
│   └── templates/config.yaml          # Safe-to-copy locator configuration template
├── scripts/config.yaml               # Local, ignored locator configuration
├── locators/                          # Locator artifacts and staging data
├── logs/                              # Runtime logs
└── locators/data/locatordata.gdb/    # Locator staging data (created at runtime)
```

The ArcGIS Pro project is not stored in this repository. The VTPK workflow currently expects `Dispatch Map.aprx` under the path configured by `PROJ_PATH`. Without `--write_to`, the locator script writes to the repository-level `Locators` directory; Windows treats that name as the same directory as `locators`. Again, this entire legacy setup is in the process of being changed.

## What This Project Does

### 1. Vector Tile Package Rebuild (`scripts/vectortilepackages.py`)

Automatically creates, publishes, and manages vector tile packages for web-based dispatch mapping. This is the primary component of the pipeline.

#### Workflow

```
Step 1: Build (Sequential, arcpy not thread-safe)
  ├─ Create vector tile index from map layers
  ├─ Build indexed VTPK files for each configured map
  └─ Clean up old local VTPK files

Step 2: Publish (Sequential, to avoid server overload)
  ├─ Upload VTPK to ArcGIS Online (AGOL)
  ├─ Publish as hosted vector tile layer
  ├─ Replace existing production service (preserving ItemID)
  ├─ Upload VTPK to Portal
  ├─ Publish as hosted vector tile layer
  └─ Replace existing portal service

Step 3: Remote Cleanup (Parallel, network-bound)
  ├─ Walk each (profile, layer_type) combination concurrently
  ├─ Delete staging and temporary items matching patterns
  └─ Preserve stable production ItemIDs (apps depend on them)
```

#### Key Features

- **Stable ItemIDs**: Preserves production service IDs so webmaps continue working across rebuilds
- **URL Stability**: Service URLs don't change on each rebuild (critical for embedded webmap styleUrls)
- **Automatic Retries**: Handles transient AGOL server errors with exponential backoff (15s, 30s, 60s, 120s...)
- **Smart Cleanup**: Additive deletion model — only packages matching configured patterns are removed; unrelated items always protected
- **Thread-Safe**: Properly handles arcpy limitations and credential system constraints
- **Concurrent Operations**: Uses ThreadPoolExecutor for parallel network-bound cleanup

#### Configuration

Edit `AGOL_PUBLISH_CONFIGS` and `PORTAL_PUBLISH_CONFIGS` dictionaries:

```python
{
	"vtpkname": "WithImagery",              # Package/file name (no .vtpk extension)
	"map_index": 1,                         # Index of map in Dispatch Map.aprx
	"itemid": "7980f41ad89442129a2f...",   # Existing AGOL/Portal ItemID to replace
	"prof": "agol",                         # Profile: "agol" or "portal"
}
```

#### Cleanup Rules

Cleanup patterns are automatically derived from publish configs:

- **Vector Tile Package items**: Match on filename exactly (e.g., `WithImagery.vtpk`)
- **Vector Tile Layer items**: Match on title prefix (e.g., `Basemap_WithImagery_`)

Examples:
- Staging titles like `Basemap_WithImagery_20240115143022` match the title prefix pattern and are deleted
- Production titles like `Basemap_WithImagery` don't match (no trailing underscore) and are protected
- Items not matching any pattern are never touched, even in the same folder

### 2. Address Locator Management (`scripts/locators.py`)

Maintains geocoding services used by dispatch for address lookup and verification. The workflow is configured through YAML and:

- **Stages source data** from local datasets or ArcGIS REST feature layers
- **Rebuilds locators** from staged geodatabases (address points, road centerlines, POIs, and distance markers)
- **Builds composite locators** from the individual locator definitions
- **Publishes services** to both ArcGIS Online and Portal
- **Manages sharing** and permissions for dispatch users
- **Cleans up** old versions to reduce clutter

### 3. Setup & Authentication (`scripts/setup.py`)

Establishes and maintains secure connections to ArcGIS services:

- **Creates profiles**: Stores credentials securely for AGOL and Portal
- **Tests connectivity**: Verifies access to both services
- **Configures URLs**: Sets up Portal and AGOL endpoints
- **Validates permissions**: Checks publishing privileges

## Configuration

### Critical Parameters

Edit these in `scripts\vectortilepackages.py`:

```python
# Directory paths
ROOT_DIR = "C:\\Automation\\DispatchMapping"    # Automation root
PROJ_PATH = r"\\sc911-gis01\gis\DispatchMapping" # ArcGIS Pro project directory

# Service URLs
AGOL_URL = "https://www.arcgis.com"
PORTAL_URL = "https://arcgis.shelbycounty911.org/portal"

# Performance tuning
MAX_WORKERS = 8                    # Concurrent cleanup threads
AUTH_TIMEOUT = 30                  # Seconds before auth timeout
```

### Logging Configuration

Set logging level in `scripts\vectortilepackages.py`:

```python
logging.basicConfig(
	level=logging.ERROR,  # Change to INFO, WARNING, DEBUG as needed
	format="%(asctime)s - %(levelname)s - %(message)s",
)
```

The VTPK script reads these values from its Python constants; it does not currently
support environment-variable overrides.

## Usage

### Run Complete Pipeline

```powershell
python scripts\vectortilepackages.py
```

The VTPK workflow builds packages sequentially, publishes them, and then cleans up
staging items. The combined batch wrapper runs the locator and VTPK workflows in
parallel, so those two workflows may overlap.

### Run Individual Components

```powershell
# Vector tile packages only
C:\Program Files\ArcGIS\Pro\bin\Python\envs\arcgispro-py3\python.exe scripts\vectortilepackages.py

# Address locators only
C:\Program Files\ArcGIS\Pro\bin\Python\envs\arcgispro-py3\python.exe scripts\locators.py

# Address locators with explicit configuration and output directory
C:\Program Files\ArcGIS\Pro\bin\Python\envs\arcgispro-py3\python.exe scripts\locators.py --config scripts\config.yaml --write_to locators

# Setup and authentication
C:\Program Files\ArcGIS\Pro\bin\Python\envs\arcgispro-py3\python.exe scripts\setup.py
```

### Batch Wrappers

For Windows scheduled tasks or quick execution, the wrappers are in `scripts\`:

```powershell
# Complete pipeline (locators + VTPKs)
.\scripts\locators_and_vtpk.bat

# Vector tile packages only
.\scripts\vectortilepackages_only.bat

# Address locators only
.\scripts\locators_only.bat

# Setup/authentication
.\scripts\setup.bat
```

The batch files currently contain hardcoded paths from the pre-reorganization
layout (`C:\Automation\DispatchMapping\DispatchMapping\...`). Update those
variables before using them on the current repository layout, or invoke the
Python scripts directly as shown above. `locators_and_vtpk.bat` starts both
workflows concurrently and waits for both exit-code files.

### Scheduled Execution (Windows Task Scheduler)

Create an automated daily rebuild:

```powershell
# Create trigger for 2:00 AM daily
$trigger = New-ScheduledTaskTrigger -Daily -At "02:00"

# Create action to run Python script
$action = New-ScheduledTaskAction `
	-Execute "python.exe" `
   -Argument "C:\Automation\DispatchMapping\scripts\vectortilepackages.py"

# Register scheduled task
$task = Register-ScheduledTask `
	-TaskName "Dispatch Mapping - Rebuild Vector Tiles" `
	-Trigger $trigger `
	-Action $action `
	-RunLevel Highest `
	-Description "Automated rebuild of dispatch mapping VTPK basemaps"
```

View scheduled tasks:
```powershell
Get-ScheduledTask -TaskName "*Dispatch*"
```

## Key Concepts

### Why Stable ItemIDs Matter

Webmaps embed service URLs directly in their JSON definition. If a service URL changes on every rebuild, dependent webmaps break. This project maintains stable URLs by:

1. Creating staging VTPK and service items with timestamped names
2. Calling the REST API's `/replaceService` endpoint directly
3. Passing `replacedServiceName=""` to prevent AGOL from archiving the old service
4. Replacing content in-place without renaming the production item

Result: Apps referencing services by ItemID continue working across all rebuilds.

### Thread Safety Constraints

This project carefully manages threading limitations:

- **arcpy**: Not thread-safe. VTPK creation remains sequential on main thread only.
- **ArcGIS Profile System**: Not thread-safe. GIS objects created on main thread before being passed to workers to prevent credential file corruption.
- **Network Operations**: Safe for concurrent execution. Cleanup tasks run in parallel thread pool.

### Authentication Timeout

The script enforces a 30-second authentication timeout to prevent hanging in automated contexts:

- Credentials validated on main thread before pipeline starts
- If timeout occurs, script fails fast instead of blocking indefinitely
- Useful for scheduled tasks that cannot prompt for credentials

## Troubleshooting

### Authentication Timeout

**Error**: `Authentication timed out after 30s for profile 'agol'`

**Causes**:
- Profile missing or expired
- Network connectivity issue
- Configuration directory not writable

**Solutions**:
1. Re-run setup: `python scripts\setup.py`
2. Verify credentials haven't expired in AGOL/Portal
3. Check network connectivity
4. Ensure ArcGIS configuration directory (`%APPDATA%\ESRI\ArcGISRuntimeSDK`) is writable

### replaceService Returns Error Code 0

**Error**: `replaceService returned error: code=0`

**Cause**: Transient AGOL server-side failure (common even when service is fully ready)

**Solutions**:
- Script automatically retries with exponential backoff (15s, 30s, 60s, 120s...)
- If all 10 retries fail (~2 minutes total), wait 60+ seconds and re-run
- Verify AGOL status: https://www.arcgis.com/home/signin.html
- Check Portal status if using Portal services

### Service Not Ready After Publishing

**Warning**: `Service 'WithImagery' may not be fully initialized after 180 seconds. Proceeding anyway.`

**Cause**: AGOL is still indexing/processing the published service

**Solutions**:
1. Wait a few minutes then verify service appears in AGOL at expected URL
2. If replacement fails, temporary service remains in AGOL/Portal
3. Delete the orphaned temporary item manually and re-run
4. Increase `max_wait_attempts` in `publish_vtpk()` function if timeouts continue

### VTPK File Not Found

**Error**: `Expected VTPK file not found under the configured project path`

**Causes**:
- `PROJ_PATH` points to wrong directory
- `VectorTilePackages` folder doesn't exist
- Map not found at specified index in ArcGIS Pro project
- Map contains invalid or missing layers

**Solutions**:
1. Verify `PROJ_PATH` in `scripts\vectortilepackages.py` matches the actual project location
2. Ensure `VectorTilePackages` folder exists (script creates if missing)
3. Open `Dispatch Map.aprx` and verify maps exist at configured indices:
   - Index 0, 1, 2 should have maps with vector tile layers
4. Verify all source layers (address points, road centerlines, etc.) are present and valid
5. Test the script manually with the configured ArcGIS Pro Python environment: `python scripts\vectortilepackages.py`

### Permission Denied on Cleanup

**Error**: `Error deleting item ...: Access Denied`

**Cause**: Authenticated profile doesn't own the items or lacks admin privileges

**Solutions**:
1. Cleanup restricted to `owner:{username}` for safety
2. Verify profile user owns items (or has admin status)
3. Check sharing permissions allow deletion
4. If using a service account, ensure it has publishing privileges

### ArcGIS Pro Python Environment Not Found

**Error**: `ModuleNotFoundError: No module named 'arcpy'`

**Causes**:
- The script is being run with a Python environment other than the one bundled with ArcGIS Pro
- ArcGIS Pro is not installed or its Python environment path is unavailable

**Solutions**:
1. Use Python bundled with ArcGIS Pro (usually at `C:\Program Files\ArcGIS\Pro\bin\Python`). Download ArcGIS Pro if necessary

### Items Not Deleted During Cleanup

**Issue**: Old staging items remain after cleanup phase

**Causes**:
- Items don't match cleanup patterns
- Items in protected ItemID list
- Items owned by different user

**Solutions**:
1. Verify item title matches expected pattern (e.g., `Basemap_WithImagery_` prefix)
2. Check item isn't in `_STABLE_SERVICE_IDS` list
3. Ensure logged-in user owns the items
4. Delete items manually via AGOL/Portal interface if needed

## Core Functions

### Vector Tile Packages

**`create_vtpk(proj_path, proj_name, map_index, vtpkname)`**
- Creates indexed vector tile package from ArcGIS Pro map
- Returns: Path to created VTPK file or None on error
- Must be called sequentially (arcpy not thread-safe)

**`publish_vtpk(itemid, name, description, gis)`**
- Uploads VTPK to AGOL/Portal and publishes hosted tile layer
- If itemid provided, replaces existing service content (preserving ItemID)
- Thread-safe with pre-authenticated GIS object
- Handles service readiness checks and replace retries

**`replace_service_via_rest(gis, to_replace_id, replacement_id)`**
- Calls AGOL `/replaceService` REST endpoint directly
- Passes `replacedServiceName=""` to prevent service archiving
- Returns: Parsed JSON response
- Raises RuntimeError on HTTP or logical errors

**`replace_service_with_retry(gis, service_id, itemid, name, max_attempts=10, base_wait=15)`**
- Retries service replacement with exponential backoff
- Handles transient Error Code 0 failures
- Returns: True on success, False if all attempts fail
- Wait times: 15s, 30s, 60s, 120s, 240s...

**`hosted_file_cleanup(layer_type, gis, targets, protected_ids)`**
- Deletes hosted items matching configured cleanup patterns
- Additive model: only items matching patterns are deleted
- Protected ItemIDs always preserved regardless of pattern match
- Rescans AGOL/Portal before deletion to catch recent changes

**`cleanup_local_files(dirpath, filetype, pattern, del_index)`**
- Cleans up old local VTPK files in directory
- Keeps most recent `del_index` files, deletes rest
- del_index=1 keeps the 1 most recent file

### Address Locators

**`rebuild_locator(locator_name, source_gdb, locator_gdb)`**
- Rebuilds address locator from source geodatabase
- Optimizes for address search performance
- Returns: Path to rebuilt locator file

**`publish_locator(locator_item_id, locator_name, gis)`**
- Publishes locator service to AGOL/Portal
- Updates sharing and metadata
- Returns: Published service item

### Setup & Authentication

**`get_gis(profile, url, verify_cert=True)`**
- Authenticates to AGOL or Portal with timeout protection
- Returns: Authenticated GIS object
- Raises RuntimeError if authentication times out (30s default) or fails
- Runs authentication in daemon thread to prevent hanging

## Performance Considerations

- **Build phase**: 10-30 minutes (arcpy processing time)
- **Publish phase**: 5-15 minutes per service (network-dependent)
- **Cleanup phase**: 1-5 minutes (parallel, depends on item count)
- **Total runtime**: 30-60+ minutes for complete pipeline

### Optimization Tips

- Adjust `MAX_WORKERS` based on network and server capacity (default: 8)
- Run during off-peak hours to reduce server load
- Monitor task execution time to identify bottlenecks
- Use appropriate logging level (ERROR=less verbose, INFO=detailed)

## Security

- **Credentials**: Stored in encrypted ArcGIS configuration directory
- **Tokens**: Retrieved from GIS objects; transmitted via HTTPS only
- **Profile System**: Not thread-safe; GIS objects created sequentially to prevent corruption
- **REST Endpoint**: Called directly with explicit `replacedServiceName=""` to prevent mutations
- **Cleanup Model**: Additive (whitelist) approach prevents accidental deletion of unrelated items
- **Owner Scope**: Cleanup restricted to `owner:{username}` for safety

## General Requirements

✅ **Software**:
- ArcGIS Pro 2.8+ (standard or advanced licensing)
- The ArcGIS Pro installation provides Python and all libraries required by these scripts

✅ **Access & Infrastructure**:
- ArcGIS Online organization with publishing privileges
- ArcGIS Enterprise (Portal) deployment with publishing privileges
- Network connectivity to both services

✅ **Data & Configuration**:
- Properly formatted ArcGIS Pro project (`Dispatch Map.aprx`)
- Source layers: Address Points, Road Centerlines, Distance Markers (as applicable)
- All layers must be accessible (hosted, local, or enterprise GDB)
- Saved authentication profiles for AGOL and Portal

## Contributing

To contribute to this project:

1. Fork the repository
2. Create a feature branch (`git checkout -b feature/your-feature`)
3. Make changes and test thoroughly
4. Commit with clear messages (`git commit -m 'Add feature description'`)
5. Push to branch (`git push origin feature/your-feature`)
6. Open a Pull Request with detailed description

See the GitHub repository for current issues and feature requests:
https://github.com/ShelbyCounty911/DispatchMapping

## Support & Resources

- **GitHub Repository**: https://github.com/ShelbyCounty911/DispatchMapping
- **ArcGIS Online**: https://www.arcgis.com
- **ArcGIS Developers**: https://developers.arcgis.com
- **ArcPy Documentation**: https://pro.arcgis.com/en/pro-app/latest/arcpy
- **ArcGIS REST API**: https://resources.arcgis.com/en/help/arcgis-rest-api/

## License

This is free and unencumbered software released into the public domain.

Anyone is free to copy, modify, publish, use, compile, sell, or
distribute this software, either in source code form or as a compiled
binary, for any purpose, commercial or non-commercial, and by any
means.

In jurisdictions that recognize copyright laws, the author or authors
of this software dedicate any and all copyright interest in the
software to the public domain. We make this dedication for the benefit
of the public at large and to the detriment of our heirs and
successors. We intend this dedication to be an overt act of
relinquishment in perpetuity of all present and future rights to this
software under copyright law.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND,
EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF
MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT.
IN NO EVENT SHALL THE AUTHORS BE LIABLE FOR ANY CLAIM, DAMAGES OR
OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE,
ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR
OTHER DEALINGS IN THE SOFTWARE.

---

**Version**: 2.0
**Last Updated**: September 8th, 2026
**Maintained By**: Shelby County 911 GIS/IT
**Project**: https://github.com/ShelbyCounty911/DispatchMapping
