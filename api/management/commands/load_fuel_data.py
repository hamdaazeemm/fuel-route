# import csv
# import time
# import os
# from django.core.management.base import BaseCommand
# from geopy.geocoders import Nominatim
# from geopy.exc import GeocoderTimedOut, GeocoderServiceError
# from api.models import FuelStation

# CANADIAN_PROVINCES = {'AB', 'BC', 'MB', 'NB', 'NS', 'ON', 'QC', 'SK', 'YT', 'NT', 'NU', 'PE'}

# class Command(BaseCommand):
#     help = 'Load fuel station data from CSV file'

#     def add_arguments(self, parser):
#         parser.add_argument('csv_file', type=str, help='Path to the fuel prices CSV file')
#         parser.add_argument('--skip-geocoding', action='store_true', help='Skip geocoding and load data without coordinates')

#     def handle(self, *args, **options):
#         csv_file = options['csv_file']
#         skip_geocoding = options['skip_geocoding']

#         if not os.path.exists(csv_file):
#             self.stderr.write(f'File not found: {csv_file}')
#             return

#         self.stdout.write('Reading CSV file...')
#         stations = self.read_and_deduplicate(csv_file)
#         self.stdout.write(f'Found {len(stations)} unique US stations after deduplication')

#         if not skip_geocoding:
#             self.stdout.write('Geocoding stations (this will take a while)...')
#             stations = self.geocode_stations(stations)

#         self.stdout.write('Saving to database...')
#         self.save_stations(stations)
#         self.stdout.write(self.style.SUCCESS('Done!'))

#     def read_and_deduplicate(self, csv_file):
#         seen = {}
#         with open(csv_file, newline='', encoding='utf-8') as f:
#             reader = csv.DictReader(f)
#             for row in reader:
#                 state = row['State'].strip()

#                 # Skip Canadian provinces
#                 if state in CANADIAN_PROVINCES:
#                     continue

#                 opis_id = row['OPIS Truckstop ID'].strip()
#                 price = float(row['Retail Price'])

#                 # Keep only the cheapest price per station
#                 if opis_id not in seen or price < seen[opis_id]['price']:
#                     seen[opis_id] = {
#                         'opis_id': opis_id,
#                         'name': row['Truckstop Name'].strip(),
#                         'address': row['Address'].strip(),
#                         'city': row['City'].strip(),
#                         'state': state,
#                         'price': price,
#                         'latitude': None,
#                         'longitude': None,
#                     }
#         return list(seen.values())

#     def geocode_stations(self, stations):
#         geolocator = Nominatim(user_agent="fuel_route_app_v1")
#         city_cache = {}
#         geocoded = 0
#         failed = 0

#         for i, station in enumerate(stations):
#             city_key = f"{station['city']}, {station['state']}"

#             if city_key in city_cache:
#                 station['latitude'] = city_cache[city_key][0]
#                 station['longitude'] = city_cache[city_key][1]
#                 continue

#             try:
#                 query = f"{station['city']}, {station['state']}, USA"
#                 location = self.geocode_with_retry(geolocator, query)

#                 if location:
#                     station['latitude'] = location.latitude
#                     station['longitude'] = location.longitude
#                     city_cache[city_key] = (location.latitude, location.longitude)
#                     geocoded += 1
#                 else:
#                     failed += 1

#                 # Nominatim rate limit: 1 request per second
#                 time.sleep(1)

#             except Exception as e:
#                 failed += 1
#                 self.stderr.write(f'Error geocoding {city_key}: {e}')

#             if (i + 1) % 100 == 0:
#                 self.stdout.write(f'Progress: {i + 1}/{len(stations)} | Geocoded: {geocoded} | Failed: {failed}')

#         self.stdout.write(f'Geocoding complete. Success: {geocoded}, Failed: {failed}')
#         return stations

#     def geocode_with_retry(self, geolocator, query, retries=3):
#         for attempt in range(retries):
#             try:
#                 return geolocator.geocode(query, timeout=10)
#             except GeocoderTimedOut:
#                 if attempt < retries - 1:
#                     time.sleep(2)
#             except GeocoderServiceError as e:
#                 self.stderr.write(f'Geocoder service error: {e}')
#                 break
#         return None

#     def save_stations(self, stations):
#         FuelStation.objects.all().delete()
#         batch = []
#         for s in stations:
#             batch.append(FuelStation(
#                 opis_id=s['opis_id'],
#                 name=s['name'],
#                 address=s['address'],
#                 city=s['city'],
#                 state=s['state'],
#                 price_per_gallon=s['price'],
#                 latitude=s['latitude'],
#                 longitude=s['longitude'],
#             ))

#         FuelStation.objects.bulk_create(batch, batch_size=500)
#         self.stdout.write(f'Saved {len(batch)} stations to database')


import csv
import os
import pgeocode
import pandas as pd
from django.core.management.base import BaseCommand
from api.models import FuelStation

CANADIAN_PROVINCES = {'AB', 'BC', 'MB', 'NB', 'NS', 'ON', 'QC', 'SK', 'YT', 'NT', 'NU', 'PE'}

US_STATE_ABBR = {
    'AL', 'AK', 'AZ', 'AR', 'CA', 'CO', 'CT', 'DE', 'FL', 'GA',
    'HI', 'ID', 'IL', 'IN', 'IA', 'KS', 'KY', 'LA', 'ME', 'MD',
    'MA', 'MI', 'MN', 'MS', 'MO', 'MT', 'NE', 'NV', 'NH', 'NJ',
    'NM', 'NY', 'NC', 'ND', 'OH', 'OK', 'OR', 'PA', 'RI', 'SC',
    'SD', 'TN', 'TX', 'UT', 'VT', 'VA', 'WA', 'WV', 'WI', 'WY', 'DC'
}


class Command(BaseCommand):
    help = 'Load fuel station data from CSV file'

    def add_arguments(self, parser):
        parser.add_argument('csv_file', type=str, help='Path to the fuel prices CSV file')

    def handle(self, *args, **options):
        csv_file = options['csv_file']

        if not os.path.exists(csv_file):
            self.stderr.write(f'File not found: {csv_file}')
            return

        self.stdout.write('Loading US city coordinates (offline)...')
        city_coords = self.build_city_coords()
        self.stdout.write(f'Loaded coordinates for {len(city_coords)} US city/state combos')

        self.stdout.write('Reading and deduplicating CSV...')
        stations = self.read_and_deduplicate(csv_file)
        self.stdout.write(f'Found {len(stations)} unique US stations')

        self.stdout.write('Assigning coordinates...')
        stations = self.assign_coordinates(stations, city_coords)

        self.stdout.write('Saving to database...')
        self.save_stations(stations)
        self.stdout.write(self.style.SUCCESS('All done!'))

    def build_city_coords(self):
        """Build a city+state -> (lat, lng) lookup using pgeocode offline data."""
        nomi = pgeocode.Nominatim('us')
        # Get all US postal codes data
        df = nomi._data
        city_coords = {}
        for _, row in df.iterrows():
            if pd.isna(row['latitude']) or pd.isna(row['longitude']):
                continue
            city = str(row.get('place_name', '') or '').strip().upper()
            state = str(row.get('state_code', '') or '').strip().upper()
            if city and state:
                key = f"{city}|{state}"
                if key not in city_coords:
                    city_coords[key] = (float(row['latitude']), float(row['longitude']))
        return city_coords

    def read_and_deduplicate(self, csv_file):
        seen = {}
        with open(csv_file, newline='', encoding='utf-8') as f:
            reader = csv.DictReader(f)
            for row in reader:
                state = row['State'].strip().upper()
                if state not in US_STATE_ABBR:
                    continue
                opis_id = row['OPIS Truckstop ID'].strip()
                price = float(row['Retail Price'])
                if opis_id not in seen or price < seen[opis_id]['price']:
                    seen[opis_id] = {
                        'opis_id': opis_id,
                        'name': row['Truckstop Name'].strip(),
                        'address': row['Address'].strip(),
                        'city': row['City'].strip(),
                        'state': state,
                        'price': price,
                        'latitude': None,
                        'longitude': None,
                    }
        return list(seen.values())

    def assign_coordinates(self, stations, city_coords):
        matched = 0
        failed = 0
        for station in stations:
            city_key = f"{station['city'].strip().upper()}|{station['state'].strip().upper()}"
            coords = city_coords.get(city_key)
            if coords:
                station['latitude'] = coords[0]
                station['longitude'] = coords[1]
                matched += 1
            else:
                failed += 1

        self.stdout.write(f'Coordinates matched: {matched}, failed: {failed}')
        return stations

    def save_stations(self, stations):
        FuelStation.objects.all().delete()
        batch = [
            FuelStation(
                opis_id=s['opis_id'],
                name=s['name'],
                address=s['address'],
                city=s['city'],
                state=s['state'],
                price_per_gallon=s['price'],
                latitude=s['latitude'],
                longitude=s['longitude'],
            )
            for s in stations
        ]
        FuelStation.objects.bulk_create(batch, batch_size=500)
        self.stdout.write(f'Saved {len(batch)} stations to database')