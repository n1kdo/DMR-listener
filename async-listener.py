#!/bin/python3

import argparse
import datetime
import asyncio
import aiohttp
import json
import re
import socketio
import sys
import logging
import time
from aiohttp.client_exceptions import ClientConnectorError

from common import (ignore_peer_ids,
                    interesting_peer_ids,
                    interesting_talk_groups,
                    interesting_talk_group_names,
                    less_interesting_peer_ids,
                    remap_map,
                    site_name_to_network_map,
                    talk_groups,
                    talk_group_alias_to_number_dict,
                    talk_group_number_to_name_dict,
                    talk_group_network_number_to_name_dict)
# from common import less_interesting_talk_groups, less_interesting_talk_group_names

BM_API_URL = 'https://api.brandmeister.network'
SIO_PATH = '/lh/socket.io'

# CBRIDGE_CALL_WATCH_API = 'http://w0yc.stu.umn.edu:42420/data.txt'  # K4USD with nobody on it
# CBRIDGE_SITE = 'K4USD Network'
#CBRIDGE_CALL_WATCH_API ='https://cbridge.hamdigital.net/data.txt'  # hamdigital atl
# CBRIDGE_CALL_WATCH_API = 'https://cbridge-scraper.hamdigital.net/data.txt'  # hamdigital atl
#CBRIDGE_CALL_WATCH_API = 'http://bridge.hamdigital.net:42420/data.txt'
#CBRIDGE_SITE = 'Ham Digital'

CBRIDGE_CALL_WATCH_API = 'http://192.223.28.176:42420/data.txt'
CBRIDGE_SITE = 'DMR-SE'

HTTP_USER_AGENT = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36'

LOGGED_CALLS_FILENAME = 'async_logged_calls.txt'
DUPLICATES_LIST_SIZE = 50

write_files = True
most_recent_calls = []  # this is used to help prevent duplicate records.
missing_destinations = []
repeaters = []
repeaters_by_id = {}

run_cbridge_poller = True


# this is a terrible hack to get some cruft out of the brandmeister talk group names.
def validate_call_data(call):
    # print(call)
    dest_id = call.get('dest_id')
    repeater_name = call.get('sourcepeer')
    # this looks up talk groups by name.
    call_talk_group_name = call.get('filtered_dest') or call.get('dest') or '!no_dest!'
    if call_talk_group_name[0] == '(' and call_talk_group_name[-1] == ')':
        #logging.warning(f'Not a talk group name: {call_talk_group_name}, dest_id: {call.get("dest_id")}')
        return False
    if 'unknown' in call_talk_group_name.lower():
        return False
    site = call.get('site') or '!no site!'
    network_name = site_name_to_network_map.get(site)
    if network_name is None:
        logging.warning(f'No network for site {site} {call}')
        return False
    network_talk_groups = talk_groups.get(network_name)
    if network_talk_groups is None:
        logging.warning(f'No talk groups for network {network_name} {call}')
        return False
    peer_id = call.get('peer_id')
    remap_list = remap_map.get(peer_id)
    if remap_list is not None:
        for remap in remap_list:
            if remap['tg_name_old'] == call_talk_group_name:
                call_talk_group_name = remap['tg_name_new']

    found_talk_group = None
    for talk_group in network_talk_groups:
        if talk_group.get('name') == call_talk_group_name:
            found_talk_group = talk_group
            break
    if found_talk_group is None:
        logging.warning(f'Cannot find talk group "{call_talk_group_name}" in network "{network_name}" on repeater "{repeater_name}".')
        logging.warning(call)
        return False

    if dest_id is None:
        dest_id = found_talk_group.get('tg')
        call['dest_id'] = dest_id
        logging.info(f'Added dest_id {dest_id}')
    else:
        if found_talk_group.get('tg') != dest_id:
            logging.warning(f'Confused! dest_id {dest_id} does not match found tg: {found_talk_group} in call {call}')
            call['dest'] = f'{call_talk_group_name} {dest_id}'  # make brandmeister talk groups show up as "Local x"

    if dest_id is not None:
        peer_id = call.get('peer_id')
        if peer_id is not None:
            repeater = repeaters_by_id.get(peer_id)
            if repeater is not None:
                # print(f'found repeater {repeater}')
                repeater_talk_groups = repeater.get('talk_groups')
                if repeater_talk_groups is not None:
                    found_talk_group = None
                    for talk_group in repeater_talk_groups:
                        if dest_id == talk_group.get('talkgroup'):
                            # print(f'found matching talk group {talk_group}')
                            found_talk_group = talk_group
                    if found_talk_group is not None:
                        found_slot = found_talk_group.get('slot')
                        slot = call.get('slot')
                        # print(f'found_slot {found_slot}, slot {slot}')
    return found_talk_group is not None


def append_logged_calls(filename, calls):
    if calls is not None and len(calls) > 0:
        if write_files:
            with open(filename, 'a') as outfile:
                for call in calls:
                    line = f"{call['timestamp']},{call['site']},{call['dest']},{call['peer_id']}," \
                           f"{call['peer_callsign']},{call['peer_name']},{call['radio_id']}," \
                           f"{call['radio_callsign']},{call['radio_username']},{call['duration']}," \
                           f"{call['sourcepeer']},{call.get('dest_id') or 0},{call.get('slot') or 0}"

                    outfile.write(line + '\n')
                    # print(line)
        else:
            for call in calls:
                line = f"{call['timestamp']},{call['site']},{call['dest']},{call['peer_id']}," \
                       f"{call['peer_callsign']},{call['peer_name']},{call['radio_id']}," \
                       f"{call['radio_callsign']},{call['radio_username']},{call['duration']}," \
                       f"{call['sourcepeer']},{call.get('dest_id') or 0},{call.get('slot') or 0}"
                logging.info(f'not writing: {line}')


def safe_int(s, default=-1):
    if isinstance(s, int):
        return s
    try:
        return int(s)
    except ValueError:
        return default


def convert_brandmeister_timestamp(s):
    try:
        dt = datetime.datetime.fromtimestamp(s, tz=datetime.timezone.utc)
        return dt.isoformat()
    except ValueError as e:
        logging.error('bad timestamp', exc_info=e)
        # print(e)
        return None


sio = socketio.AsyncClient(handle_sigint=False)


@sio.event
async def connect():
    logging.debug('sio.event connect')
    # add interesting repeaters to the list of monitored data
    for peer_id in interesting_peer_ids:
        #print (peer_id)
        try:
            con = f'con_{peer_id}'
            #await sio.emit('join', 'everything')
            await sio.emit('join', con)
            logging.debug(f"emitted join('{con}')")
        except Exception as e:
            logging.error(f'failed to join brandmeister live hub stream: {e}', exc_info=e)
    # add interesting talk groups to the list of monitored data
    for tg in interesting_talk_groups:
        try:
            dst = f'dst_{tg}'
            await sio.emit('join', dst)
            logging.debug(f"emitted join('{dst}')")
        except Exception as e:
            logging.error(f'failed to join brandmeister live hub stream: {e}', exc_info=e)


@sio.on('mqtt')
async def mqtt(data):
    global most_recent_calls
    global missing_destinations
    global write_files
    calls_to_log = []
    # logging.debug('sio mqtt received')
    raw_data = json.loads(data['payload'])
    try:
        # Brandmeister has no server-side filter for Session-Stop (the 'join'
        # topic only supports 'everything' and 'activeSessions'), so we
        # subscribe to the whole stream and only act on completed calls here.
        # A call is only useful once it has stopped, since that is when
        # Start/Stop times and TotalCount are final.
        if raw_data.get('Event', '').strip() == 'Session-Stop':
            logging.debug('Session-Stop ' + str(raw_data))
            destination_id = raw_data.get('DestinationID', -1)
            context_id = raw_data.get('ContextID', -1)
            if not isinstance(context_id, int):
                #logging.warning(f'context ID {context_id} is not an integer, it is a {type(context_id)}')
                #logging.warning('Session-Stop ' + str(raw_data))
                context_id = -1  # TODO: why?
            peer_id = safe_int(context_id)
            # look for usage of Georgia talk groups from nodes that are not on the list.
            if peer_id < 1000000 and peer_id not in interesting_peer_ids and peer_id not in ignore_peer_ids and peer_id not in less_interesting_peer_ids and destination_id in interesting_talk_groups:
                logging.warning(f'BM: interesting usage of talkgroup DestinationID: {destination_id}, from peer ContextID: {context_id}')
            if (destination_id in interesting_talk_groups or context_id in interesting_peer_ids) and context_id not in ignore_peer_ids:
                logging.debug(f'Session-Stop DestinationID: {destination_id}, ContextID: {context_id}')
                #  print('len(last_ten)={}'.format(len(last_ten)))
                sessionID = raw_data.get('SessionID', 'missing')
                logging.debug(raw_data)
                if sessionID in most_recent_calls:
                    logging.debug('duplicate! ' + str(raw_data))
                else:
                    if destination_id < 999999 and destination_id not in talk_group_number_to_name_dict:
                        if destination_id not in missing_destinations:
                            missing_destinations.append(destination_id)
                            logging.warning(f'can not lookup destination id {destination_id} [brandmeister]')

                    start = safe_int(raw_data.get('Start', '0'))
                    end = safe_int(raw_data.get('Stop', '0'))
                    elapsed = float(end - start)
                    total_count = raw_data.get("TotalCount") or 0
                    #  guess_count = int(elapsed * 16.6667)
                    duration = round(total_count * 0.06, 1)  # guesstimate
                    #  print(f'elapsed={elapsed}, total_count={total_count}, guess_count={guess_count}, duration={duration}')
                    if duration != 0:
                        elapsed = duration

                    destination_name = raw_data.get('DestinationName', '!missing!').strip()
                    if destination_name not in talk_group_alias_to_number_dict['Brandmeister']:
                        #old_destination_name = destination_name
                        destination_name = talk_group_network_number_to_name_dict['Brandmeister'].get(destination_id, f'({destination_id})')
                        #logging.info(f'Could not find destination name "{old_destination_name}", will use "{destination_name}".')
                        #logging.info(raw_data)

                    slot = raw_data.get('Slot', -1)
                    if slot == -1:
                        logging.warning(raw_data)
                    if len(destination_name) == 0 or destination_name == 'Cluster':
                        destination_name = str(destination_id)
                    source_id = raw_data.get('SourceID', 0)
                    source_call = raw_data.get('SourceCall', '').strip()
                    source_name = raw_data.get('SourceName', '').strip()
                    link_call = raw_data.get('LinkCall', '').strip()
                    if link_call == '':
                        if context_id == source_id:
                            link_call = '({})'.format(source_call)

                    link_name = raw_data.get('LinkName', '').strip()
                    total_count = safe_int(raw_data.get('TotalCount', '0'))

                    if elapsed < 1 and total_count < 5:
                        logging.debug(
                            'Kerchunk! start: {} end:{} elapsed: {} total_count: {} destination: {} sourcecall: {}'.format(
                                start, end, elapsed, total_count, destination_name, source_call))

                    if context_id not in ignore_peer_ids:
                        call = {
                            'timestamp': convert_brandmeister_timestamp(start),
                            'unique': sessionID,  # this is a unique value for this call
                            'site': 'Brandmeister',  # because this is all of brandmeister here...
                            'dest': destination_name,
                            'dest_id': destination_id,  # NEW NEW NEW
                            'slot': slot,  # NEW NEW NEW
                            'peer_id': context_id,
                            'peer_callsign': link_call,
                            'peer_name': link_name,
                            'radio_id': source_id,
                            'radio_callsign': source_call,
                            'radio_username': source_name,
                            'duration': elapsed,
                            'sourcepeer': '{} -- {}'.format(link_call, context_id)
                        }
                        if len(link_call) == 0 or len(link_name) == 0:
                            logging.debug(f'no link call or name data {str(raw_data)}')
                        else:
                            # test the call here, do not want to log traffic from a C-Bridge
                            if link_name == 'CBridge CC-CC Link' and context_id == 111311:
                                logging.info(f'Not logging {link_name} traffic for call from peer {link_call} {context_id}')
                            else:
                                validate_call_data(call)
                                calls_to_log.append(call)
                                most_recent_calls.insert(0, sessionID)
                                if len(most_recent_calls) > DUPLICATES_LIST_SIZE:
                                    most_recent_calls = most_recent_calls[:DUPLICATES_LIST_SIZE]

    except KeyError as ke:
        logging.error('KeyError: ' + str(ke))
        logging.error(str(raw_data))

    if len(calls_to_log) > 0:
        append_logged_calls(LOGGED_CALLS_FILENAME, calls_to_log)


@sio.event
async def disconnect():
    logging.debug('sio.event disconnect')


# CBridge stuff
month_name_to_number_dict = {'jan': 1, 'feb': 2, 'mar': 3, 'apr': 4, 'may': 5, 'jun': 6,
                             'jul': 7, 'aug': 8, 'sep': 9, 'oct': 10, 'nov': 11, 'dec': 12}


def convert_cbridge_timestamp(s):
    try:
        ss = s.split(' ')
        if len(ss) < 3:
            print(f'oopsy. s={s}')
            return None
        tm = ss[0][0:8]
        year = datetime.datetime.now().year
        month = month_name_to_number_dict.get(ss[1][:3].lower(), -1)
        day = safe_int(ss[2])
        zone = '-0000'
        dt = '{:4d}-{:02d}-{:02d}T{}{}'.format(year, month, day, tm, zone)
        # return dt
        # dy = datetime.datetime.fromisoformat(dt)
        dy = datetime.datetime.strptime(dt, '%Y-%m-%dT%H:%M:%S%z')
        dx = dy.astimezone(tz=datetime.timezone.utc)
        return dx.isoformat()

    except ValueError as e:
        print(e)
        return None



def filter_cbridge_talk_group_name(tg_name):
    # Strip "CC" and everything after it.
    s = re.sub(r' CC.*', '', tg_name)
    # strip "CC" alone
    s = re.sub(r' CC', '', s)
    # strip out number-number-number
    s = re.sub(r' \d+-\d+-\d+', '', s)
    # strip out number-number
    s = re.sub(r' \d+-\d+', '', s)
    # print("%s | %s" % (s, old_s))
    # remove trailing TG <number>
    i = s.find(' TG ')
    if i > 0:
        s = s[0:i]
    s = s.strip()
    if len(s) < 1:
        logging.warning('talkgroup name filter problem: {} -> {}'.format(tg_name, s))
    return s


def parse_cbridge_call_data(call):
    # print(call)
    call['timestamp'] = convert_cbridge_timestamp(call['time'])
    call['unique'] = call.get('time', 'no_time') + '|' + call.get('sourceradio', 'no_sourceradio')
    dest = call['dest']
    call['original_dest'] = dest
    filtered_dest = filter_cbridge_talk_group_name(dest)
    call['dest'] = filtered_dest
    call['filtered_dest'] = filtered_dest
    call['radio_callsign'] = ''
    call['radio_username'] = ''
    call['radio_id'] = 0
    stuff = call['sourceradio'].split('--')
    if len(stuff) == 1:
        call['radio_id'] = safe_int(stuff[0].strip())
        call['radio_callsign'] = 'N/A'
        call['radio_username'] = 'N/A'
    elif len(stuff) == 2:
        call['radio_id'] = safe_int(stuff[1].strip())
        more_stuff = stuff[0].split('-')
        l = len(more_stuff)
        if l == 3:
            call['radio_callsign'] = more_stuff[0].strip()
            call['radio_username'] = more_stuff[1].strip()
        elif l == 4:
            call['radio_callsign'] = more_stuff[0].strip()
            call['radio_username'] = more_stuff[1].strip()
    elif len(stuff) == 3:
        call['radio_id'] = safe_int(stuff[2].strip())
        more_stuff = stuff[0].split('-')
        if len(more_stuff) == 3:
            call['radio_callsign'] = more_stuff[0].strip()
            call['radio_username'] = more_stuff[1].strip()
    elif len(stuff) == 4:
        call['radio_id'] = safe_int(stuff[3].strip())
        more_stuff = stuff[0].split('-')
        if len(more_stuff) == 3:
            call['radio_callsign'] = more_stuff[0].strip()
            call['radio_username'] = more_stuff[1].strip()
    else:
        print('=== len(stuff)=%d ===' % len(stuff))
        print(stuff)
        call['radio_id'] = safe_int(stuff[3].strip())
        more_stuff = stuff[0].split('-')
        if len(more_stuff) == 3:
            call['radio_callsign'] = more_stuff[0].strip()
            call['radio_username'] = more_stuff[1].strip()
        print(call)

    stuff = call['sourcepeer'].split('--')
    # logging.debug('sourcepeer stuff: ' + str(stuff))
    if len(stuff) == 1:
        more_stuff = stuff[0].split('-')
        # logging.debug('more_stuff: {} '.format(len(more_stuff)) + str(more_stuff))
        if len(more_stuff) == 1:
            call['peer_id'] = safe_int(more_stuff[0].strip())
            call['peer_callsign'] = 'n/a'
            call['peer_name'] = 'n/a'
        elif len(more_stuff) == 2:
            call['peer_id'] = 'n/a'
            callsign = more_stuff[0].strip()
            if callsign == 'BM':  # hack hack
                call['peer_callsign'] = stuff[0]
            else:
                call['peer_callsign'] = callsign
            call['peer_name'] = more_stuff[1].strip()
            if 'BM-' in call['peer_callsign']:
                call['peer_id'] = 0 - safe_int(call['peer_name'])  # non-cbridge peer ID
            if call['peer_name'] == 'HotSpot':
                even_more_stuff = call['site'].split('-')
                # logging.debug('even_more_stuff: {} : '.format(len(even_more_stuff)) + str(even_more_stuff))
                if len(even_more_stuff) == 3:
                    call['peer_id'] = 0 - safe_int(even_more_stuff[2])
        elif len(more_stuff) == 3:
            call['peer_id'] = more_stuff[2].strip()
            call['peer_callsign'] = more_stuff[0].strip()
            call['peer_name'] = more_stuff[1].strip()
        else:
            call['peer_id'] = safe_int(stuff[0].strip())
            call['peer_callsign'] = 'n/a'
            call['peer_name'] = 'n/a'
    elif len(stuff) == 2:
        peer_id = safe_int(stuff[1].strip())
        call['peer_id'] = peer_id
        more_stuff = stuff[0].split('-')
        if len(more_stuff) == 1:
            peer_name = more_stuff[0].strip()
            if peer_name == 'BM':
                call['peer_name'] = 'Brandmeister'
                if 393100 <= peer_id <= 393109:
                    call['peer_callsign'] = 'BM{}'.format(peer_id - 390000)
                else:
                    call['peer_callsign'] = 'n/a'
            else:
                call['peer_callsign'] = 'n/a'
                call['peer_name'] = more_stuff[0].strip()
        elif len(more_stuff) == 2:
            call['peer_callsign'] = more_stuff[0].strip()
            call['peer_name'] = more_stuff[1].strip()
        elif len(more_stuff) == 3:
            call['peer_callsign'] = more_stuff[0].strip().split(' ')[0]
            call['peer_name'] = more_stuff[1].strip() + more_stuff[2].strip()
        else:
            print('=== len(more_stuff)=%d ===' % len(more_stuff))
            print(more_stuff)
            call['peer_callsign'] = 'unknown'
            call['peer_name'] = 'unknown'
    else:
        call['peer_id'] = safe_int(call['sourcepeer'])


async def cbridge_poller():
    data_labels = ['time', 'duration', 'sourcepeer', 'sourceradio', 'dest', 'rssi', 'site', 'lossrate']
    update_number = 0
    # headers = {'User-Agent': 'N1KDO C-Bridge scraper, contact n1kdo to make it stop.'}
    headers = {'User-Agent': HTTP_USER_AGENT}

    while run_cbridge_poller:
        calls = []
        if update_number > 0:
            url = f'{CBRIDGE_CALL_WATCH_API}?param=ajaxcallwatch&updatenumber={update_number}'
        else:
            url = f'{CBRIDGE_CALL_WATCH_API}?param=ajaxcallwatch'

        try:
            logging.debug(f'polling {url}')
            async with aiohttp.ClientSession(headers=headers) as session:
                async with session.get(url) as response:
                    status = response.status
                    if status != 200:
                        logging.warning(f'http get returned status {status}')
                    payload = await response.text('ISO-8859-1')
                    parts = payload.split('\t')
                    # logging.debug(f'got {len(parts)} rows of data...')
                    try:
                        for line in parts:
                            call = {}
                            line = line.replace('&nbsp;', ' ')
                            line = line.replace(',', '_')
                            sections = line.split('\010')
                            if len(sections) == 2:
                                # logging.debug(f'sections[1]={sections[1]}')
                                if update_number == 0:
                                    update_number = safe_int(sections[1])
                                    break  # do not collect call data from our first call to the cbridge
                                else:
                                    update_number = safe_int(sections[1])

                            sections = sections[0].split('\013')
                            if len(sections) != len(data_labels):
                                print('something is not right!')
                                print(sections)
                                print('---')
                                continue
                            if sections[0].strip() == '':
                                # logging.debug(f'empty row: {sections}')
                                continue
                            for i in range(0, len(data_labels)):
                                if data_labels[i] == 'duration':
                                    try:
                                        d = float(sections[i])
                                    except Exception as e:
                                        print(e)
                                        print(sections)
                                        d = 0.0
                                    call['duration'] = d
                                else:
                                    call[data_labels[i]] = sections[i]
                            parse_cbridge_call_data(call)
                            call_site = call.get('site') or 'missing'
                            call['call_site'] = call_site
                            call['site'] = CBRIDGE_SITE
                            if call_site[0:5].upper() not in ['BM-US', 'US-BM', 'BRAND']:
                                # print(f'allowed call_site={call_site}')
                                filtered_dest = call.get('filtered_dest') or 'missing'
                                peer_id = call.get('peer_id') or -1
                                dest_id = call.get('dest_id')
                                if dest_id in interesting_talk_groups and peer_id not in interesting_peer_ids:
                                    logging.warning(f'CB: interesting usage of talkgroup dest_id {dest_id}, from peer_id: {peer_id}')
                                if filtered_dest in interesting_talk_group_names or peer_id in interesting_peer_ids:
                                    validate_call_data(call)
                                    calls.append(call)

                    except RuntimeError as ex:  # Exception as ex:
                        print()
                        print('...problem')
                        print(line)
                        e = sys.exc_info()[0]
                        print('Problem with web query:')
                        print(e)
                        print(ex)
                        # raise ex
            num_calls = len(calls)
            if num_calls > 0:
                logging.info(f'done polling, collected {num_calls} calls')
            append_logged_calls(LOGGED_CALLS_FILENAME, calls)
        except ClientConnectorError as exc:
            logging.error(f'ClientConnectorError polling {url}: {str(exc)}')
        except Exception as exc:
            logging.exception(f'error polling {url}: {str(exc)}', exc_info=exc)
        await asyncio.sleep(30)
    logging.warning('cbridge poller exit...')


async def main():
    global run_cbridge_poller
    global write_files
    global most_recent_calls
    global missing_destinations
    global repeaters
    global repeaters_by_id
    logging.info('starting')
    write_files = True
    most_recent_calls = []
    missing_destinations = []
    if args is not None and args.test:
        # interesting_talk_groups.extend(less_interesting_talk_groups)
        # interesting_talk_group_names.extend(less_interesting_talk_group_names)
        write_files = False
        logging.warning('NOT writing files -- test mode.')
        #  logging.basicConfig(level=logging.DEBUG)

    with open('repeaters.json', 'rb') as repeaters_data_file:
        repeaters = json.load(repeaters_data_file)

    logging.info(f'loaded {len(repeaters)} repeaters from file.')
    for repeater in repeaters:
        repeaters_by_id[repeater['peer_id']] = repeater

    aloop = asyncio.get_event_loop()
    poller = None
    while run_cbridge_poller:
        if poller is not None:
            try:
                poller.cancel()
            except asyncio.CancelledError as cex:
                logging.exception('cancel failed', exc_info=cex)
        try:
            # uggh python 3.6 backwards compat
            poller = aloop.create_task(cbridge_poller())
            #poller = asyncio.create_task(cbridge_poller())
            # start up brandmeister socketio listener
            await sio.connect(url=BM_API_URL, socketio_path=SIO_PATH, transports='websocket')
            await sio.wait()  # TODO is this redundant since it also exists lower in this loop?
        except KeyboardInterrupt:
            run_cbridge_poller = False
            await sio.disconnect()

        await sio.wait()
        if poller:
            await poller
    logging.info('async listener done.')


if __name__ == '__main__':
    global args
    parser = argparse.ArgumentParser(description='async-listener collects DMR traffic from a CBridge and BM')
    parser.add_argument('--debug', action='store_true', help='show logging informational output')
    parser.add_argument('--info', action='store_true', help='show informational diagnostic output')
    parser.add_argument('--test', action='store_true', help='enable test mode')
    args = parser.parse_args()
    if args.debug:
        log_level = logging.DEBUG
    elif args.info:
        log_level = logging.INFO
    else:
        log_level = logging.WARNING
    logging.basicConfig(format='%(asctime)s.%(msecs)03d %(levelname)-8s %(message)s',
                        datefmt='%Y-%m-%d %H:%M:%S',
                        level=log_level,
                        stream=sys.stderr)
    logging.Formatter.converter = time.gmtime

    # uggh python 3.6 backwards compat
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        loop.run_until_complete(main())
    except KeyboardInterrupt:
        run_cbridge_poller = False
    logging.info('async-listener main() exit.')
