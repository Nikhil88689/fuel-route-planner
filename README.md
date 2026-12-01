# ⛽ Fuel Route Planner API

A Django 6.1 REST API that takes a start and finish anywhere in the USA and returns:

- the **driving route** (GeoJSON, encoded polyline and a shareable interactive map),
- the **most cost-effective fuel stops** for a vehicle with a **500-mile range**, and
- the **total money spent on fuel** at **10 MPG**,

using **one** call to a free routing API per trip (zero for repeated trips).

**Video walkthrough (Loom):** https://www.loom.com/share/b51a21ee1df4462485d3c23915e1c8ab

**Live demo:** https://fuel-route-planner-psi.vercel.app · [Swagger docs](https://fuel-route-planner-psi.vercel.app/api/docs/) · [Try NYC → LA](https://fuel-route-planner-psi.vercel.app/api/v1/route-plan/?start=New%20York,%20NY&finish=Los%20Angeles,%20CA)

![Map of a New York → Los Angeles plan](docs/screenshot.png)

| | |
|---|---|
| **External API calls** | **1** per new trip (OSRM route). Geocoding and fuel stations are resolved offline. Repeated trips use **0**. |
| **Speed** | ~150–250 ms of server-side work per new trip, plus the routing API's own latency. Cached trips return in < 10 ms. |
| **Optimisation** | Fuel purchase plan proven optimal (greedy) and checked against a brute-force solver on 1,600 random cases. A default *balanced* mode also avoids pointless micro-stops. |
| **Map** | Interactive Leaflet map per trip, GeoJSON endpoint, encoded polyline, and a Postman *Visualize* tab. |
| **Quality** | 43 tests, Ruff lint, GitHub Actions CI, Docker, OpenAPI/Swagger docs. |

---

## Quick start

```bash
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python manage.py migrate
python manage.py load_fuel_stations  # imports the CSV in ~2 s, fully offline
python manage.py runserver
```

| URL | What |
|---|---|
| http://127.0.0.1:8000/ | Interactive planner and map UI |
| http://127.0.0.1:8000/api/docs/ | Swagger UI (OpenAPI 3) |
| http://127.0.0.1:8000/api/v1/route-plan/?start=New%20York,%20NY&finish=Los%20Angeles,%20CA | The API, from a browser |

**Docker:** `docker compose up --build`. It runs migrations and loads the stations on first start.

**Vercel:** `vercel --prod` deploys as-is ([`vercel.json`](vercel.json)). Serverless instances have only an ephemeral `/tmp`, so each instance creates its SQLite database and imports the stations offline when it starts (about 3 s, `AUTO_BOOTSTRAP_DATABASE`). Trip links carry their parameters, so an instance that never saw a trip rebuilds it.

**Postman:** import [`postman/Fuel-Route-Planner.postman_collection.json`](postman/Fuel-Route-Planner.postman_collection.json). Every plan request draws the route and stops in the **Visualize** tab.

---

## API

### `POST /api/v1/route-plan/` (or `GET` with the same fields as query parameters)

```bash
curl -X POST http://127.0.0.1:8000/api/v1/route-plan/ \
     -H "Content-Type: application/json" \
     -d '{"start": "New York, NY", "finish": "Los Angeles, CA"}'
```

| Field | Type | Default | Description |
|---|---|---|---|
| `start` | string | required | `"City, ST"`, `"City State"`, ZIP code, street address, or `"lat,lon"` |
| `finish` | string | required | Same formats as `start` |
| `start_fuel_percent` | 0–100 | `100` | Tank level at departure. That fuel is already paid for. |
| `corridor_miles` | 1–50 | `10` | Maximum distance from the route for a station to count as on-route |
| `strategy` | `balanced` \| `cheapest` | `balanced` | `cheapest` = absolute minimum dollars. `balanced` = minimum of dollars + $15 per stop, so it skips stopping twice in 10 miles to save $0.40. |

**Response** (real output, trimmed):

```jsonc
{
  "trip_id": "6b7b0a7c-e44c-4714-a213-75e925c480a1",
  "start":  { "query": "New York, NY", "name": "New York, NY", "latitude": 40.66271, "longitude": -73.93868, "source": "gazetteer" },
  "finish": { "query": "Los Angeles, CA", "name": "Los Angeles, CA", "latitude": 34.01939, "longitude": -118.41083, "source": "gazetteer" },
  "route": {
    "distance_miles": 2810.5, "duration_hours": 50.31, "duration_text": "50 h 18 min", "provider": "OSRM",
    "polyline": "k_ewF~chbMp@rXoFWc@hQ`FtgBo}C`qB...",                 // Google encoded polyline
    "geometry": { "type": "LineString", "coordinates": [[-73.93872, 40.6631], ...] }  // GeoJSON
  },
  "vehicle": { "max_range_miles": 500.0, "miles_per_gallon": 10.0, "tank_capacity_gallons": 50.0, "starting_fuel_gallons": 50.0 },
  "fuel_summary": {
    "total_fuel_cost": 705.66,          // ← total money spent on fuel
    "currency": "USD",
    "strategy": "balanced",
    "number_of_stops": 6,
    "total_gallons_purchased": 231.05,
    "total_gallons_consumed": 281.05,
    "average_price_paid": 3.054,
    "stations_considered": 459,
    "corridor_price_min": 2.799, "corridor_price_avg": 3.49, "corridor_price_max": 4.299,
    "cheapest_possible_cost": 698.63,   // the 'cheapest' plan: 15 stops for $7 less
    "cheapest_possible_stops": 15,
    "price_unaware_cost": 766.58,       // refuelling wherever the tank runs low
    "estimated_savings": 60.92
  },
  "fuel_stops": [
    {
      "stop_number": 1,
      "station": { "opis_id": 72445, "name": "SHEETZ #639", "address": "I-80 Exit 223", "city": "Youngstown", "state": "OH",
                   "latitude": 41.09909, "longitude": -80.6459 },
      "price_per_gallon": 3.059, "route_mile": 396.1, "distance_from_route_miles": 3.8,
      "gallons_purchased": 35.71, "cost": 109.22, "fuel_on_arrival_gallons": 10.39, "fuel_on_departure_gallons": 46.09
    }
    // ...
  ],
  "map": {
    "html_url": "http://127.0.0.1:8000/trips/6b7b0a7c-.../map/",
    "geojson_url": "http://127.0.0.1:8000/api/v1/trips/6b7b0a7c-.../geojson/"
  },
  "assumptions": ["Vehicle range is 500 miles at 10 MPG (50 gallon tank).", "..."],
  "meta": {
    "cached": false,
    "external_api_calls": 1,
    "external_calls": [{ "service": "osrm", "elapsed_ms": 1389.0 }],
    "compute_time_ms": 1551.9
  }
}
```

The `X-External-API-Calls` and `Server-Timing` response headers expose the same numbers.

### Other endpoints

| Method | Path | Description |
|---|---|---|
| `GET` | `/api/v1/trips/{id}/` | Fetch a stored plan (no recomputation) |
| `GET` | `/api/v1/trips/{id}/geojson/?corridor=1` | Route, endpoints and stops as a GeoJSON `FeatureCollection` (opens in geojson.io). `corridor=1` adds every station considered. |
| `GET` | `/trips/{id}/map/` | Interactive map page |
| `GET` | `/api/v1/health/` | Health and number of indexed stations |
| `GET` | `/api/docs/` · `/api/schema/` | Swagger UI · OpenAPI schema |

### Errors

All errors share one envelope: `{"error": {"code": "...", "message": "...", "details": {...}}}`

| Status | `code` | When |
|---|---|---|
| 400 | `invalid_request` | Missing or invalid fields |
| 422 | `location_not_found` | The input could not be geocoded |
| 422 | `location_outside_usa` | The input resolves outside the USA (for example `Toronto, ON`) |
| 422 | `route_not_found` | No drivable route (for example to Hawaii) |
| 422 | `fuel_plan_infeasible` | A gap between stations is longer than the vehicle's range. The response says where. |
| 429 | `throttled` | Rate limit (120 requests/min per client) |
| 503 | `upstream_unavailable` | The routing or geocoding provider is down |

---

## How it works

```mermaid
flowchart LR
    A[start / finish] --> B{Geocode<br/>offline first}
    B -->|City, ST · ZIP · lat,lon| C[(US Census gazetteer<br/>45k places · 34k ZIPs)]
    B -->|street address| N[Nominatim<br/>fallback, cached]
    C --> R[OSRM route<br/>1 HTTP call, cached]
    N --> R
    R --> D[Densify route<br/>0.5 mi vertices]
    D --> K[KD-tree match<br/>6,626 stations in memory]
    K --> O[Fuel optimiser<br/>greedy + DP]
    O --> P[(TripPlan<br/>stored, shareable)]
    P --> J[JSON · GeoJSON · Map]
```

### 1. Geocoding without API calls
The fuel price file has **no coordinates**, only city and state. Rather than geocoding about 4,000 cities through a rate-limited API, the project ships a compact gazetteer built from **US Census Bureau** public-domain files ([`build_gazetteer`](apps/geocoding/management/commands/build_gazetteer.py)). It handles naming quirks such as *St./Saint*, *Mc Calla/McCalla*, *Oklahoma City city*, and *Nashville-Davidson (balance)*. It resolves **97%** of station cities. The remaining 144 unincorporated places (for example Breezewood, PA) were resolved once through Nominatim into the committed [`station_city_overrides.csv`](data/station_city_overrides.csv) ([`geocode_station_cities`](apps/stations/management/commands/geocode_station_cities.py)). Result: **100% of US stations geocoded, offline**.

The same gazetteer resolves user input such as `"Dallas, TX"`, `"chicago il"`, `"90210"` or `"39.74,-104.99"` in microseconds. Nominatim is used only for free-form addresses, its results are cached, and non-US results are rejected (so `Toronto, ON` fails instead of matching some "Toronto Ct" in Indiana).

### 2. Routing in one call
[`OSRMRoutingClient`](apps/planner/services/routing.py) calls the free, key-less public **OSRM** API once with `overview=full&geometries=polyline6`. That single response contains distance, duration and full-resolution geometry, about 5× smaller than GeoJSON. Routes are cached by coordinates, and whole plans are stored and reused, so repeating a trip, or re-planning it with a different strategy or tank level, needs **no** external call.

### 3. Matching stations to the route
All stations live in an in-memory numpy array and KD-tree ([`StationIndex`](apps/stations/index.py)), loaded once per process. The route is densified to vertices every 0.5 mi, projected onto the unit sphere, and queried once. Each station within the corridor gets its **route mile** (where along the trip it is) and its **offset** from the road. Matching about 450 stations along a 2,800-mile route takes about 50 ms with no database or API calls.

### 4. Choosing the fuel stops
[`fuel_optimizer.py`](apps/planner/services/fuel_optimizer.py) has no Django dependency.

- **`cheapest`**: the classic greedy algorithm for the gas-station problem, proven optimal (Khuller, Malekian & Mestre, *To fill or not to fill*). At each station it looks one tank ahead. If a cheaper station is reachable, it buys just enough to get there. Otherwise, if the destination is reachable, it buys just enough to finish. Otherwise it fills up and drives to the cheapest station in range. It runs in about 1 ms.
- **`balanced`** (default): the cheapest plan can contain micro-stops (buy 1 gallon, drive 11 miles, buy again for $0.006/gal less). A dynamic program over *reach* (the route mile the tank lasts until) minimises `fuel $ + $15 × stops`. Using absolute reach means rounding never accumulates along the route, and each station is one vectorised numpy prefix-minimum pass (~13 ms coast to coast). The exact greedy then sets the gallons bought at the chosen stations. **New York → Los Angeles: 6 stops instead of 15, for $7.03 (1%) more.**
- **Verification**: both optimisers are checked against an exhaustive brute-force solver on 1,600 random instances, and the optimal plan is checked never to cost more than the price-unaware baseline.

---

## Data pipeline

| Step | Count |
|---|---|
| Rows in `fuel-prices-for-be-assessment.csv` | 8,151 |
| Canadian rows skipped (ON, AB, BC, …) | 620 |
| Duplicate rows merged (same OPIS ID and address, different price rows; lowest price kept) | 905 |
| **US fuel stations** | **6,626** |
| Geocoded by Census gazetteer / curated overrides / unresolved | 6,423 / 203 / **0** |

```bash
python manage.py load_fuel_stations             # (re)import, about 2 s, offline
python manage.py build_gazetteer                # rebuild data/us_*.csv.gz from census.gov (optional)
python manage.py geocode_station_cities         # resolve new unknown cities into overrides (optional)
```

## Performance (measured on the live public OSRM server)

| Trip | Distance | External calls | Total response | OSRM | Our processing |
|---|---|---|---|---|---|
| New York, NY → Los Angeles, CA | 2,810 mi | 1 | 751 ms | 582 ms | 162 ms |
| Seattle, WA → Miami, FL | 3,303 mi | 1 | 598 ms | 396 ms | 196 ms |
| Denver, CO → Atlanta, GA | 1,394 mi | 1 | 466 ms | 390 ms | 71 ms |
| Chicago, IL → Houston, TX | 1,083 mi | 1 | 263 ms | 198 ms | 59 ms |
| Any repeated trip | n/a | **0** | **8 ms** | n/a | 4 ms |

The public OSRM server's latency varies (0.2–1.5 s) and is most of the total. Pointing `OSRM_BASE_URL` at a self-hosted OSRM keeps a new coast-to-coast trip around 250 ms. The gazetteer and station index are preloaded when the server process starts ([`warmup.py`](apps/core/warmup.py)), so the first request is as fast as the rest.

## Design decisions and trade-offs

- **Starting fuel.** The vehicle departs with a full tank by default (the standard formulation), so `total_fuel_cost` is the money spent at the recommended stops, and a 300-mile trip costs $0. `start_fuel_percent` changes this.
- **City-level station coordinates.** The price file has no coordinates, so each station sits at its city's centroid. The 10-mile corridor allows for that, and every response states it in `assumptions`.
- **No PostGIS.** With about 6.6k points, an in-memory KD-tree is faster than a spatial SQL query and needs no infrastructure. SQLite stores stations and plans. Any Django database works.
- **Free providers.** The public OSRM and Nominatim servers are rate-limited demo services, so the client keeps one pooled HTTP session, retries with back-off, uses timeouts, maps errors to clear 4xx/5xx responses, and caches aggressively. Both base URLs are configurable.
- **Plans are persisted.** Every result gets a UUID, a shareable map URL and a GeoJSON URL, and identical requests within 6 h are answered from the database.

## Testing

```bash
python manage.py test tests    # 43 tests, < 1 s, fully offline (HTTP is mocked)
ruff check . && ruff format --check .
```

Coverage: optimiser correctness (including brute-force optimality), geometry utilities (polyline against Google's reference example, densify, simplify), geocoding parsing and fallbacks, CSV import (dedupe, filtering, overrides), and end-to-end API behaviour: single external call, caching, validation, outside-USA input, no route, upstream failure, infeasible plan, GeoJSON, map page, and OpenAPI schema.

## Configuration

All settings are optional environment variables (see [`.env.example`](.env.example)):

| Variable | Default | |
|---|---|---|
| `VEHICLE_MAX_RANGE_MILES` | `500` | Vehicle range |
| `VEHICLE_MILES_PER_GALLON` | `10` | Fuel efficiency |
| `FUEL_STOP_OVERHEAD_USD` | `15` | Per-stop overhead for the `balanced` strategy |
| `DEFAULT_CORRIDOR_MILES` | `10` | Default corridor width |
| `OSRM_BASE_URL` | `https://router.project-osrm.org` | Routing provider |
| `NOMINATIM_BASE_URL` | `https://nominatim.openstreetmap.org` | Address geocoder (fallback only) |
| `CACHE_URL` | in-process memory | e.g. `redis://…` to share the cache across workers |
| `DJANGO_DEBUG`, `DJANGO_SECRET_KEY`, `DJANGO_ALLOWED_HOSTS`, `DJANGO_SECURE_SSL` | dev defaults | Deployment |

## Project structure

```
config/                 settings, urls, wsgi/asgi
apps/
  core/                 geometry (numpy), HTTP client with call tracking, error envelope, timing middleware
  geocoding/            offline Census gazetteer, Nominatim fallback, input parsing
  stations/             FuelStation model, CSV importer, in-memory KD-tree index, management commands
  planner/              TripPlan model, routing client, fuel optimiser, planner use case, API, map template
data/                   fuel price CSV, gazetteer (gz), station city overrides
tests/                  43 tests
postman/                Postman collection with map visualizer
```
