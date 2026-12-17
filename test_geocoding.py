
import requests

def main():
    stations = [
        {
            "name": "WOODSHED OF BIG CABIN",
            "city": "Big Cabin",
            "state": "Oklahoma",
        },
        {
            "name": "KWIK TRIP #796",
            "city": "Tomah",
            "state": "Wisconsin",
        },
        {
            "name": "PILOT TRAVEL CENTER #1243",
            "city": "Gila Bend",
            "state": "Arizona",
        },
    ]

    for station in stations:
        query = (
            f'{station["name"]}, '
            f'{station["city"]}, '
            f'{station["state"]}, USA'
        )

        print("\nSearching:", query)

        try:
            response = requests.get(
                "https://photon.komoot.io/api/",
                params={"q": query, "limit": 10, "lang": "en"},
                headers={"User-Agent": "FuelRouteOptimizer/1.0"},
                timeout=20,
            )
            response.raise_for_status()

            results = response.json().get("features", [])
            matches = []

            for result in results:
                properties = result["properties"]
                coordinates = result["geometry"]["coordinates"]

                result_state = (properties.get("state") or "").lower()
                result_name = (properties.get("name") or "").lower()

                if (
                    station["state"].lower() in result_state
                    and any(
                        word in result_name
                        for word in station["name"].lower().split()
                        if len(word) > 3
                    )
                ):
                    matches.append({
                        "name": properties.get("name"),
                        "state": properties.get("state"),
                        "longitude": coordinates[0],
                        "latitude": coordinates[1],
                    })

            if matches:
                for match in matches:
                    print("POSSIBLE MATCH:", match)
            else:
                print("No verified station match.")

        except requests.RequestException as error:
            print(f"Geocoding request failed: {error}")
        except (KeyError, TypeError, ValueError) as error:
            print(f"Geocoding response was invalid: {error}")


if __name__ == "__main__":
    main()
