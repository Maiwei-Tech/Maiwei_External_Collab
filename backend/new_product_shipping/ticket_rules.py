"""Australia draft dispatch: keep product groups whole and avoid light tail tickets."""
from decimal import Decimal, ROUND_CEILING
from math import ceil

AU_TARGET_NAMES = 5
AU_MAX_NAMES = 8
AU_MIN_GRAMS = Decimal('10000')


def group_weight(rows):
    return sum((Decimal(str(row.get('unit_weight_g') or 0)) * row['quantity'] for row in rows), Decimal(0))


def australia_batches(groups):
    weights = {name: group_weight(rows) for name, rows in groups.items()}
    count = max(ceil(len(groups) / AU_MAX_NAMES),
                min(ceil(len(groups) / AU_TARGET_NAMES), max(1, int(sum(weights.values()) // AU_MIN_GRAMS))))
    batches = [[] for _ in range(count)]
    totals = [Decimal(0)] * count
    
    for name in sorted(groups, key=lambda name: (-weights[name], name)):
        index = min((index for index in range(count) if len(batches[index]) < AU_MAX_NAMES),
                    key=lambda index: (totals[index], len(batches[index]), index))
        batches[index].append(name)
        totals[index] += weights[name]
    
    for target in sorted(range(count), key=lambda index: totals[index]):
        while totals[target] < AU_MIN_GRAMS:
            options = []
            for donor in range(count):
                if donor == target or totals[donor] < AU_MIN_GRAMS:
                    continue
                for name in batches[donor]:
                    exchanges = [None] if len(batches[target]) < AU_MAX_NAMES and len(batches[donor]) > 1 else []
                    exchanges += batches[target]
                    for old in exchanges:
                        gain = weights[name] - (weights[old] if old is not None else 0)
                        if gain > 0 and totals[donor] - gain >= AU_MIN_GRAMS:
                            options.append((abs(totals[target] + gain - AU_MIN_GRAMS), donor, name, old, gain))
            if not options:
                break
            _, donor, name, old, gain = min(options, key=lambda option: (option[0], option[1], option[2], option[3] or ''))
            batches[donor].remove(name)
            batches[target].append(name)
            if old is not None:
                batches[target].remove(old)
                batches[donor].append(old)
            totals[target] += gain
            totals[donor] -= gain
    return [sorted(batch) for batch in batches if batch]


def ticket_metrics(items, australia=False):
    missing = sorted({row['sku'] for row in items if row.get('unit_weight_g') is None})
    grams = group_weight(items)
    volume = None if any(row.get('volume_weight_kg') is None for row in items) else sum(
        row['quantity'] * row['volume_weight_kg'] for row in items)
    weight = None if missing else float(grams / 1000)
    ready = not australia or (not missing and grams >= AU_MIN_GRAMS)
    gap = max(Decimal(0), AU_MIN_GRAMS - grams) if australia and not missing else None
    gap_kg = None if gap is None else float((gap / 1000).quantize(Decimal('0.001'), rounding=ROUND_CEILING))
    note = '' if ready else ('实重估算待核对，请补全毛重资料' if missing else
                            f'澳洲每票实重估算至少10kg，还差{gap_kg:.3f}kg；请凑货或调整本次件数后重新预览')
    return dict(volume_weight_kg=None if volume is None else round(volume, 3),
                estimated_chargeable_weight_kg=None if weight is None or volume is None else round(max(weight, volume), 3),
                dispatch_ready=ready, dispatch_note=note,
                minimum_weight_kg=10 if australia else None,
                weight_gap_kg=gap_kg)
