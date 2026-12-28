# Copies Deal Tracker fields from opportunities onto their organization.
# Organizations became the tracked record (Nov 2026); opportunities remain only as imported backing rows.
# Works with live or historical (migration) models: it only reads and sets attributes.

TEXT = {'record_type': 100, 'segment': 200, 'market': 200, 'tier': 60, 'instrument': 100, 'location_label': 300,
        'legacy_lead': 200, 'legacy_support': 500}
JOINED = {'project_site': 4000, 'next_step': 5000, 'notes': 10000}


def join(values, limit):
    parts = []
    for value in values:
        value = (value or '').strip()
        # Skip text already present, so re-importing the same rows never duplicates it.
        if value and not any(value in part for part in parts):
            parts.append(value)
    return '\n\n'.join(parts)[:limit]


def promote(organization, opportunities, take_stage):
    """Fill the organization's blank Deal Tracker fields from its opportunities (oldest first).
    Free-text fields are combined. Returns the support user ids to add."""
    support = set()
    for field, limit in TEXT.items():
        if not getattr(organization, field):
            value = next((getattr(o, field) for o in opportunities if getattr(o, field)), '')
            setattr(organization, field, value[:limit])
    for field, limit in JOINED.items():
        setattr(organization, field, join([getattr(organization, field)] + [getattr(o, field) for o in opportunities], limit))
    if organization.lead_id is None:
        organization.lead_id = next((o.lead_id for o in opportunities if o.lead_id), None)
    if organization.follow_up_date is None:
        organization.follow_up_date = min((o.follow_up_date for o in opportunities if o.follow_up_date), default=None)
    if organization.latitude is None:
        located = next((o for o in opportunities if o.latitude is not None), None)
        if located:
            organization.latitude, organization.longitude = located.latitude, located.longitude
    if take_stage and opportunities:
        organization.stage_id = opportunities[0].stage_id
    legacy = {}
    for o in opportunities:
        for key, value in (o.legacy_fields or {}).items():
            legacy.setdefault(key, value)
    legacy.update(organization.legacy_fields or {})
    organization.legacy_fields = legacy
    for o in opportunities:
        support.update(u.pk for u in o.support.all())  # Uses prefetched support when the caller loaded it.
    return support
