"""Independent artwork ledgers, already weighted by their own task snapshots.

The SKU's original business line does not reclassify a later request. Consumers
must use these providers' line filters and must not multiply their sets again.
"""
from listing.services import artwork_additional, artwork_revised_work


def contribution_cards(*, start_dt, next_dt, designer="", business_line="", strict=False, db=None):
    kwargs = dict(start_dt=start_dt, next_dt=next_dt, designer=designer,
                  business_line=business_line, strict=strict, db=db)
    result = {}
    for provider in (artwork_revised_work, artwork_additional):
        for name, cards in provider.contribution_cards(**kwargs).items():
            result.setdefault(name, []).extend(cards)
    return result
