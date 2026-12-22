"""Bounded read-only VAVA API and in-memory event cursor state. No camera commands."""
import asyncio
import json
import math
import re
import secrets
import time

import aiohttp
from yarl import URL

ID = re.compile(r'[A-Za-z0-9_-]{1,63}\Z')
HEX = re.compile(r'[0-7][0-9a-f]{15}\Z')
SERIAL = re.compile(r'[A-Za-z0-9_.:-]{1,31}\Z')


class ApiError(Exception):
    """Unavailable or incompatible Server response; never includes credentials."""


class RejectedError(ApiError):
    def __init__(self, code):
        self.code=code
        super().__init__('Server rejected request: '+code)


class AuthenticationError(ApiError):
    """Revoked, missing or unauthorized integration credential."""


def normalize_url(value):
    """Accept explicit HTTP(S) endpoints without credentials or query fragments."""
    try:
        url = URL(value.strip())
        if url.scheme not in ('http', 'https') or not url.host or url.user is not None or url.query_string or url.fragment:
            raise ValueError
        return str(url).rstrip('/')
    except (ValueError, AttributeError, TypeError) as error:
        raise ValueError('Invalid Server URL') from error


class Client:
    def __init__(self, session, url, token):
        self.session, self.url = session, normalize_url(url)
        if not isinstance(token, str) or not re.fullmatch(r'[0-9a-f]{64}', token):
            raise ValueError('Invalid integration token')
        self._token = token

    async def request(self, route='', body=None):
        try:
            async with self.session.request('POST' if body is not None else 'GET', self.url+'/api/v1/integration'+route, json=body,
                                        headers={'Authorization':'Bearer '+self._token},
                                        allow_redirects=False, timeout=aiohttp.ClientTimeout(total=10)) as response:
                if response.status in (401, 403):
                    raise AuthenticationError('Integration credential rejected')
                if response.status != 200:
                    raise ApiError('Server unavailable')
                raw = bytearray()
                async for chunk in response.content.iter_chunked(8192):
                    raw.extend(chunk)
                    if len(raw) > 65536:
                        raise ApiError('Response limit exceeded')
                data = json.loads(raw)
                if isinstance(data,dict) and data.get('ok') is False and isinstance(data.get('error'),str) and re.fullmatch(r'[a-z0-9_]{1,80}',data['error']):
                    raise RejectedError(data['error'])
                if not isinstance(data, dict) or data.get('ok') is not True:
                    raise ApiError('Invalid response')
                return data
        except (aiohttp.ClientError, OSError, asyncio.TimeoutError, ValueError, RecursionError) as error:
            raise ApiError('Unable to read Server') from error

    async def directory(self):
        data = await self.request()
        instance = data.get('instance')
        if data.get('api') != 1 or not isinstance(instance, str) or not re.fullmatch(r'[0-9a-f]{32}', instance):
            raise ApiError('Unsupported integration API')
        stations = data.get('devices')
        if not isinstance(stations, list) or len(stations) > 16:
            raise ApiError('Invalid station directory')
        names = [d.get('id') for d in stations if isinstance(d, dict)]
        if len(names) != len(stations) or any(not isinstance(n, str) or not ID.fullmatch(n) for n in names) or len(set(names)) != len(names):
            raise ApiError('Invalid station identity')
        return data

    async def command(self, station, slot, serial, name, args=(), revision=None):
        directory = await self.directory()
        device = next((d for d in directory['devices'] if d['id'] == station), None)
        if device is None or not re.fullmatch(r'[0-9a-f]{32}', device.get('boot', '')):
            raise ApiError('Station is unavailable')
        command = {'command':name, 'args':[str(slot), *map(str,args)], 'camera_serial':serial}
        if revision is not None:
            command['expected_revision'] = revision
        body={'boot':device['boot'], 'epoch':directory['epoch'],
              'request_key':directory['request_prefix']+secrets.token_hex(8), 'command':command}
        # Agent dispatch has one task slot per station. The coalesced status read
        # can occupy it at the same 30-second boundary. Only an explicit refusal
        # of a read-only request is retried; never retry a timeout or a write.
        for attempt in range(12):
            try:
                task=await self.request('/'+station+'/commands',body)
                break
            except RejectedError as error:
                if name!='settings' or error.code!='device_busy' or attempt==11:raise
                await asyncio.sleep(.25)

        for _ in range(40):
            result = await self.request('/'+station+'/tasks/'+task['epoch']+'/'+task['id'])
            if result.get('state') == 'completed':
                try:
                    data = json.loads(result['result'])
                    if data.get('ok') is not True:
                        raise ApiError('Camera command rejected: '+str(data.get('error','unknown')))
                    return data
                except (TypeError, ValueError, KeyError) as error:
                    raise ApiError('Invalid camera command response') from error
            if result.get('state') not in ('pending','sent','queued','running','dispatched'):
                raise ApiError('Command outcome unknown; refresh settings before trying again')
            await asyncio.sleep(.25)
        raise ApiError('Command timed out; it may still complete. No automatic retry was sent')

    async def image(self, route):
        try:
            async with self.session.get(self.url+'/api/v1/integration'+route,
                    headers={'Authorization':'Bearer '+self._token}, allow_redirects=False,
                    timeout=aiohttp.ClientTimeout(total=15)) as response:
                if response.status != 200:
                    return None
                data = bytearray()
                async for chunk in response.content.iter_chunked(8192):
                    data.extend(chunk)
                    if len(data)>1048576:
                        return None
                return bytes(data) if data.startswith(b'\xff\xd8') else None
        except (aiohttp.ClientError, OSError, asyncio.TimeoutError):
            return None


def fresh_detection(row, now):
    """Only confirmed, timely camera notifications; PIR/clip commits never double-trigger."""
    event = row.get('event', {})
    if event.get('kind') != 'camera_report_200' or event.get('result_raw') != 1:
        return None
    received = row.get('received_at')
    if not isinstance(received, (int, float)) or not -5 <= now-received <= 30:
        return None
    if event.get('clock_valid') is True:
        timestamp = event.get('unix_ms')
        if not isinstance(timestamp, (int, float)) or not -5 <= now-timestamp/1000 <= 30:
            return None
    if not isinstance(event.get('serial'), str) or not SERIAL.fullmatch(event['serial']):
        return None
    kind = {1:'movement', 5:'human'}.get(event.get('type_raw'), 'unclassified')
    return {**row, 'detection_type':kind}


class Poller:
    """One bounded poll for every entity; cursors commit only after a full successful cycle."""
    def __init__(self, client, instance):
        self.client, self.instance = client, instance
        self.cursors = {}
        self.gaps = {}

    async def refresh(self):
        directory = await self.client.directory()
        if directory['instance'] != self.instance:
            raise AuthenticationError('Server identity changed; reconfigure integration')
        states, detections = {}, []
        cursors, gaps = dict(self.cursors), dict(self.gaps)
        for device in directory['devices']:
            name = device['id']
            state = await self.client.request('/'+name+'/state')
            if state.get('station') != name or not isinstance(state.get('cursor'), str) or not HEX.fullmatch(state['cursor']):
                raise ApiError('Invalid station snapshot')
            if 'status_json' in state:
                try:
                    state['status'] = json.loads(state['status_json']) if state['status_json'] is not None else None
                except (TypeError, ValueError, RecursionError) as error:
                    raise ApiError('Invalid cached Agent response') from error
                state.pop('status_json')
            status = state.get('status')
            if status is not None and (not isinstance(status, dict) or status.get('ok') is not True or
                                       not isinstance(status.get('devices'), list) or len(status['devices']) > 4):
                raise ApiError('Invalid cached Agent response')
            if status:
                cameras = status['devices']
                serials = []
                for cam in cameras:
                    if not isinstance(cam, dict) or not isinstance(cam.get('serial'), str) or not SERIAL.fullmatch(cam['serial']):
                        raise ApiError('Invalid camera identity')
                    serials.append(cam['serial'])
                    for field in ('heartbeat_age_ms', 'battery_raw', 'power_raw'):
                        if field in cam and (type(cam[field]) is not int or not -1 <= cam[field] <= 2**63-1):
                            raise ApiError('Invalid camera report')
                    if (not isinstance(cam.get('connections'), list) or len(cam['connections']) != 3 or
                            any(type(value) is not bool for value in cam['connections']) or
                            not isinstance(cam.get('profile', {}), dict)):
                        raise ApiError('Invalid camera report')
                wall = status.get('unix_seconds', 0)
                if (len(set(serials)) != len(serials) or not isinstance(status.get('storage', {}), dict) or
                        not isinstance(wall, (int, float)) or not math.isfinite(wall) or not 0 <= wall <= 253402300799):
                    raise ApiError('Invalid station report')
            state['boot'] = device.get('boot')
            states[name] = state
            if name not in cursors:
                # Skip historical events at initial setup or a newly authorized station.
                cursors[name] = state['cursor']
                continue
            for _ in range(2):
                page = await self.client.request('/'+name+'/events/'+cursors[name])
                cursor, rows = page.get('cursor'), page.get('events')
                if not isinstance(cursor, str) or not HEX.fullmatch(cursor) or not isinstance(rows, list) or len(rows) > 32:
                    raise ApiError('Invalid event feed')
                if page.get('gap') is True:
                    if rows:
                        raise ApiError('Invalid gap response')
                    gaps[name] = gaps.get(name, 0)+1
                    cursors[name] = cursor
                    break
                previous = cursors[name]
                for row in rows:
                    if not isinstance(row, dict) or not isinstance(row.get('event'), dict):
                        raise ApiError('Invalid event record')
                    identifier = row.get('id', '')
                    if not isinstance(identifier, str) or not HEX.fullmatch(identifier) or identifier <= previous:
                        raise ApiError('Unordered event feed')
                    previous = identifier
                    event = row.get('event', {})
                    if row.get('sequence_gap', 0) or event.get('kind') == 'journal_gap':
                        gaps[name] = gaps.get(name, 0)+1
                    if detected := fresh_detection(row, time.time()):
                        detections.append({**detected, 'station':name})
                if cursor != previous:
                    raise ApiError('Invalid event continuation')
                cursors[name] = cursor
                if page.get('more') is not True:
                    break
        # Removed station scopes are discarded; reauthorization establishes a new baseline.
        self.cursors = {name:cursors[name] for name in states}
        self.gaps = {name:gaps.get(name, 0) for name in states}
        return {'stations':states, 'events':detections, 'gaps':dict(self.gaps), 'permissions':directory.get('permissions',1)}
