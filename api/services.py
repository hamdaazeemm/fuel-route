import os
import math
import hashlib
import json
import logging
import requests
from django.core.cache import cache
from api.models import FuelStation

logger = logging.getLogger(__name__)

ORS_API_KEY = os.getenv('ORS_API_KEY')
ORS_BASE_URL = 'https://api.openrouteservice.org/v2/directions/driving-car'
VEHICLE_RANGE_MILES = 500
MPG = 10
STOP_WINDOW_START = 0.70  # start looking for fuel at 70% of range (350 miles)
STOP_WINDOW_END = 0.95    # must stop by 95% of range (475 miles)
ROUTE_BUFFER_MILES = 15   # stations within 15 miles of route


def haversine(lat1, lon1, lat2, lon2):
    """Distance in miles between two lat/lng points."""
    R = 3958.8
    lat1, lon1, lat2, lon2 = map(math.radians, [lat1, lon1, lat2, lon2])
    dlat = lat2 - lat1
    dlon = lon2 - lon1
    a = math.sin(dlat/2)**2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon/2)**2
    return R * 2 * math.asin(math.sqrt(a))


def get_cache_key(start, finish):
    # Accept either coordinate lists [lng, lat] or string identifiers.
    def norm(v):
        if isinstance(v, (list, tuple)) and len(v) >= 2:
            return f"{v[0]},{v[1]}"
        try:
            return str(v).lower().strip()
        except Exception:
            return json.dumps(v, sort_keys=True)

    raw = f"{norm(start)}|{norm(finish)}"
    return f"route_{hashlib.md5(raw.encode()).hexdigest()}"


def get_route(start, finish, vehicle_range_miles=None, mpg=None):
    """Main entry point. Returns route + fuel stops + cost.

    `vehicle_range_miles` and `mpg` override the module defaults when provided.
    """
    cache_key = get_cache_key(start, finish)
    cached = cache.get(cache_key)
    if cached:
        logger.debug('cache hit for %s', cache_key)
        return cached

    # Step 1: Get route from ORS (single API call)
    route_data = fetch_ors_route(start, finish)
    if 'error' in route_data:
        logger.warning('ORS returned an error: %s', route_data.get('error'))
        return route_data

    try:
        geometry = route_data['geometry']
        total_meters = route_data['summary']['distance']
    except Exception as e:
        logger.exception('Malformed ORS response: %s', e)
        return {'error': 'Malformed ORS response: missing geometry or summary.distance'}

    total_miles = total_meters / 1609.34
    coordinates = geometry.get('coordinates', [])  # list of [lng, lat]

    # Step 2: Sample ~60 points evenly along the route
    sampled = sample_route_points(coordinates, num_points=60)

    # Step 3: Get states the route passes through
    route_states = get_route_states(sampled)

    # Step 4: Filter stations by state then proximity to route
    candidates = get_candidate_stations(route_states, sampled)

    # Step 5: Assign mile markers to each candidate station
    candidates = assign_mile_markers(candidates, sampled, total_miles)

    # Determine effective vehicle params
    eff_range = float(vehicle_range_miles) if vehicle_range_miles else VEHICLE_RANGE_MILES
    eff_mpg = float(mpg) if mpg else MPG

    # Step 6: Greedy fuel stop selection
    fuel_stops = select_fuel_stops(candidates, total_miles, vehicle_range_miles=eff_range)

    # Step 7: Calculate total cost
    total_cost = calculate_cost(fuel_stops, total_miles, mpg=eff_mpg)

    result = {
        'route_geometry': geometry,
        'total_distance_miles': round(total_miles, 1),
        'fuel_stops': fuel_stops,
        'total_gallons': round(total_miles / eff_mpg, 2) if eff_mpg else 0,
        'total_fuel_cost': round(total_cost, 2),
    }

    cache.set(cache_key, result, timeout=60 * 60 * 24)
    return result


def fetch_ors_route(start, finish):
    """Single call to ORS to get route geometry and distance."""
    if not ORS_API_KEY:
        return {'error': 'ORS API key not configured. Set ORS_API_KEY environment variable.'}
    headers = {
        'Authorization': ORS_API_KEY,
        'Content-Type': 'application/json',
    }
    body = {
        'coordinates': [start, finish],  # [[lng, lat], [lng, lat]]
        'format': 'geojson',
        'units': 'm',
    }
    try:
        response = requests.post(ORS_BASE_URL, json=body, headers=headers, timeout=15)
        response.raise_for_status()
        try:
            data = response.json()
        except ValueError:
            return {'error': 'ORS returned non-JSON response'}

        # Helper: decode a Google encoded polyline string to list of (lat, lng)
        def decode_polyline(encoded, precision=5):
            coords = []
            index = 0
            lat = 0
            lng = 0
            shift = 0
            result = 0
            length = len(encoded)
            while index < length:
                shift = 0
                result = 0
                while True:
                    b = ord(encoded[index]) - 63
                    index += 1
                    result |= (b & 0x1f) << shift
                    shift += 5
                    if b < 0x20:
                        break
                dlat = ~(result >> 1) if (result & 1) else (result >> 1)
                lat += dlat

                shift = 0
                result = 0
                while True:
                    b = ord(encoded[index]) - 63
                    index += 1
                    result |= (b & 0x1f) << shift
                    shift += 5
                    if b < 0x20:
                        break
                dlng = ~(result >> 1) if (result & 1) else (result >> 1)
                lng += dlng

                coords.append((lat / (10 ** precision), lng / (10 ** precision)))
            return coords

        # Case A: GeoJSON features (format=geojson)
        if isinstance(data, dict) and 'features' in data and data['features']:
            feature = data['features'][0]
            return {
                'geometry': feature['geometry'],
                'summary': feature['properties']['summary'],
            }

        # Case B: OpenRouteService may return a 'routes' structure
        if isinstance(data, dict) and 'routes' in data and data['routes']:
            route = data['routes'][0]

            # Try to build geometry
            geometry = None
            if 'geometry' in route and route['geometry']:
                geom = route['geometry']
                # If geometry is a dict with coordinates
                if isinstance(geom, dict) and 'coordinates' in geom:
                    geometry = geom
                # If geometry is an encoded polyline string, decode it
                elif isinstance(geom, str):
                    try:
                        pts = decode_polyline(geom)
                        # decode_polyline returns (lat,lng) pairs; convert to [lng, lat]
                        coords = [[lng, lat] for lat, lng in pts]
                        geometry = {'type': 'LineString', 'coordinates': coords}
                    except Exception:
                        geometry = None

            # Fallback: some ORS responses embed geometry elsewhere or omit it
            if geometry is None:
                # Attempt to find geometry inside route['geometry'] keys of other forms
                if 'geometry' in route and isinstance(route['geometry'], dict):
                    geometry = route['geometry']

            summary = route.get('summary') or {}
            return {
                'geometry': geometry or {'type': 'LineString', 'coordinates': []},
                'summary': {'distance': summary.get('distance', 0)},
            }

        # ORS may return an error structure
        if isinstance(data, dict):
            if 'error' in data:
                return {'error': f"ORS error: {data.get('error')}"}
            if 'message' in data:
                return {'error': f"ORS message: {data.get('message')}"}

        return {'error': f"Unexpected ORS response: {json.dumps(data)[:500]}"}
    except requests.exceptions.RequestException as e:
        logger.exception('ORS request failed')
        return {'error': f'ORS API error: {str(e)}'}
    except (KeyError, IndexError) as e:
        logger.exception('Unexpected ORS response format')
        return {'error': f'Unexpected ORS response: {str(e)}'}
    except Exception as e:
        logger.exception('Unhandled exception while parsing ORS response')
        return {'error': 'Unhandled error while processing ORS response'}


def sample_route_points(coordinates, num_points=60):
    """Sample evenly spaced points from route coordinates."""
    if len(coordinates) <= num_points:
        return coordinates
    step = len(coordinates) / num_points
    return [coordinates[int(i * step)] for i in range(num_points)]


def get_route_states(sampled_points):
    """
    Get US states the route passes through using a bounding box approach.
    We use a simple lat/lng to state mapping for speed.
    """
    lats = [p[1] for p in sampled_points]
    lngs = [p[0] for p in sampled_points]

    min_lat, max_lat = min(lats), max(lats)
    min_lng, max_lng = min(lngs), max(lngs)

    # Add buffer to bounding box
    buffer = 1.0  # ~70 miles
    min_lat -= buffer
    max_lat += buffer
    min_lng -= buffer
    max_lng += buffer

    # Query stations within bounding box
    states = FuelStation.objects.filter(
        latitude__gte=min_lat,
        latitude__lte=max_lat,
        longitude__gte=min_lng,
        longitude__lte=max_lng,
    ).values_list('state', flat=True).distinct()

    return list(states)


def get_candidate_stations(route_states, sampled_points):
    """Filter stations by state and proximity to route."""
    stations = FuelStation.objects.filter(
        state__in=route_states,
        latitude__isnull=False,
        longitude__isnull=False,
    ).values('id', 'name', 'city', 'state', 'price_per_gallon', 'latitude', 'longitude')

    candidates = []
    for station in stations:
        min_dist = min(
            haversine(station['latitude'], station['longitude'], point[1], point[0])
            for point in sampled_points
        )
        if min_dist <= ROUTE_BUFFER_MILES:
            candidates.append({
                'name': station['name'],
                'city': station['city'],
                'state': station['state'],
                'price_per_gallon': float(station['price_per_gallon']),
                'latitude': station['latitude'],
                'longitude': station['longitude'],
                'distance_from_route': round(min_dist, 2),
            })

    return candidates


def assign_mile_markers(candidates, sampled_points, total_miles):
    """Assign a mile marker to each candidate based on closest route point."""
    num_points = len(sampled_points)
    for station in candidates:
        closest_idx = min(
            range(num_points),
            key=lambda i: haversine(
                station['latitude'], station['longitude'],
                sampled_points[i][1], sampled_points[i][0]
            )
        )
        station['mile_marker'] = round((closest_idx / num_points) * total_miles, 1)

    return sorted(candidates, key=lambda s: s['mile_marker'])


def select_fuel_stops(candidates, total_miles, vehicle_range_miles=VEHICLE_RANGE_MILES):
    """Greedy algorithm: pick cheapest station in each refuel window.

    Accepts `vehicle_range_miles` to support per-request ranges.
    """
    stops = []
    current_mile = 0
    remaining_range = float(vehicle_range_miles)

    while True:
        miles_to_destination = total_miles - current_mile

        # If we can reach the destination, we're done
        if miles_to_destination <= remaining_range:
            break

        # Define the window where we need to stop
        window_start = current_mile + (remaining_range * STOP_WINDOW_START)
        window_end = current_mile + (remaining_range * STOP_WINDOW_END)

        # Find all candidates in the window
        window_stations = [
            s for s in candidates
            if window_start <= s['mile_marker'] <= window_end
        ]

        if not window_stations:
            # Widen the window if nothing found
            window_stations = [
                s for s in candidates
                if current_mile < s['mile_marker'] <= current_mile + remaining_range - 20
            ]

        if not window_stations:
            break  # No stations found — route may be too remote

        # Pick the cheapest in the window
        best = min(window_stations, key=lambda s: s['price_per_gallon'])
        stops.append(best)

        # Advance position and reset range
        current_mile = best['mile_marker']
        remaining_range = float(vehicle_range_miles)

    return stops


def calculate_cost(fuel_stops, total_miles, mpg=MPG):
    """Calculate total fuel cost across all segments using `mpg`."""
    if not fuel_stops:
        return 0

    total_cost = 0
    prev_mile = 0

    for stop in fuel_stops:
        segment_miles = stop['mile_marker'] - prev_mile
        gallons = segment_miles / float(mpg)
        total_cost += gallons * stop['price_per_gallon']
        prev_mile = stop['mile_marker']

    # Final segment to destination
    final_miles = total_miles - prev_mile
    if fuel_stops:
        total_cost += (final_miles / float(mpg)) * fuel_stops[-1]['price_per_gallon']

    return total_cost