"""Frame bounded native JSON array items without constructing oversized values.

Only structural byte state and file positions survive a batch/restart. Original
text stays in the native file; a small completed object is decoded with the shared
JSON library. The header parser is separately capped before scalar construction.
"""
from __future__ import annotations

from contextlib import suppress
from io import BytesIO

import ijson

from reflect.utils import _json_loads

MAX_HEADER_BYTES = 256 * 1024


def metadata_events(path):
    with path.open('rb') as stream:
        prefix = stream.read(MAX_HEADER_BYTES)
    return ijson.parse(BytesIO(prefix), use_float=True)


class JsonArrayBatch:
    """Resume the native top-level messages array with a content-free checkpoint."""

    def __init__(self, path, state, *, max_item_bytes):
        self.path = path
        self.state = dict(state)
        self.max_item_bytes = max_item_bytes
        self.bytes_read = 0

    def _locate(self, stream, budget):
        prefix = stream.read(min(MAX_HEADER_BYTES, budget))
        self.bytes_read += len(prefix)
        events = ijson.sendable_list()
        parser = ijson.parse_coro(events, use_float=True)
        ended = False
        try:
            for position, byte in enumerate(prefix):
                parser.send(bytes((byte,)))
                if any(key == 'messages' and event == 'start_array' for key, event, _ in events):
                    self.state.update(array_offset=position + 1, offset=position + 1)
                    return
                ended = ended or any(key == '' and event == 'end_map' for key, event, _ in events)
                events.clear()
            if ended:
                self.state.update(done=True, offset=len(prefix))
                return
            raise ValueError('Native JSON header exceeds its bounded read or is incomplete')
        except ijson.JSONError as exc:
            raise ValueError('Malformed native JSON header') from exc
        finally:
            # This parser intentionally stops at the opening array.
            with suppress(ijson.JSONError):
                parser.close()

    def _finish(self, end):
        state = self.state
        item = (state['item_start'], end, state['kind'], state.get('too_deep', False))
        state.update(item_start=None, depth=0, string=False, escape=False, need_separator=True, too_deep=False)
        return item

    def _accept(self, byte, position):
        state = self.state
        space = byte in b' \t\r\n'
        if state.get('item_start') is None:
            if space:
                return None
            if state.get('need_separator'):
                if byte == 44:
                    state.update(need_separator=False, after_comma=True)
                    return None
                if byte == 93:
                    state['done'] = True
                    return None
                raise ValueError('Malformed native messages array separator')
            if byte == 93:
                if state.get('after_comma'):
                    raise ValueError('Malformed trailing messages separator')
                state['done'] = True
                return None
            if byte == 44:
                raise ValueError('Missing native message value')
            state.update(item_start=position, kind=byte, depth=1 if byte in (123, 91) else 0,
                         string=byte == 34, escape=False, after_comma=False)
            return None
        kind = state['kind']
        if state.get('string'):
            if state.get('escape'):
                state['escape'] = False
            elif byte == 92:
                state['escape'] = True
            elif byte == 34:
                state['string'] = False
                if kind == 34 and state['depth'] == 0:
                    return self._finish(position + 1)
        elif kind not in (123, 91, 34) and (space or byte in (44, 93)):
            item = self._finish(position)
            if byte == 44:
                state.update(need_separator=False, after_comma=True)
            elif byte == 93:
                state['done'] = True
            return item
        elif byte == 34:
            state['string'] = True
        elif byte in (123, 91):
            state['depth'] += 1
            if state['depth'] > 64:
                state['too_deep'] = True
        elif byte in (125, 93):
            state['depth'] -= 1
            if state['depth'] == 0:
                return self._finish(position + 1)
        return None

    def _decode(self, stream, item):
        start, end, kind, too_deep = item
        if kind != 123 or too_deep or end - start > self.max_item_bytes:
            return None
        position = stream.tell()
        stream.seek(start)
        raw = stream.read(end - start)
        self.bytes_read += len(raw)
        stream.seek(position)
        try:
            value = _json_loads(raw)
            return value if isinstance(value, dict) else None
        except (ValueError, RecursionError):
            return None

    def read(self, *, records, budget):
        values, scanned = [], 0
        with self.path.open('rb') as stream:
            if 'array_offset' not in self.state and not self.state.get('done'):
                self._locate(stream, budget)
            stream.seek(self.state.get('offset', 0))
            while scanned < budget and len(values) < records and not self.state.get('done'):
                block = stream.read(min(16384, budget - scanned))
                self.bytes_read += len(block)
                if not block:
                    self.state['waiting'] = True
                    break
                start = self.state['offset']
                for index, byte in enumerate(block):
                    position = start + index
                    self.state['offset'] = position + 1
                    scanned += 1
                    item = self._accept(byte, position)
                    if item is not None:
                        values.append(self._decode(stream, item))
                    if len(values) >= records or self.state.get('done'):
                        break
        return values
