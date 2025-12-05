# Radius Updates

Python tool that automates the basemap and locator update process for RapidDeploy's Radius call plotting application.

---

## General Requirements
- ArcGIS Pro python environment (standard or advanced licensing)
  - Only need the default environment
- ArcGIS Enterprise
  - For hosting locators
  - For hosting vector tile packages (ArcGIS Online could be used alternatively)
- ArcGIS Pro project with fully formatted map that is ready for vector tile package creation
- Access to hosted or local source layers:
  - Address Points (for address locators)
  - Road Centerlines (for address locators)
  - Distance Markers (for POI locators)
