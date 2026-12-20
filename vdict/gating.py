"""Deterministic, inspectable text gate; it does not judge general semantics."""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

VERSION = 'numeric-equivalence-v3'
POLICIES = ('equivalent', 'warn', 'strict')
DIGITS = dict(zip('零〇一二两三四五六七八九', '001223456789'))
NUMBER = r'[0-9零〇一二两三四五六七八九十百千万亿]+'
TOKEN = re.compile(rf'(?:百分之)?[+＋\-−负正]?{NUMBER}(?:[,，][0-9]{{3}})*(?:[.点][0-9零〇一二两三四五六七八九]+)?(?:\s*(?:%|％|元|块|年|月|日|号|点|时|分|秒|天|周|种|个|条|次|页|本|人|件|米|公斤))?')
SUFFIX = re.compile(r'(?:%|％|元|块|年|月|日|号|点|时|分|秒|天|周|种|个|条|次|页|本|人|件|米|公斤)$')


def chinese_integer(value):
    value = value.replace('两', '二').replace('〇', '零')
    for unit, scale in (('亿', 100000000), ('万', 10000)):
        if unit in value:
            if value.count(unit) != 1: raise ValueError()
            left, right = value.split(unit)
            if not left: raise ValueError()
            # 一万二 / 一亿二 have ambiguous spoken place values. Never guess.
            if right and right[0] != '零' and not any(c in right for c in '十百千万'):
                raise ValueError()
            return chinese_integer(left) * scale + (chinese_integer(right) if right else 0)
    if not any(c in value for c in '十百千'):
        return int(''.join(DIGITS.get(c, c) for c in value))
    # Only standard descending place units, rejecting colloquial/malformed guesses.
    total, pending, previous = 0, '', 10000
    for char in value:
        if char in '十百千':
            place = {'十': 10, '百': 100, '千': 1000}[char]
            if place >= previous or (not pending and total) or len(pending.lstrip('0')) > 1:
                raise ValueError()
            total += int(pending or '1') * place
            pending, previous = '', place
        else:
            pending += DIGITS.get(char, char)
    if pending:
        if len(pending.lstrip('0')) > 1 or (previous > 10 and not pending.startswith('0')):
            raise ValueError()
        total += int(pending)
    return total


def numeric_mentions(text):
    rows = []
    for match in TOKEN.finditer(text or ''):
        token = re.sub(r'\s+', '', match.group())
        suffix = SUFFIX.search(token)
        unit = suffix.group() if suffix else ''
        body = token[:-len(unit)] if unit else token
        prefix = text[max(0, match.start()-2):match.start()]
        if len(body) == 1 and body in DIGITS and not unit and not prefix.endswith(('周', '星期', '第')):
            continue
        percent = body.startswith('百分之')
        body = body.removeprefix('百分之')
        sign = ''
        if body.startswith(('-', '−', '负', '+', '＋', '正')):
            sign = '-' if body[0] in '-−负' else '+'
            body = body[1:]
        unit = '%' if percent or unit in ('%', '％') else '元' if unit == '块' else unit
        try:
            normalized = body.replace('，', ',')
            if ',' in normalized:
                if not re.fullmatch(r'[0-9]{1,3}(?:,[0-9]{3})+(?:\.[0-9]+)?', normalized): raise ValueError()
                normalized = normalized.replace(',', '')
            parts = re.split(r'[.点]', normalized)
            digits = ''.join(DIGITS.get(c, c) for c in parts[0])
            identifier = bool(re.search(r'(?:版本|version|[vV])\s*$', text[max(0, match.start()-12):match.start()], re.I)) or (match.end() < len(text) and text[match.end()] == '.') or (match.start() > 0 and text[match.start()-1] == '.')
            if identifier:
                normalized = 'identifier:' + sign + ''.join(DIGITS.get(c, c) for c in body)
            elif digits.isascii() and digits.isdigit() and len(digits) > 1 and digits.startswith('0'):
                # Codes and leading zero identifiers keep their literal digit sequence.
                normalized = 'identifier:' + sign + digits + ('.' + parts[1] if len(parts) > 1 else '')
            else:
                integer = chinese_integer(parts[0])
                fraction = ''.join(DIGITS.get(c, c) for c in parts[1]) if len(parts) > 1 else ''
                normalized = format(Decimal(sign + str(integer) + ('.' + fraction if fraction else '')).normalize(), 'f')
        except (ValueError, KeyError, InvalidOperation):
            normalized = 'literal:' + sign + body
        rows.append({'token': token, 'value': normalized, 'unit': unit})
    return rows


def evaluate(raw, candidate, terms=(), policy='equivalent'):
    if policy not in POLICIES: raise ValueError('numeric_guard 无效')
    checks = []
    def check(name, reason, passed, **details):
        checks.append({'name': name, 'reason': reason if not passed else None,
                       'status': 'pass' if passed else 'block', **details})
    check('output_present', 'empty_output', isinstance(candidate, str) and bool(candidate.strip()))
    candidate = candidate or ''
    check('structure', 'structured_output_added', not (candidate.lstrip().startswith(('{', '[', '```')) and not raw.lstrip().startswith(('{', '[', '```'))))
    check('labels', 'label_structure_added', not (re.search(r'[:：]\s*(?:\n|$)', candidate) and not re.search(r'[:：]\s*(?:\n|$)', raw)))
    missing = [x for x in re.findall(r'(?:发给|交给|给)(我们|你们|他们|我|你|他|她)', raw) if x not in candidate]
    check('recipients', 'recipient_changed', not missing, missing=missing)
    before, after = numeric_mentions(raw), numeric_mentions(candidate)
    if policy == 'strict':
        same = [x['token'] for x in before] == [x['token'] for x in after]
    else:
        same = [(x['value'], x['unit']) for x in before] == [(x['value'], x['unit']) for x in after]
    check('numbers', 'numeric_changed', same, policy=policy, before=before, after=after)
    if not same and policy == 'warn': checks[-1]['status'] = 'warning'
    missing = [term for term in terms if term and term in raw and term not in candidate]
    check('protected_terms', 'protected_term_changed', not missing, missing=missing)
    reason = next((x['reason'] for x in checks if x['status'] == 'block'), None)
    return {'version': VERSION, 'numeric_policy': policy, 'decision': 'block' if reason else 'pass',
            'reason': reason, 'checks': checks,
            'limits': '只校验明确结构、收件人、数字和配置术语；否定和一般语义主要依赖提示词，不保证正确。'}
