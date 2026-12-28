import json
import os
from pathlib import Path
from datetime import datetime

import folium
import pandas as pd
import geopandas as gpd

from shapely.geometry import box, mapping
from geopy.geocoders import Nominatim
from pystac_client import Client
from dotenv import load_dotenv
from google import genai


STAC_URL = "https://earth-search.aws.element84.com/v1"
COLLECTION = "sentinel-2-l2a"


def resolve_aoi(place_name=None, geojson_path=None, output_path="data/aoi.geojson"):
    """
    Resolve a study area from either:
    1. A user-supplied GeoJSON polygon
    2. A place name, using its geocoded bounding box
    """

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    if geojson_path:
        gdf = gpd.read_file(geojson_path)

        if gdf.empty:
            raise ValueError("The supplied GeoJSON contains no features.")

        if gdf.crs is None:
            raise ValueError(
                "The GeoJSON has no CRS. Define its CRS before using it."
            )

        gdf = gdf.to_crs("EPSG:4326")
        geometry = gdf.geometry.union_all()

    elif place_name:
        geolocator = Nominatim(
            user_agent="GeospatialFlow_Sentinel2_Discovery"
        )

        location = geolocator.geocode(
            place_name,
            exactly_one=True,
            addressdetails=True
        )

        if location is None:
            raise ValueError(
                f"Could not find the location: {place_name}"
            )

        # Nominatim bounding box order:
        # south, north, west, east
        south, north, west, east = map(
            float, location.raw["boundingbox"]
        )

        geometry = box(west, south, east, north)

    else:
        raise ValueError(
            "Provide either a place name or a GeoJSON path."
        )

    if geometry.is_empty or not geometry.is_valid:
        raise ValueError("AOI geometry is empty or invalid.")

    aoi_gdf = gpd.GeoDataFrame(
        {"name": ["study_area"]},
        geometry=[geometry],
        crs="EPSG:4326"
    )

    aoi_gdf.to_file(output_path, driver="GeoJSON")

    print(f"AOI saved to: {output_path}")
    print(f"AOI bounds: {geometry.bounds}")

    return geometry


def extract_json(text):
    """Extract JSON from a Gemini response."""

    text = text.strip()

    if text.startswith("```"):
        text = text.replace("```json", "")
        text = text.replace("```", "")

    start = text.find("{")
    end = text.rfind("}")

    if start == -1 or end == -1:
        raise ValueError("Gemini did not return valid JSON.")

    return json.loads(text[start:end + 1])



def make_search_plan(request):

    load_dotenv()

    api_key = os.getenv("GEMINI_API_KEY")
    model = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")

    if not api_key:
        raise ValueError("Gemini API key not found. Check your .env file.")

    client = genai.Client(api_key=api_key)

    prompt = f"""
    You are a satellite data search assistant.

    Extract these parameters from the user's request:

    - start_date: YYYY-MM-DD
    - end_date: YYYY-MM-DD
    - cloud_cover: maximum scene cloud cover percentage
    - max_items: maximum number of satellite scenes

    Return only valid JSON with all four parameters.

    User request:
    {request}

    Required JSON structure:
    {{
        "start_date": "YYYY-MM-DD",
        "end_date": "YYYY-MM-DD",
        "cloud_cover": 30,
        "max_items": 20
    }}
    """

    response = client.models.generate_content(
        model=model,
        contents=prompt
    )

    plan = extract_json(response.text)

    plan["start_date"] = str(plan["start_date"])
    plan["end_date"] = str(plan["end_date"])
    plan["cloud_cover"] = float(plan["cloud_cover"])
    plan["max_items"] = int(plan["max_items"])

    if datetime.fromisoformat(plan["start_date"]) > datetime.fromisoformat(plan["end_date"]):
        raise ValueError("Start date must not be after end date.")

    if not 0 <= plan["cloud_cover"] <= 100:
        raise ValueError("Cloud cover must be between 0 and 100.")

    if plan["max_items"] < 1:
        raise ValueError("Maximum scenes must be at least 1.")

    return plan


def search_scenes(geometry, plan):

    catalog = Client.open(STAC_URL)

    search = catalog.search(
        collections=[COLLECTION],
        intersects=mapping(geometry),
        datetime=(
            f"{plan['start_date']}/{plan['end_date']}"
        ),
        query={
            "eo:cloud_cover": {
                "lte": plan["cloud_cover"]
            }
        },
        max_items=plan["max_items"]
    )

    items = list(search.items())

    items.sort(
        key=lambda item: (
            item.datetime.timestamp()
            if item.datetime else 0
        ),
        reverse=True
    )

    return items


def write_inventory(items, output_path):

    records = []

    for item in items:

        assets = item.assets

        records.append({
            "item_id": item.id,
            "datetime": (
                item.datetime.isoformat()
                if item.datetime else None
            ),
            "cloud_cover": item.properties.get(
                "eo:cloud_cover"
            ),
            "platform": item.properties.get("platform"),
            "instrument": item.properties.get(
                "instruments"
            ),
            "mgrs_tile": item.properties.get(
                "s2:mgrs_tile"
            ),
            "bbox": item.bbox,
            "blue_asset": (
                assets["blue"].href if "blue" in assets else None
            ),
            "green_asset": (
                assets["green"].href if "green" in assets else None
            ),
            "red_asset": (
                assets["red"].href if "red" in assets else None
            ),
            "nir_asset": (
                assets["nir"].href if "nir" in assets else None
            )
        })

    df = pd.DataFrame(records)

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    df.to_csv(output_path, index=False)

    return df


def make_footprint_map(geometry, items, output_path):

    center = [
        geometry.centroid.y,
        geometry.centroid.x
    ]

    m = folium.Map(
        location=center,
        zoom_start=10,
        tiles=None
    )

# Satellite imagery basemap
    folium.TileLayer(
        tiles=(
            "https://server.arcgisonline.com/ArcGIS/rest/services/"
            "World_Imagery/MapServer/tile/{z}/{y}/{x}"
        ),
        attr="Esri, Maxar, Earthstar Geographics, and the GIS User Community",
        name="Esri Satellite Imagery",
        overlay=False,
        control=True
    ).add_to(m)

    for item in items:

        if item.geometry is None:
            continue

        folium.GeoJson(
            item.geometry,
            name=item.id,
            tooltip=(
                f"{item.id}<br>"
                f"Cloud: {item.properties.get('eo:cloud_cover')}%"
            ),
            style_function=lambda feature: {
                "color": "blue",
                "weight": 1,
                "fillOpacity": 0.08
            }
        ).add_to(m)

    folium.LayerControl().add_to(m)

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    m.save(str(output_path))

    return m


def run_discovery(
    request,
    place_name=None,
    geojson_path=None,
    outputs_dir="outputs"
):

    outputs_dir = Path(outputs_dir)
    outputs_dir.mkdir(parents=True, exist_ok=True)

    geometry = resolve_aoi(
        place_name=place_name,
        geojson_path=geojson_path,
        output_path=outputs_dir / "aoi.geojson"
    )

    plan = make_search_plan(request)

    print("\nAI search plan:")
    print(json.dumps(plan, indent=4))

    items = search_scenes(geometry, plan)

    print(f"\nNumber of Sentinel-2 scenes found: {len(items)}")

    with open(
        outputs_dir / "search_plan.json",
        "w",
        encoding="utf-8"
    ) as file:
        json.dump(plan, file, indent=4)

    df = write_inventory(
        items,
        outputs_dir / "scene_inventory.csv"
    )

    footprint_map = make_footprint_map(
        geometry,
        items,
        outputs_dir / "scene_footprints.html"
    )

    return geometry, plan, items, df, footprint_map