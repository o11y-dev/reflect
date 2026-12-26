"""Read literal tool invocations from captured inputs; never execute captured code.

Only complete, literal sequential calls and ordered Promise batches are supported.
Computed arguments, branches, loops and incomplete captures remain opaque. Child
results are paired only when the complete output contains one result per call.
Derived observations still reference the owning canonical tool call.
"""
from __future__ import annotations

import json
import re
import shlex
from contextlib import suppress
from pathlib import Path, PurePosixPath
from typing import Any

_LIMIT = 131_072
_START = re.compile(r'\s*text\(\s*await\s+tools\.([A-Za-z_]\w*)\s*\(')
_END = re.compile(r'\s*\)\s*\)\s*;?')
_KEY = re.compile(r'[A-Za-z_]\w*')
_DECODER = json.JSONDecoder()
_TEMPLATE = re.compile(r'`((?:[^`\\$]|\$(?!\{)|\\[`\\$nrt])*)`')
_TEMPLATE_ESCAPES = {'n': '\n', 'r': '\r', 't': '\t', '`': '`', '\\': '\\', '$': '$'}


def _object(value: object) -> dict:
    if isinstance(value, dict):
        return value
    try:
        parsed = json.loads(str(value or ''))
        return parsed if isinstance(parsed, dict) else {}
    except (ValueError, TypeError):
        return {}


def _literal(code: str, position: int) -> tuple[Any, int]:
    position += len(code[position:]) - len(code[position:].lstrip())
    if code[position:position + 1] == '`':
        match = _TEMPLATE.match(code, position)
        if not match:
            raise ValueError('unsupported template expression or escape')
        template = match[1].replace('\r\n', '\n').replace('\r', '\n')
        value = re.sub(r'\\(.)', lambda escape: _TEMPLATE_ESCAPES[escape[1]], template)
        return value, match.end()
    if code[position:position + 1] != '{':
        return _DECODER.raw_decode(code, position)
    position += 1
    result = {}
    while True:
        position += len(code[position:]) - len(code[position:].lstrip())
        if code[position:position + 1] == '}':
            return result, position + 1
        match = _KEY.match(code, position)
        if match:
            key, position = match.group(), match.end()
        else:
            key, position = _DECODER.raw_decode(code, position)
            if not isinstance(key, str):
                raise ValueError('non-string key')
        position += len(code[position:]) - len(code[position:].lstrip())
        if code[position:position + 1] != ':' or key in result:
            raise ValueError('invalid object')
        value, position = _literal(code, position + 1)
        result[key] = value
        position += len(code[position:]) - len(code[position:].lstrip())
        if code[position:position + 1] == '}':
            return result, position + 1
        if code[position:position + 1] != ',':
            raise ValueError('invalid object delimiter')
        position += 1


def _results(value: object) -> list[dict]:
    if isinstance(value, str):
        with suppress(ValueError):
            value = json.loads(value)
    if isinstance(value, list):
        value = '\n'.join(str(item.get('text', '')) for item in value if isinstance(item, dict))
    if isinstance(value, dict):
        return [value]
    text = str(value or '')
    if text.startswith('Script completed') and '\nOutput:\n' in text:
        text = text.split('\nOutput:\n', 1)[1]
    values = []
    while text.strip():
        try:
            result, end = _DECODER.raw_decode(text.lstrip())
        except ValueError:
            return []
        if not isinstance(result, dict):
            return []
        values.append(result)
        text = text.lstrip()[end:]
    return values


_BATCH = re.compile(r'\s*text\(\s*await\s+Promise\.(allSettled|all)\(\s*\[')
_BATCH_CALL = re.compile(r'\s*tools\.([A-Za-z_]\w*)\s*\(')
_BATCH_END = re.compile(r'\s*\]\s*\)\s*\)\s*;?\s*\Z')
_ASSIGNED = re.compile(r'\s*const\s+([A-Za-z_]\w*)\s*=\s*await\s+tools\.([A-Za-z_]\w*)\s*\(')


def _batch_results(output, settled):
    # The harness wraps stdout in content blocks. Promise results are positional.
    if isinstance(output, str):
        with suppress(ValueError):
            output = json.loads(output)
    if isinstance(output, list) and output and all(isinstance(x, dict) and 'text' in x and 'type' in x for x in output):
        output = '\n'.join(str(x['text']) for x in output)
    if isinstance(output, str):
        if output.startswith('Script completed') and '\nOutput:\n' in output:
            output = output.split('\nOutput:\n', 1)[1]
        try:
            output = json.loads(output)
        except ValueError:
            return []
    if not isinstance(output, list) or not all(isinstance(x, dict) for x in output):
        return []
    if not settled:
        return output
    results = []
    for item in output:
        if item.get('status') == 'rejected':
            results.append({'isError': True})
        elif item.get('status') == 'fulfilled' and isinstance(item.get('value'), dict):
            results.append(item['value'])
        else:
            return []
    return results


def tool_invocations(row: dict[str, Any]) -> list[dict[str, Any]]:
    """Return direct input or explicit wrapper children with isolated results."""
    attrs = _object(row.get('raw_attrs_json'))
    code = attrs.get('gen_ai.client.tool.input') or row.get('input_preview_redacted')
    if str(row.get('tool_name') or '').rsplit('__', 1)[-1].rsplit('.', 1)[-1] != 'exec' or not isinstance(code, str) or len(code) > _LIMIT:
        return [row]
    calls, position = [], 0
    output = attrs.get('gen_ai.client.tool.output') or row.get('output_preview_redacted')
    batch = _BATCH.match(code)
    try:
        if batch:
            position = batch.end()
            while True:
                match = _BATCH_CALL.match(code, position)
                if not match:
                    return [row]
                arguments, end = _literal(code, match.end())
                close = re.compile(r'\s*\)\s*').match(code, end)
                if not close:
                    return [row]
                calls.append((match[1], arguments))
                position = close.end()
                if _BATCH_END.match(code, position):
                    break
                if code[position:position+1] != ',':
                    return [row]
                position += 1
                if _BATCH_END.match(code, position):
                    break
            results = _batch_results(output, batch[1] == 'allSettled')
        else:
            while code[position:].strip():
                match = _START.match(code, position)
                assign = None if match else _ASSIGNED.match(code, position)
                if not match and not assign:
                    return [row]
                arguments, end = _literal(code, (match or assign).end())
                suffix = (_END if match else re.compile(
                    r'\s*\)\s*;\s*text\(\s*' + re.escape(assign[1]) + r'\s*\)\s*;?'
                )).match(code, end)
                if not suffix:
                    return [row]
                calls.append((match[1] if match else assign[2], arguments))
                position = suffix.end()
            results = _results(output)
    except (ValueError, RecursionError):
        return [row]
    if not calls:
        return [row]
    if len(results) != len(calls):
        return [row]
    projected = []
    for index, (name, arguments) in enumerate(calls):
        result = results[index]
        code = result.get('exit_code')
        code = code if isinstance(code, int) and not isinstance(code, bool) else None
        child_attrs = {key: value for key, value in attrs.items() if not any(part in key for part in ('tool.', 'command', 'exit', 'error'))}
        child_attrs['gen_ai.client.tool.input'] = arguments
        child_attrs['reflect.tool.wrapper_index'] = index
        if batch and len(calls) > 1:
            child_attrs['reflect.tool.parallel_batch'] = True
        if code is not None:
            child_attrs['process.exit.code'] = code
        projected.append({**row, 'tool_name': name, 'raw_attrs_json': child_attrs,
                          'input_preview_redacted': json.dumps(arguments),
                          'output_preview_redacted': json.dumps(result) if result else None,
                          'status': 'error' if result.get('isError') is True or code not in (None, 0) else
                                    'ok' if code == 0 or result.get('isError') is False else 'unknown',
                          'wrapper_index': index})
    return projected


def skill_invocation_name(attrs: dict, tool_name: str) -> str:
    """Read an explicitly invoked package name without resolving its origin."""
    name = str(tool_name).lower().rsplit('__', 1)[-1].rsplit('.', 1)[-1]
    if name not in {'skill', 'invoke_skill', 'use_skill'}:
        return ''
    payload = _object(attrs.get('gen_ai.client.tool.input') or attrs.get('tool.input'))
    named = payload.get('skill') or attrs.get('gen_ai.client.skill.name') or attrs.get('skill.name')
    return named.strip() if isinstance(named, str) else ''


def skill_read_paths(attrs: dict, tool_name: str) -> list[tuple[str, bool]]:
    """Explicit read paths and whether a command result covers that read alone."""
    payload = _object(attrs.get('gen_ai.client.tool.input'))
    path = attrs.get('gen_ai.client.file_path') or payload.get('file_path') or payload.get('path')
    name = str(tool_name).lower().rsplit('__', 1)[-1]
    if 'read' in name and isinstance(path, str) and PurePosixPath(path).name == 'SKILL.md':
        return [(path, True)]
    command = attrs.get('gen_ai.client.command') or attrs.get('command') or attrs.get('shell.command') or payload.get('cmd') or payload.get('command')
    if name not in {'exec', 'exec_command', 'bash', 'shell'} or not isinstance(command, str) or len(command) > 32768 or any(t in command for t in ('<', '>', '$', '`')):
        return []
    # Shell quoting can split SKILL.md but cannot introduce missing letters.
    if "SKILL.md" not in command and any(char not in command for char in "SKIL.md"):
        return []
    try:
        lexer = shlex.shlex(command, posix=True, punctuation_chars=';&|\n')
        lexer.whitespace = ' \t\r'
        lexer.whitespace_split = True
        tokens = list(lexer)
    except ValueError:
        return []
    segments, current = [], []
    for token in tokens:
        if token and all(char in ';&|\n' for char in token):
            if current:
                segments.append(current)
                current = []
        else:
            current.append(token)
    if current:
        segments.append(current)
    reads = []
    for segment in segments:
        reader = PurePosixPath(segment[0]).name
        operands = segment[1:]
        if reader == 'sed':
            # Only literal range-print scripts establish a read. Editing and
            # arbitrary sed programs can succeed without delivering the file.
            if len(operands) < 3 or operands[0] not in {'-n', '--quiet', '--silent'}:
                continue
            if not re.fullmatch(r'\d+(?:,\d+)?p', operands[1]):
                continue
            operands = operands[2:]
            if operands[0] == '--':
                operands = operands[1:]
            if any(token.startswith('-') for token in operands):
                continue
        elif reader not in {'cat', 'head', 'tail', 'bat'}:
            continue
        reads.extend((token, len(segments) == 1) for token in operands
                     if PurePosixPath(token).name == 'SKILL.md' and not token.startswith('-'))
    return reads


def resolve_skill_path(path: str, attrs: dict, workspace: str) -> str:
    """Resolve captured relative paths against the invocation directory first."""
    if not path:
        return ''
    candidate = Path(path).expanduser()
    if not candidate.is_absolute():
        payload = _object(attrs.get('gen_ai.client.tool.input'))
        directory = payload.get('workdir') or attrs.get('gen_ai.client.cwd') or workspace
        if not directory or not Path(str(directory)).expanduser().is_absolute():
            return ''
        candidate = Path(str(directory)).expanduser() / candidate
    return str(candidate.resolve())
