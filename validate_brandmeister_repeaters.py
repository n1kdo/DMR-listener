#!/usr/bin/env python3

import json
import logging
from datetime import datetime, UTC, timedelta

import requests
import time


def safe_int(s):
    if isinstance(s, int):
        return s
    try:
        return int(s)
    except ValueError:
        return -1


BM_REQUEST_TIMEOUT = 30  # seconds


def query_brandmeister_talkgroups(repeater_id):
    r = requests.get(f'https://api.brandmeister.network/v2/device/{repeater_id}/talkgroup',
                     timeout=BM_REQUEST_TIMEOUT)
    r.raise_for_status()
    data = r.json()
    talk_groups = []
    for talk_group in data:
        talk_group.pop('repeaterid', None)
        talk_group['talkgroup'] = safe_int(talk_group.pop('talkgroup', None) or 0)
        talk_group['slot'] = safe_int(talk_group.pop('slot', None) or 0)
        talk_group['mode'] = 0  # 0 is static
    return data

def query_brandmeister_device(repeater_id):
    r = requests.get(f'https://api.brandmeister.network/v2/device/{repeater_id}',
                     timeout=BM_REQUEST_TIMEOUT)
    r.raise_for_status()
    data = r.json()
    print(data)
    return data


def tg_signature(talk_groups):
    return sorted((t.get('talkgroup'), t.get('slot')) for t in talk_groups)


def main():
    with open('repeaters.json', 'rb') as repeaters_data_file:
        repeaters = json.load(repeaters_data_file)

    updated = 0
    logging.info(f'loaded {len(repeaters)} repeaters from file.')

    now_utc = datetime.now(UTC)
    max_delta = timedelta(days=30)
    for repeater in repeaters:
        network = repeater.get('network') or ''
        if network == 'Brandmeister':
            status = repeater.get('status', 0)
            if status != 1:
                logging.warning(f'Not validating {repeater["id"]} {repeater["callsign"]} because it has status {status}.')
                continue
            peer_id = repeater.get('id') or -1
            if 100000 < peer_id < 1000000:
                try:
                    repeater_data = query_brandmeister_device(peer_id)
                except requests.exceptions.HTTPError as exc:
                    logging.error(f'failed to query BM device for {peer_id}: {exc} {type(exc)}')
                    repeater['status'] = 0
                    updated += 1
                    time.sleep(2)
                    continue
                last_seen_str = repeater_data.get('last_seen', None)
                if last_seen_str is not None:
                    try:
                        last_seen = datetime.strptime(last_seen_str, '%Y-%m-%d %H:%M:%S')
                        last_seen = last_seen.replace(tzinfo=UTC)
                    except ValueError:
                        logging.warning(f'Invalid last_seen value for repeater {repeater["id"]} {repeater["callsign"]}: {last_seen_str}')
                        last_seen = None
                else:
                    last_seen = None
                if last_seen is not None:
                    delta_t = now_utc - last_seen
                    if delta_t > max_delta:
                        logging.warning(f'Last seen for repeater {repeater["id"]} {repeater["callsign"]} ({last_seen_str}) is more than {max_delta.days} days ago')
                        repeater['status'] = -1
                        updated += 1
                time.sleep(2)

                try:
                    new_talk_groups = query_brandmeister_talkgroups(peer_id)
                    time.sleep(2)
                except Exception as exc:
                    logging.error(f'failed to query BM talkgroups for {peer_id}: {exc}')
                    continue
                if len(new_talk_groups) > 0:
                    old_talk_groups = repeater.get('talk_groups') or []
                    if tg_signature(new_talk_groups) != tg_signature(old_talk_groups):
                        logging.info(f'talkgroup change for {repeater.get("callsign")} {peer_id}: '
                                     f'{tg_signature(old_talk_groups)} -> {tg_signature(new_talk_groups)}')
                        repeater['talk_groups'] = new_talk_groups
                        updated += 1
    if updated:
        logging.info(f'updated {updated} repeater data')
        with open('repeaters.json', 'w') as data_file:
            json.dump(repeaters, data_file, indent=2)


if __name__ == '__main__':
    logging.basicConfig(format='%(asctime)s.%(msecs)03d %(levelname)-8s %(message)s', datefmt='%Y-%m-%d %H:%M:%S',
                        level=logging.INFO)
    logging.Formatter.converter = time.gmtime
    main()
