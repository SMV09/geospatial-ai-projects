## Satellite scene Discovery using GEOAI ##

Finding suitable Sentinel-2 satellite scenes for a specific Area of Interest (AOI), date range, and cloud-cover threshold can be challenging.

In this tutorial, we'll build an AI-assisted satellite scene discovery workflow using Python and Google Gemini.

We'll describe our satellite data requirements in natural language. Gemini extracts the search parameters, while Python searches the Sentinel-2 STAC catalogue to identify suitable scenes.

What we'll build:
Identifying the Area of Interest (AOI) using a location or GeoJSON file.
Use Gemini to extract search parameters from a natural-language request.
Search the Sentinel-2 L2A catalogue using STAC.
Filter scenes by date range and cloud cover.
Generate a CSV scene inventory.
Create an interactive map showing satellite scene footprints.
