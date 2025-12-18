# Radius Updates

Python tool that automates the basemap and locator update process for all hosted call plotting applications that are provided by Shelby County 9-1-1.

![Internal use](https://img.shields.io/badge/Note-Internal%20use-red)

---

# General Requirements
- ArcGIS Pro python environment (standard or advanced licensing)
  - no additional packages required
- Access to ArcGIS Enterprise deployment AND ArcGIS Online organization
	- Users with publishing provileges required for both
		- Access to existing locator and vector tile services is required
	- ArcGIS Enterprise used to host locator services
	- ArcGIS Online used to host vector tile basemaps
- ArcGIS Pro project with fully formatted map that is ready for vector tile package creation
- Access to hosted or local source layers:
  - Address Points (for address locators)
  - Road Centerlines (for address locators)
  - Distance Markers (for POI locators)

## Setup Instructions
1. Clone or download this repository to a local machine with ArcGIS Pro installed.
2. Open ArcGIS Pro and connect to the ArcGIS Enterprise deployment and ArcGIS Online organization that host the services.
	- Ensure that the active portal is set to the ArcGIS Enterprise deployment (needed for locator publishing).
3. Verify that the ArcGIS Pro project file (.aprx) is properly configured with the desired basemap layout and symbology.
	- Ensure that all source layers are accessible and properly referenced in the project.
	- Create and save the project if not already done.
4. Open the `radius_updates.py` script in a Python IDE or text editor to review and modify any parameters as needed (e.g., service names, paths).
	- Set all paths and dependencies to match the local environment and requirements.
5. Run the script using the Python environment associated with ArcGIS Pro.
6. Monitor the output for any errors or prompts during execution.
7. Verify that the updated locator services and vector tile basemaps are published and accessible in both ArcGIS Enterprise and ArcGIS Online.
8. Test the call plotting applications to ensure they are functioning correctly with the updated services.