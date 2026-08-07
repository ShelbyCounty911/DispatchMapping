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

- **Python 3.7+**
- **ArcGIS Pro** 2.8+ (for arcpy and Pro project support)
- **ArcGIS Python API**: `pip install arcgis`
- **Requests library**: `pip install requests`
- Saved ArcGIS authentication profiles for AGOL and Portal
- Access to ArcGIS Enterprise (Portal) AND ArcGIS Online with publishing privileges
- Source data layers: Address Points, Road Centerlines, and other required basemap layers

### Installation

1. **Clone the repository**:
   ```powershell
   git clone https://github.com/ShelbyCounty911/DispatchMapping.git
   cd DispatchMapping
   ```

2. **Install Python dependencies**:
   ```powershell
   pip install arcgis requests
   ```

3. **Configure authentication profiles**:
   - Run `python setup.py` to create or refresh saved profiles for AGOL and Portal
   - Credentials are stored securely in the ArcGIS configuration directory
   - Verify access to both ArcGIS Online and ArcGIS Enterprise (Portal)

4. **Prepare ArcGIS Pro project**:
   - Open `Dispatch Map.aprx` in ArcGIS Pro
   - Verify maps are properly configured with required layers:
	 - Map Index 0: WithoutImagery basemap (no imagery layer)
	 - Map Index 1: WithImagery basemap (with imagery)
	 - Map Index 2: RapidSOS_Style basemap (RapidSOS-optimized styling)
   - Ensure all source layers are accessible (Address Points, Road Centerlines, etc.)
   - Save the project

5. **Edit configuration**:
   - Open `vectortilepackages.py` and update parameters:
	 - `ROOT_DIR`: Automation root directory (e.g., `C:\Automation\DispatchMapping`)
	 - `PROJ_PATH`: Path to ArcGIS Pro project directory (e.g., `E:\DispatchMapping`)
	 - `AGOL_URL`: ArcGIS Online URL (default: `https://www.arcgis.com`)
	 - `PORTAL_URL`: Internal Portal URL (e.g., `https://arcgis.shelbycounty911.org/portal`)
	 - `MAX_WORKERS`: Thread pool size for cleanup tasks (default: 8)
	 - `AUTH_TIMEOUT`: Authentication timeout in seconds (default: 30)

6. **Run the pipeline**:
   ```powershell
   python vectortilepackages.py
   ```

## Project Structure

```
DispatchMapping/
├── README.md                          # This file — project documentation
├── vectortilepackages.py              # Main VTPK rebuild pipeline
├── locators.py                        # Address locator management
├── setup.py                           # Authentication & connection setup
├── setup.bat                          # Batch wrapper for setup
├── locators_only.bat                  # Run locators only
├── vectortilepackages_only.bat        # Run VTPK rebuild only
├── locators_and_vtpk.bat              # Run both locators and VTPKs
├── Dispatch Map.aprx                  # ArcGIS Pro project with vector maps
│                                      # Must contain 3 maps at indices 0, 1, 2
└── VectorTilePackages/                # Local VTPK storage (created at runtime)
	└── VTPK_Data.gdb/                 # Temporary tile index geodatabase
```

## What This Project Does

### 1. Vector Tile Package Rebuild (`vectortilepackages.py`)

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

### 2. Address Locator Management (`locators.py`)

Maintains geocoding services used by dispatch for address lookup and verification:

- **Rebuilds locators** from source geodatabases (address points, road centerlines)
- **Publishes services** to both ArcGIS Online and Portal
- **Manages sharing** and permissions for dispatch users
- **Cleans up** old versions to reduce clutter

### 3. Setup & Authentication (`setup.py`)

Establishes and maintains secure connections to ArcGIS services:

- **Creates profiles**: Stores credentials securely for AGOL and Portal
- **Tests connectivity**: Verifies access to both services
- **Configures URLs**: Sets up Portal and AGOL endpoints
- **Validates permissions**: Checks publishing privileges

## Configuration

### Critical Parameters

Edit these in `vectortilepackages.py`:

```python
# Directory paths
ROOT_DIR = "C:\\Automation\\DispatchMapping"    # Automation root
PROJ_PATH = "E:\\DispatchMapping"               # ArcGIS Pro project directory

# Service URLs
AGOL_URL = "https://www.arcgis.com"
PORTAL_URL = "https://arcgis.shelbycounty911.org/portal"

# Performance tuning
MAX_WORKERS = 8                    # Concurrent cleanup threads
AUTH_TIMEOUT = 30                  # Seconds before auth timeout
```

### Logging Configuration

Set logging level in `vectortilepackages.py`:

```python
logging.basicConfig(
	level=logging.ERROR,  # Change to INFO, WARNING, DEBUG as needed
	format="%(asctime)s - %(levelname)s - %(message)s",
)
```

### Environment Variables

Optional runtime overrides:

```powershell
$env:AUTH_TIMEOUT = "30"
$env:MAX_WORKERS = "8"
```

## Usage

### Run Complete Pipeline

```powershell
python vectortilepackages.py
```

Runs all three phases: build, publish, and cleanup.

### Run Individual Components

```powershell
# Vector tile packages only
python vectortilepackages.py

# Address locators only
python locators.py

# Setup and authentication
python setup.py
```

### Batch Wrappers

For Windows scheduled tasks or quick execution:

```powershell
# Complete pipeline (locators + VTPKs)
.\locators_and_vtpk.bat

# Vector tile packages only
.\vectortilepackages_only.bat

# Address locators only
.\locators_only.bat

# Setup/authentication
.\setup.bat
```

### Scheduled Execution (Windows Task Scheduler)

Create an automated daily rebuild:

```powershell
# Create trigger for 2:00 AM daily
$trigger = New-ScheduledTaskTrigger -Daily -At "02:00"

# Create action to run Python script
$action = New-ScheduledTaskAction `
	-Execute "python.exe" `
	-Argument "C:\Automation\DispatchMapping\vectortilepackages.py"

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
1. Re-run setup: `python setup.py`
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

**Error**: `Expected VTPK file not found: E:\DispatchMapping\VectorTilePackages\WithImagery.vtpk`

**Causes**:
- `PROJ_PATH` points to wrong directory
- `VectorTilePackages` folder doesn't exist
- Map not found at specified index in ArcGIS Pro project
- Map contains invalid or missing layers

**Solutions**:
1. Verify `PROJ_PATH` in `vectortilepackages.py` matches actual project location
2. Ensure `VectorTilePackages` folder exists (script creates if missing)
3. Open `Dispatch Map.aprx` and verify maps exist at configured indices:
   - Index 0, 1, 2 should have maps with vector tile layers
4. Verify all source layers (address points, road centerlines, etc.) are present and valid
5. Test build manually: `python -c "from vectortilepackages import create_vtpk; create_vtpk('E:\\DispatchMapping', 'Dispatch Map.aprx', 0, 'WithoutImagery')"`

### Permission Denied on Cleanup

**Error**: `Error deleting item ...: Access Denied`

**Cause**: Authenticated profile doesn't own the items or lacks admin privileges

**Solutions**:
1. Cleanup restricted to `owner:{username}` for safety
2. Verify profile user owns items (or has admin status)
3. Check sharing permissions allow deletion
4. If using a service account, ensure it has publishing privileges

### arcpy Module Not Found

**Error**: `ModuleNotFoundError: No module named 'arcpy'`

**Causes**:
- arcpy not installed or not in Python path
- Using wrong Python environment (not the one bundled with ArcGIS Pro)

**Solutions**:
1. Use Python bundled with ArcGIS Pro (usually at `C:\Program Files\ArcGIS\Pro\bin\Python`)
2. Or install arcpy: `pip install arcpy` (requires ArcGIS Pro or standalone installation)
3. Verify installation: `python -c "import arcpy; print(arcpy.__version__)"`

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
- Python 3.7+ with ArcGIS Pro environment
- ArcGIS Pro 2.8+ (standard or advanced licensing)
- No additional Python packages required beyond arcgis and requests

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

N/A. For internal use only.

---

**Version**: 2.0
**Last Updated**: 2024
**Maintained By**: Shelby County 911 GIS/IT
**Project**: https://github.com/ShelbyCounty911/DispatchMapping
