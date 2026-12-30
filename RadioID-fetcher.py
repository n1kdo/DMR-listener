import requests


def main():
    headers = {
        "User-Agent": "GeorgiaDMRRepeaterLookup/1.0"
    }

    # Construct full URL to RadioID's bulk repeater JSON dump
    radioid_url = "https://radioid.net/static/rptrs.json"

    r = requests.get(radioid_url, headers=headers, timeout=30)
    r.raise_for_status()
    data = r.json()

    # The static dump wraps the list under 'rptrs' (or 'results' depending on mirror)
    records = data.get("rptrs") or data.get("results") or []

    ga_bm_repeaters = []
    for row in records:
        state = (row.get("state") or "").strip().lower()
        if state != "georgia":
            continue

 #       network = (row.get("ipsc_network") or "").strip().lower()
 #       if "brandmeister" not in network and "brandmiester" not in network and network != "bm":
 #           continue

        raw_id = row.get("locator") or row.get("id")
        try:
            rep_id = int(raw_id)
        except (ValueError, TypeError):
            continue

        callsign = (row.get("callsign") or "").strip()
        city = (row.get("city") or "").strip()
        ga_bm_repeaters.append((rep_id, callsign, city))

    for row in sorted(ga_bm_repeaters, key=lambda x: x[0]):
        print(f"    {row[0]}: '{row[1]} {row[2]}',")


if __name__ == "__main__":
    main()
