
import requests

def main():
    stations = [
        "WOODSHED OF BIG CABIN, Big Cabin, Oklahoma, USA",
        "KWIK TRIP #796, Tomah, Wisconsin, USA",
        "PILOT TRAVEL CENTER #1243, Gila Bend, Arizona, USA",
    ]

    for query in stations:
        print("\nSearching:", query)

        try:
            response = requests.get(
                "https://nominatim.openstreetmap.org/search",
                params={
                    "q": query,
                    "format": "jsonv2",
                    "limit": 5,
                    "countrycodes": "us",
                    "addressdetails": 1,
                },
                headers={
                    "User-Agent": "IndependentFuelRouteOptimizer/1.0 (development)"
                },
                timeout=20,
            )
            response.raise_for_status()

            results = response.json()
            if not results:
                print("No results found.")
                continue

            for result in results:
                print({
                    "name": result.get("name"),
                    "display_name": result.get("display_name"),
                    "latitude": result.get("lat"),
                    "longitude": result.get("lon"),
                    "type": result.get("type"),
                })

        except requests.RequestException as error:
            print(f"Geocoding request failed: {error}")
        except (TypeError, ValueError) as error:
            print(f"Geocoding response was invalid: {error}")


if __name__ == "__main__":
    main()
