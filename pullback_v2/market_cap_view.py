"""Current market-cap presentation, independent of the frozen detector rank."""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

GROUPS = ('large', 'mid', 'small')


def rules():
    value = json.loads((Path(__file__).resolve().parents[1] / 'pullback_v2_view.json').read_text(encoding='utf-8'))
    if (value['version'] != 'market-cap-groups-v1' or type(value['maximum_per_group']) is not int
            or not 1 <= value['maximum_per_group'] <= 20
            or any(type(value[key]) not in (int, float) or not math.isfinite(value[key]) for key in ['mid_min_usd', 'large_min_usd'])
            or not 0 < value['mid_min_usd'] < value['large_min_usd']):
        raise ValueError('Invalid market-cap display rules')
    return value


def rules_hash():
    return hashlib.sha256(json.dumps(rules(), sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def valid_cap(value):
    if isinstance(value, bool):
        return None
    try:
        cap = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return cap if math.isfinite(cap) and cap > 0 else None


def group_for(cap, policy):
    return 'large' if cap >= policy['large_min_usd'] else 'mid' if cap >= policy['mid_min_usd'] else 'small'


def select_groups(ranked, metadata):
    """Use every deduplicated detection, not just the old top twenty.

    Rank/Selected remain the frozen baseline's fields. Only CapGroup/CapRank
    describe this display; subjective reviews still use snapshot ID + ticker.
    """
    policy = rules()
    groups = {group: [] for group in GROUPS}
    unknown = 0
    seen = set()
    for row in ranked:
        ticker = row['Ticker']
        if ticker in seen:
            raise ValueError('Market-cap selection requires deduplicated candidates')
        seen.add(ticker)
        cap = valid_cap(metadata.get('entries', {}).get(ticker, {}).get('market_cap_usd'))
        if cap is None:
            unknown += 1
            continue
        groups[group_for(cap, policy)].append({**row, 'MarketCapUSD': cap})
    selected, counts = [], {}
    for group in GROUPS:
        rows = sorted(groups[group], key=lambda row: (-row['MarketCapUSD'], row['Ticker']))
        chosen = rows[:policy['maximum_per_group']]
        counts[group] = {'eligible': len(rows), 'selected': len(chosen)}
        selected.extend({**row, 'CapGroup': group, 'CapRank': i} for i, row in enumerate(chosen, 1))
    view = dict(rules=policy, rules_hash=rules_hash(), groups=counts, unknown_count=unknown,
                source_candidates=len(ranked), metadata_date=metadata.get('fetched_at_utc', ''))
    return selected, view


def validate_snapshot(snapshot):
    """Reject malformed groups before publishing, including false empty days."""
    cards = snapshot['selected']
    if len({card['Ticker'] for card in cards}) != len(cards):
        raise ValueError('Duplicate selected cards')
    view = snapshot.get('display_selection')
    if view is None:  # Existing historical snapshots keep their original view.
        if len(cards) > 20:
            raise ValueError('Excessive legacy selected cards')
        return
    if view.get('rules') != rules() or view.get('rules_hash') != rules_hash():
        raise ValueError('Display rules do not match this release')
    limit = view['rules']['maximum_per_group']
    if len(cards) > limit * len(GROUPS):
        raise ValueError('Excessive market-cap selected cards')
    counts = view['groups']
    numbers = [view['unknown_count'], view['source_candidates']]
    numbers += [counts[group][key] for group in GROUPS for key in ['eligible', 'selected']]
    if any(type(number) is not int or number < 0 for number in numbers):
        raise ValueError('Invalid market-cap coverage counts')
    if (sum(counts[group]['eligible'] for group in GROUPS) + view['unknown_count'] != view['source_candidates']
            or view['source_candidates'] != snapshot['candidates']):
        raise ValueError('Market-cap coverage does not match candidate pool')
    if view['source_candidates'] > 0 and not cards:
        raise ValueError('Candidates exist but market caps are unavailable; retain previous results')
    expected = []
    for group in GROUPS:
        rows = [card for card in cards if card.get('CapGroup') == group]
        if len(rows) != min(counts[group]['eligible'], limit) or len(rows) != counts[group]['selected']:
            raise ValueError('Inconsistent group quota')
        previous = None
        for rank, card in enumerate(rows, 1):
            cap = valid_cap(card.get('market_cap_usd'))
            if cap is None or group_for(cap, view['rules']) != group or card.get('CapRank') != rank:
                raise ValueError('Invalid market-cap group or rank')
            key = (-cap, card['Ticker'])
            if previous is not None and previous > key:
                raise ValueError('Cards are not in market-cap order')
            previous = key
        expected.extend(rows)
    if expected != cards:
        raise ValueError('Invalid group order')
