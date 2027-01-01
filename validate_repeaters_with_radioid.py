#!/usr/bin/env python3
#
#script validates location, color code, and output frequency for repeaters in repeaters.json
#
import json
import logging
import requests
import time

from common import interesting_peer_ids

def safe_int(s):
    if isinstance(s, int):
        return s
    try:
        return int(s)
    except ValueError:
        return -1


def query_radioid_net(repeater_id):
    r = requests.get(f'https://radioid.net/api/dmr/repeater/?id={repeater_id}')
    data = r.json()
    count = data.get('count') or 0
    if count == 1:
        data = data.get('results') or []
        if len(data) == 1:
            return data[0]
    return None


def get_talkgroup_data(data):
    print(data)
    details = data.get('details') or ''
    details = details.replace('<br>', '\n')
    print(details)
    rfinder_text = data.get('rfinder') or ''
    rfinder_text = rfinder_text.replace('<br>', '\n')
    print(rfinder_text)
    return []


def query_brandmeister_talkgroups(repeater_id):
    r = requests.get(f'https://api.brandmeister.network/v2/device/{repeater_id}/talkgroup')
    data = r.json()
    talk_groups = []
    for talk_group in data:
        talk_group.pop('repeaterid')
        talk_group['talkgroup'] = safe_int(talk_group.pop('talkgroup') or 0)
        talk_group['slot'] = safe_int(talk_group.pop('slot') or 0)
        talk_group['mode'] = 0  # 0 is static
    return data


def compare_with_interesting(repeaters):
    repeaters_map = {}
    for repeater in repeaters:
        status = repeater['status']
        peer_id = repeater['id']
        repeaters_map[peer_id] = repeater
        if status == 1:
            if peer_id not in interesting_peer_ids:
                print(f'repeater {peer_id} is not interesting.')

    for interesting in interesting_peer_ids:
        if interesting not in repeaters_map:
            print(f'No repeater found for peer id {interesting}')
            repeater_data = query_radioid_net(interesting)
            print(f'{interesting} {repeater_data["callsign"]} {repeater_data["ipsc_network"]} {repeater_data["city"]}')
            print(repeater_data)
            print()




def main():
    with open('repeaters.json', 'rb') as repeaters_data_file:
        repeaters = json.load(repeaters_data_file)

    updated = 0
    logging.info(f'loaded {len(repeaters)} repeaters from file.')

    compare_with_interesting(repeaters)

    for repeater in repeaters:
        status = repeater.get('status', 0)
        if status != 1:
            # logging.warning(f'Not validating {repeater["id"]} {repeater["callsign"]} because it has status {status}.')
            continue
        print(f'looking at #{repeater.get("id")} {repeater.get("callsign")}')
        peer_id = safe_int(repeater.get('id') or -1)
        if peer_id > 0:
            dirty = False
            repeater_data = query_radioid_net(peer_id)
            if repeater_data is None:
                print(f'WARNING: no data in radioid.net for {peer_id}')
                continue
            #print(repeater_data)
            location = repeater_data.get('city').strip() + ', ' + repeater_data.get('state').strip()
            my_location = repeater.get('location')
            if my_location != location and location not in my_location:
                print(f'location mismatch! old location was {repeater.get("location")}, radioid has {location}.')
                repeater['location'] = location
                updated += 1
            my_tx = float(repeater.get('tx') or 0)
            my_rx = float(repeater.get('rx') or 0)
            radio_id_tx = float(repeater_data.get('frequency') or 0)
            offset = float(repeater_data.get('offset') or 0)
            radio_id_rx = round(radio_id_tx + offset, 4)
            if my_tx != radio_id_tx:
                print(f'tx freq mismatch, mine: {my_tx}, radioid: {radio_id_tx}')
            if my_rx != radio_id_rx:
                print(f'rx freq mismatch, mine: {my_rx}, radioid: {radio_id_rx}')
            my_color_code = safe_int(repeater.get('colorcode') or -1)
            color_code = safe_int(repeater_data.get('color_code') or -1)
            if my_color_code != color_code:
                print(f'color code mismatch, mine: {my_color_code}, radioid:{color_code}')
                repeater['colorcode'] = color_code
                updated += 1
            radio_id_network = repeater_data.get('ipsc_network', 'unknown')
            if radio_id_network == 'BM':
                radio_id_network = 'Brandmeister'
            # print(f'network: {radio_id_network}')
    if updated:
        logging.info(f'updated {updated} repeater data items')
        with open('repeaters.json', 'w') as data_file:
            json.dump(repeaters, data_file, indent=2)


if __name__ == '__main__':
    logging.basicConfig(format='%(asctime)s.%(msecs)03d %(levelname)-8s %(message)s', datefmt='%Y-%m-%d %H:%M:%S',
                        level=logging.INFO)
    logging.Formatter.converter = time.gmtime
    main()
