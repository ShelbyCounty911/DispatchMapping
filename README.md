# Dispatch Mapping Automation

Automated pipeline for building, publishing, and maintaining vector tile packages and address locators for Shelby County 911 dispatch mapping applications.

This repository contains automation code only. It does not include the ArcGIS Pro
project, operational datasets, credentials, or access to an ArcGIS organization.
Public availability of the code does not make dispatch data or production
services public.

---

This project orchestrates the complete lifecycle of geospatial data products required by dispatch operations, including:
- **Vector Tile Packages (VTPKs)**: Web-optimized basemaps with critical 9-1-1 infrastructure data
- **Address Locators**: Geocoding services for address lookup and routing
- **Hosted Services**: Publishing and maintaining tile layers on an organization you configure

## Table of Contents

- [Quick Start](#quick-start)
- [Project Structure](#project-structure)
- [What This Project Does](#what-this-project-does)
- [Configuration](#configuration)
- [Usage](#usage)
- [Key Concepts](#key-concepts)
- [Troubleshooting](#troubleshooting)
- [Public Use and Data](#public-use-and-data)
- [License](#license)
- [Contributing](#contributing)

## Quick Start

### Prerequisites

- **ArcGIS Pro 3.3 or later**. Pro 3.3 includes Python 3.11.8; the scripts use Python 3.10+ syntax. See [Esri's Pro 3.3 release notes](https://pro.arcgis.com/en/pro-app/3.3/get-started/whats-new-in-arcgis-pro.htm).
- A valid ArcGIS Pro license and the ArcGIS Python environment authorized for stand-alone use. See [Esri's licensing requirements for Python outside Pro](https://pro.arcgis.com/en/pro-app/3.3/arcpy/get-started/installing-python-for-arcgis-pro.htm).
- An ArcGIS Online or ArcGIS Enterprise organization and permissions for the operations you intend to run. Locator publishing requires an Enterprise Portal and federated Server.
- Your own ArcGIS Pro project, source data, and permission to access and publish them.

### Installation

*Note: using powershell for all CLI examples.*

1. **Clone the repository**:
   ```powershell
   git clone https://github.com/ShelbyCounty911/DispatchMapping.git
   cd DispatchMapping
   ```

2. **Use the ArcGIS Pro Python environment**:
   - Run the workflows with the Python environment included with ArcGIS Pro. No separate Python or package installation is required.
   - The CLI examples use the default ArcGIS Pro Python installation path; adjust `$python` if Pro is installed elsewhere.

3. **Create the local configuration**:
   ```powershell
   Copy-Item scripts\templates\config.yaml scripts\config.yaml
   ```
   - Set the ArcGIS Online and Portal URLs under `authentication.profiles`.
   - Set `authentication.portal_server_url` to the matching federated server endpoint.
   - Replace every `REPLACE_ME_*` value, customize the example entries, and configure your source data, locator builds, and VTPK builds.

4. **Configure authentication profiles**:
   - Run `scripts\setup.py --config scripts\config.yaml` with the ArcGIS Pro interpreter to create or validate the configured profiles; see the CLI examples below.
   - Credentials are stored in ArcGIS's local profile store that is specific to each user, not in this repository's config file. The ArcGIS profile store is encrypted.

5. **Prepare ArcGIS Pro project**:
   - Supply your own `.aprx` file and set `vtpks.shared.project` in your local config.
   - Make sure the configured map indices and layers match your project, and that all referenced data is accessible.

6. **Run the workflows**: Use the commands in [Usage](#usage). The VTPK CLI builds locally by default; publishing and remote cleanup require explicit flags.

## Project Structure

```
DispatchMapping/
├── README.md                          # This file — project documentation
├── scripts/
│   ├── locators.py                    # YAML-driven address locator workflow
│   ├── vectortilepackages.py          # Main VTPK rebuild pipeline
│   ├── setup.py                       # Authentication and connection setup
│   └── templates/config.yaml          # Safe-to-copy configuration template
├── scripts/config.yaml               # Local, ignored deployment configuration
├── locators/                          # Locator artifacts and staging data
├── logs/                              # Runtime logs
└── locators/data/locatordata.gdb/    # Locator staging data (created at runtime)
```

The ArcGIS Pro project and data are not distributed with this repository. Set
your project's path in `vtpks.shared.project` in your ignored local config.

## What This Project Does

### 1. Vector Tile Package Rebuild (`scripts/vectortilepackages.py`)

Automatically creates, publishes, and manages vector tile packages for web-based dispatch mapping. This is the primary component of the pipeline.

#### Workflow

The default command builds VTPKs locally only. Use `--publish` to upload packages
and create or replace hosted services. Use `--cleanup` to permanently delete
matching stale remote items. Use `--plan-remote` to list cleanup candidates
without building, publishing, or deleting.

```
Step 1: Build (Sequential, arcpy not thread-safe)
  ├─ Create vector tile index from map layers
  ├─ Build indexed VTPK files for each configured map

Step 2: Publish (only with --publish; sequential to avoid server overload)
   ├─ Upload each VTPK to the configured ArcGIS organization
   ├─ Publish as a hosted vector tile layer
   └─ Replace the configured service or create a new one

Step 3: Remote Cleanup (only with --cleanup; parallel, network-bound)
  ├─ Walk each (profile, layer_type) combination concurrently
  ├─ Delete staging and temporary items matching patterns
  └─ Preserve stable production ItemIDs (apps depend on them)
```

#### Key Features

- **Stable ItemIDs**: Replaces the configured service when `replace_id` is set
- **Automatic Retries**: Retries transient service-replacement failures
- **Scoped Cleanup**: Targets are derived from configured build names, limited to the authenticated user's items, and stable IDs are protected
- **Thread-Safe**: Properly handles arcpy limitations and credential system constraints
- **Concurrent Operations**: Uses ThreadPoolExecutor for parallel network-bound cleanup

#### Configuration

Configure each package under `vtpks.shared.builds` in `scripts/config.yaml`:

```yaml
vtpks:
   shared:
      profile: agol
      project: C:/path/to/DispatchMap.aprx
      builds:
         Example_Basemap:
            mapindex: 1
            replace_id: REPLACE_ME_EXISTING_ITEM_ID
            description: Example basemap
```

The profile URL comes from `authentication.profiles`.

#### Cleanup Rules

Cleanup patterns are derived from configured build names and only search items
owned by the signed-in user:

- **Vector Tile Package items**: Match the configured filename exactly (for example, `WithImagery.vtpk`)
- **Vector Tile Layer items**: Match titles beginning with that filename (for example, `WithImagery.vtpk_`)

Examples:
- Staging items with a configured VTPK filename prefix are cleanup candidates
- Item IDs listed as `replace_id` are protected
- Items not matching any pattern are never touched, even in the same folder

### 2. Address Locator Management (`scripts/locators.py`)

Maintains geocoding services used by dispatch for address lookup and verification. The workflow is configured through YAML and:

- **Stages source data** from local datasets or ArcGIS REST feature layers, stopping the run if a source fails or returns no records
- **Trial builds every locator** from a small temporary sample before rebuilding or publishing, so ArcGIS itself rejects bad source or destination field mappings; temporary data is removed afterwards
- **Rebuilds locators** from staged geodatabases (address points, road centerlines, POIs, and distance markers)
- **Checks optional known-good samples** against complete individual locators before replacement, reporting the match and Esri confidence score when available
- **Builds composite locators** from the individual locator definitions
- **Replaces locators safely** by building under a timestamped name and removing the old locator only after the new build succeeds; any build failure stops the run before publishing, and timestamped leftovers are removed
- **Publishes locator services** to the configured ArcGIS Enterprise Portal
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

Set deployment-specific values in `scripts\config.yaml`:

```yaml
authentication:
   profiles:
      agol: https://www.arcgis.com
      portal: https://portal.example.com/portal
   portal_server_url: https://server.example.com/server

vtpks:
   shared:
      profile: agol
      project: C:/path/to/DispatchMap.aprx
```

VTPK builds, map indices, and stable item IDs are configured under
`vtpks.shared.builds`. The selected profile URL is read from
`authentication.profiles`; legacy configs may keep `vtpks.shared.url` until
migrated. UNC-hosted ArcGIS Pro projects are copied to the current user's temp
directory before building; set `vtpks.shared.project_copy_dir` to override it.

### Logging Configuration

Set logging level in `scripts\vectortilepackages.py`:

```python
logging.basicConfig(
	level=logging.ERROR,  # Change to INFO, WARNING, DEBUG as needed
	format="%(asctime)s - %(levelname)s - %(message)s",
)
```

Logging level and the remote-cleanup worker limit remain script settings; service
endpoints and project paths belong in the YAML config.

### Static run dashboard

Both workflows can write static HTML summaries to a local or network directory:

```yaml
reporting:
  directory: '\\server\share\dispatch-status'  # or a local directory
```

Set `directory` to `~`, or omit `reporting`, to disable dashboard output.
Relative paths are resolved relative to the YAML file. The account running the
script needs permission to create and replace files in this directory.

Open `index.html` to see both workflows side by side as status cards. The card
headings link to `locators.html` and `vtpks.html`. Each workflow replaces only
its own latest completed summary and then rebuilds `index.html`.
The cards show the mode, timestamps, duration, and individual step outcomes,
plus how long ago each run completed. An open page reloads every five minutes.
They do not keep run history or report live progress. An old completion time
may indicate a missed, interrupted, or still-running job; use an external
monitor if missed jobs must generate alerts.

The summaries omit raw exception messages and tracebacks; consult process output
for diagnostics. Build names and operational status are visible on the pages,
so restrict access appropriately. A separate web server is required to serve
the directory; configuring a Cloudflare tunnel is outside these scripts.

An unhandled workflow error or failed required build, publication, or cleanup
returns a nonzero exit code. A known-good locator mismatch remains a warning
with exit code 0 and no locator publication. If the dashboard is enabled and
writing it fails, the process exits nonzero and prints the reporting error.
Failures before the configuration can be loaded, abrupt termination, and
machine outages may leave the previous summary unchanged. If publishing a
summary fails after the workflow page was replaced, the page may show the
workflow outcome even though reporting itself failed; check the process exit
code and output.

## Usage

Run commands from the repository root in PowerShell. Set the ArcGIS Pro
interpreter path once:

```powershell
$python = "C:\Program Files\ArcGIS\Pro\bin\Python\envs\arcgispro-py3\python.exe"
```

Create or validate authentication profiles:  
*Note: this only needs to run once if credentials remain the same*

```powershell
& $python scripts\setup.py --config scripts\config.yaml
```

Run the locator workflow:

```powershell
& $python scripts\locators.py --config scripts\config.yaml --write_to locators
```

Optionally set `known_good` to a sample address, road, or place within any
individual locator's build block. Omit it or use `~` or an empty string to skip
the check. If a sample cannot be geocoded, the workflow warns and exits with
status 0 without replacing or publishing locators; check the sample for a typo.
A returned candidate is a sanity check, not proof that it is the intended location.

Check the configured field mappings against existing staged datasets without
building or publishing the real locators:

```powershell
& $python -m unittest discover -s tests -p test_locator_field_mapping.py
```

This runs the same trial build as the locator workflow, so it takes a few
minutes and needs ArcGIS Pro. Set `LOCATOR_CONFIG` to use a different
configuration file. The staged datasets must already exist. Trial data is written
to `locator_trial_*` folders in your temp directory and removed when the run
ends; folders stranded by a killed run are removed by the next run after an hour.

Build VTPKs locally without publishing or remote cleanup:

```powershell
& $python scripts\vectortilepackages.py --config scripts\config.yaml
```

Run the full VTPK workflow. These flags explicitly enable service publishing and
replacement, plus permanent cleanup of matching stale remote items:

```powershell
& $python scripts\vectortilepackages.py --config scripts\config.yaml --publish --cleanup
```

Preview remote cleanup candidates without building or changing items:

```powershell
& $python scripts\vectortilepackages.py --config scripts\config.yaml --plan-remote
```

Run locators and the full VTPK workflow concurrently, then check both exit codes:

```powershell
$repo = (Get-Location).Path
$locator = Start-Process -FilePath $python `
   -ArgumentList "scripts\locators.py --config scripts\config.yaml --write_to locators" `
   -WorkingDirectory $repo -PassThru
$vtpk = Start-Process -FilePath $python `
   -ArgumentList "scripts\vectortilepackages.py --config scripts\config.yaml --publish --cleanup" `
   -WorkingDirectory $repo -PassThru

$locator.WaitForExit()
$vtpk.WaitForExit()
if ($locator.ExitCode -ne 0 -or $vtpk.ExitCode -ne 0) {
   throw "One or both workflows failed (locators=$($locator.ExitCode), VTPK=$($vtpk.ExitCode))."
}
```

### Scheduled Execution (Windows Task Scheduler)

Create an automated daily rebuild:

```powershell
# Create trigger for 2:00 AM daily
$trigger = New-ScheduledTaskTrigger -Daily -At "02:00"

# Create action to run the full VTPK workflow
$python = "C:\Program Files\ArcGIS\Pro\bin\Python\envs\arcgispro-py3\python.exe"
$repo = (Resolve-Path .).Path
$action = New-ScheduledTaskAction `
	-Execute $python `
   -Argument "scripts\vectortilepackages.py --config scripts\config.yaml --publish --cleanup" `
   -WorkingDirectory $repo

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
1. Re-run setup with the ArcGIS Pro interpreter: `& $python scripts\setup.py --config scripts\config.yaml`
2. Verify credentials haven't expired in AGOL/Portal
3. Check network connectivity
4. Ensure the ArcGIS profile file (`%USERPROFILE%\.arcgisprofile`) is accessible to your Windows account

### replaceService Returns Error Code 0

**Error**: `replaceService returned error: code=0`

**Cause**: Transient AGOL server-side failure (common even when service is fully ready)

**Solutions**:
- Service replacement makes up to 3 attempts total: the initial attempt plus 2 retries. If attempts fail, the script waits 15 seconds before attempt 2 and 30 seconds before attempt 3. That is 45 seconds of backoff if all attempts fail, excluding time spent waiting for ArcGIS responses.
- The separate 60-second pre-replacement pause is not part of the retry delay.
- After all attempts fail, wait 60+ seconds and re-run
- Check the status of the configured ArcGIS organization and try again later

### Service Not Ready After Publishing

**Warning**: A newly published service may not be fully initialized when first checked.

**Cause**: ArcGIS Online or Enterprise is still indexing or processing the published service

**Solutions**:
1. Wait a few minutes, then verify the service in the configured organization
2. If replacement fails, a temporary service item may remain in that organization
3. Delete the orphaned temporary item manually and re-run
4. Increase `max_wait_attempts` in `publish_vtpk()` function if timeouts continue

### VTPK File Not Found

**Error**: `Expected VTPK file not found under the configured project path`

**Causes**:
- `vtpks.shared.project` points to the wrong project file
- Map not found at specified index in ArcGIS Pro project
- Map contains invalid or missing layers

**Solutions**:
1. Verify `vtpks.shared.project` in `scripts\config.yaml` matches the actual project file
2. Verify each configured `mapindex` exists in your project and the map's layers are valid.
3. Verify all source layers are accessible.
4. Test with a local build using `& $python scripts\vectortilepackages.py --config scripts\config.yaml`; only add `--publish` or `--cleanup` when you intend live changes.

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
1. Verify the item name/title matches the cleanup pattern derived from its configured build name
2. Check whether the item ID is protected by a configured `replace_id`
3. Ensure logged-in user owns the items
4. Use `--plan-remote` to inspect candidates; remove an item manually only if authorized

## Operational Notes

- Run a local VTPK build first to verify the project, map indices, and data sources.
- `--publish` can create or replace hosted services using `replace_id` values from the config.
- `--cleanup` performs permanent remote deletion; use `--plan-remote` to review matches first.
- Runtime depends on data volume, network throughput, and ArcGIS service availability; no fixed duration is guaranteed.
- Locator services publish to the configured Enterprise Portal. VTPKs publish to the organization selected by `vtpks.shared.profile`.

## Credentials and Safety

- Credentials are entered interactively and saved in the local ArcGIS profile store; do not put passwords or tokens in YAML or commit local config files.
- Keep deployment-specific URLs, item IDs, local/network paths, and operational data references in the ignored `scripts/config.yaml`.
- `--publish` can create or replace hosted services. `--cleanup` permanently deletes matching items owned by the authenticated user. Review `--plan-remote` output and configured `replace_id` values before enabling these operations.
- Test builds and service changes in an authorized non-production environment before using them for operational workflows.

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

## Public Use and Data

This is a public release of the repository's original automation code, not a
release of the datasets or services used by its original deployment. The
Unlicense permits copying, modification, redistribution, publication, and use
of that code for commercial or noncommercial purposes.

This repository and its license grant no rights to, or access to, any of the following:

- Dispatch, 911, address, infrastructure, or other operational datasets
- ArcGIS Pro project files or other materials not included in this repository
- ArcGIS Online or Enterprise accounts, credentials, hosted services, or items
- Esri software or third-party packages, which remain subject to their own licenses and terms

Users must obtain their own software licenses, service access, and data rights,
and comply with applicable privacy, security, contractual, and organizational
requirements. The scripts are provided as examples and are not certified for
emergency response or other life-safety use. Independently review, test, and
authorize any deployment; do not rely on this software as the sole basis for
operational decisions.

## License

Original code in this repository is dedicated to the public domain under the
[Unlicense](LICENSE). Read the full [LICENSE](LICENSE), including its warranty
disclaimer. Its grant applies only to original code in this repository and
does not extend to the third-party software, data, services, or materials
excluded above.

---

**Version**: 2.4.0
**Last Updated**: December 30, 2026
**Maintained By**: Shelby County 911 GIS/IT
**Project**: https://github.com/ShelbyCounty911/DispatchMapping
