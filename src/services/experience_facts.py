"""Evidence-based projections for the existing six UI styles; no personal defaults."""
from decimal import Decimal


def flow_links(rows):
    links = {}
    for row in rows:
        if row['value'] is not None and row['value'] > 0:
            key = (row['platform'], row['category'])
            links[key] = links.get(key, Decimal(0)) + row['value']
    return [(platform, category, value) for (platform, category), value in sorted(links.items())]


def known_net(data):
    assets, debt = data['institutions'], data['liabilities']
    if assets['known'] != assets['accounts'] or debt['known'] != debt['accounts']:
        return None
    if assets['total'] is None or debt['total'] is None:
        return None
    return assets['total'] - debt['total']


def cash_scenario(data, fraction):
    """Illustration bounded by known cash, not a policy-approved recommendation."""
    cash_rows = [r for r in data['assets']['rows'] if r['subtype'] in ('现金', '活期存款')]
    if not cash_rows or any(r['value'] is None for r in cash_rows):
        return None
    if known_net(data) is None:
        return None
    cash = sum((r['value'] for r in cash_rows), Decimal(0))
    return min(data['liabilities']['total'], cash * Decimal(fraction) / 100)
