from datetime import timedelta

from django.db import models
from django.utils.translation import gettext_lazy as _
from django.utils import timezone


class MacroSnapshot(models.Model):
    """Daily/monthly macro data snapshot."""
    date = models.DateField(_('Date'), unique=True, db_index=True)
    fxcm_usdollar = models.DecimalField(
        _('Dow Jones FXCM US Dollar Index Basket'),
        max_digits=10, decimal_places=4, null=True, blank=True,
        help_text=_(
            "TuShare USDOLLAR.FXCM (legacy code USDOLLAR): the Dow Jones FXCM Dollar Index "
            "Basket, NOT the ICE DXY. Renamed from dxy in #154 because the old name claimed an "
            "instrument this column never held. Per-row provenance is recorded in "
            "metadata.fx_quote_sources['fxcm_usdollar']. NULL for all 12 months of 2010 is "
            "expected: no integrated source covers that year (probed 2026-12-08)."
        ),
    )
    cny_usd = models.DecimalField(_('CNY/USD'), max_digits=10, decimal_places=4, null=True, blank=True)
    cn6m_yield = models.DecimalField(_('China 6M Yield'), max_digits=8, decimal_places=4, null=True, blank=True)
    cn1y_yield = models.DecimalField(_('China 1Y Yield'), max_digits=8, decimal_places=4, null=True, blank=True)
    cn3y_yield = models.DecimalField(_('China 3Y Yield'), max_digits=8, decimal_places=4, null=True, blank=True)
    cn5y_yield = models.DecimalField(_('China 5Y Yield'), max_digits=8, decimal_places=4, null=True, blank=True)
    cn7y_yield = models.DecimalField(_('China 7Y Yield'), max_digits=8, decimal_places=4, null=True, blank=True)
    cn10y_yield = models.DecimalField(_('China 10Y Yield'), max_digits=8, decimal_places=4, null=True, blank=True)
    cn30y_yield = models.DecimalField(_('China 30Y Yield'), max_digits=8, decimal_places=4, null=True, blank=True)
    pmi_manufacturing = models.DecimalField(_('PMI Manufacturing'), max_digits=7, decimal_places=3, null=True, blank=True)
    pmi_non_manufacturing = models.DecimalField(_('PMI Non-Manufacturing: Business Activity (pmi020100)'), max_digits=7, decimal_places=3, null=True, blank=True)
    cpi_yoy = models.DecimalField(_('CPI YoY'), max_digits=7, decimal_places=3, null=True, blank=True)
    ppi_yoy = models.DecimalField(_('PPI YoY'), max_digits=7, decimal_places=3, null=True, blank=True)
    metadata = models.JSONField(_('Metadata'), default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _('Macro Snapshot')
        verbose_name_plural = _('Macro Snapshots')
        ordering = ['-date']


class MarketContext(models.Model):
    class MacroPhase(models.TextChoices):
        RECOVERY = 'RECOVERY', _('Recovery')
        OVERHEAT = 'OVERHEAT', _('Overheat')
        STAGFLATION = 'STAGFLATION', _('Stagflation')
        RECESSION = 'RECESSION', _('Recession')

    context_key = models.CharField(_('Context Key'), max_length=50, default='current', db_index=True)
    macro_phase = models.CharField(_('Macro Phase'), max_length=20, choices=MacroPhase.choices, db_index=True)
    event_tag = models.CharField(_('Event Tag'), max_length=100, blank=True, db_index=True)
    is_active = models.BooleanField(_('Is Active'), default=True, db_index=True)
    starts_at = models.DateField(_('Starts At'))
    ends_at = models.DateField(_('Ends At'), null=True, blank=True)
    notes = models.TextField(_('Notes'), blank=True)
    metadata = models.JSONField(_('Metadata'), default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _('Market Context')
        verbose_name_plural = _('Market Contexts')
        ordering = ['-starts_at', '-updated_at']
        indexes = [
            models.Index(fields=['context_key', 'is_active']),
            models.Index(fields=['macro_phase', 'is_active']),
        ]


def release_lag_days(field: str) -> int:
    """Calendar-day publication lag for one macro series, or the conservative fallback.

    The fallback exists so a new field cannot silently become "published today": an unknown
    series gets the old 35-day lag, which is too slow but never too fast.
    """
    from django.conf import settings

    configured = getattr(settings, 'MACRO_RELEASE_LAG_DAYS', {}) or {}
    try:
        return int(configured.get(field, settings.MACRO_PUBLICATION_LAG_DAYS_FALLBACK))
    except (TypeError, ValueError):
        return int(settings.MACRO_PUBLICATION_LAG_DAYS_FALLBACK)


def macro_freshness(as_of=None, *, max_age_days: int = 45) -> dict:
    """The newest snapshot's date, its age, and whether it is too old to trust.

    The dataset sat still from 2026-06 to 2026-10 while every consumer kept reading it;
    this helper is what a check or a page calls to make that visible instead of silent.
    """
    from datetime import date

    newest = MacroSnapshot.objects.order_by('-date').values_list('date', flat=True).first()
    today = as_of or timezone.localdate()
    if newest is None:
        return {'latest': None, 'age_days': None, 'stale': True, 'max_age_days': max_age_days}
    age_days = (today - newest).days
    return {
        'latest': newest.isoformat(), 'age_days': age_days,
        'stale': age_days > max_age_days, 'max_age_days': max_age_days,
    }


def macro_month_alignment(rows, *, today, start=None):
    """Rows whose recorded data month disagrees with the row, or whose values are overdue.

    Owner ruling: ``MacroSnapshot.date`` is the month the data belongs to (lag-0); the
    publication delay is expressed only by ``release_lag_days``. The live sync records
    ``metadata['month']`` (``YYYYMM``) and ``metadata['field_months']``
    (``{field: YYYYMM}`` for every populated series), and this check treats those two
    keys as the source of truth:

    * ``month_key_mismatch`` -- ``metadata['month']`` is missing or differs from the row's
      ``YYYYMM``. A row that cannot name its own month cannot be trusted either way, so
      its per-field months are not judged.
    * ``field_month_mismatch`` -- on a row whose ``metadata['month']`` agrees, every
      populated PMI/CPI/PPI column must be recorded in ``metadata['field_months']`` and
      equal the row month. Yield (``cn*_yield``) and FX columns are intra-month series
      outside that contract: they are checked only when they do appear in
      ``field_months``, and their absence is not a violation.
    * ``release_overdue`` -- a lagged value is still NULL after
      ``date + release_lag_days(field)`` has passed. This is the critical class: it
      separates "not published yet" from "the publication window closed and the value
      never arrived".

    Pure function: ``rows`` are dicts of ``date``, the macro value fields and
    ``metadata``; the function sorts them itself. Returns ``{}`` when all three checks
    are clean.

    ``start`` scopes the check to the lag-0 era: rows before it were written under the
    old convention (and back to 2010 by other paths), so judging them by this invariant
    would report hundreds of historical rows instead of the drift that matters.
    """
    from apps.macro.providers import CRITICAL_MACRO_FIELDS, MACRO_FIELDS

    # CRITICAL_MACRO_FIELDS carries five series and stops at cpi_yoy; ppi_yoy is the other
    # lagged monthly release the sync writes, so it is judged on the same terms.
    lagged_fields = [*CRITICAL_MACRO_FIELDS, 'ppi_yoy']
    month_key_mismatch = {}
    field_month_mismatch = {}
    release_overdue = {}
    for row in sorted(rows, key=lambda item: item['date']):
        day = row['date']
        if start is not None and day < start:
            continue
        metadata = row.get('metadata') or {}
        expected_month = day.strftime('%Y%m')
        recorded_month = metadata.get('month')
        month_agrees = recorded_month == expected_month
        if not month_agrees:
            month_key_mismatch[day.isoformat()] = {
                'expected': expected_month,
                'recorded': recorded_month,
            }
        field_months = metadata.get('field_months') or {}
        if month_agrees:
            for field_name in MACRO_FIELDS:
                if row.get(field_name) is None:
                    continue
                optional = field_name in {'fxcm_usdollar', 'cny_usd'} or (
                    field_name.startswith('cn') and field_name.endswith('_yield')
                )
                if optional and field_name not in field_months:
                    continue
                if field_months.get(field_name) != expected_month:
                    field_month_mismatch[f'{day.isoformat()}:{field_name}'] = {
                        'expected': expected_month,
                        'recorded': field_months.get(field_name),
                    }
        for field_name in lagged_fields:
            if row.get(field_name) is not None:
                continue
            lag = release_lag_days(field_name)
            if day + timedelta(days=lag) <= today:
                release_overdue[f'{day.isoformat()}:{field_name}'] = {'lag_days': lag}
    result = {}
    if month_key_mismatch:
        result['month_key_mismatch'] = month_key_mismatch
    if field_month_mismatch:
        result['field_month_mismatch'] = field_month_mismatch
    if release_overdue:
        result['release_overdue'] = release_overdue
    return result


def macro_column_outage(fields, *, consecutive: int = 3, as_of=None) -> dict:
    """Fields that are NULL on every one of the newest ``consecutive`` *due* snapshots.

    ``macro_freshness`` answers "how old is the newest row"; a row can keep arriving every
    month while a column inside it has stopped. This is the column-level counterpart, and
    it returns ``{field: newest_metadata}`` so a caller can name the recorded cause.

    Rows are lag-0: the newest row is legally NULL on a lagged series until
    ``date + release_lag_days(field)`` has passed, so each field is judged only on rows
    whose publication date has arrived. A field with fewer than ``consecutive`` due rows
    is skipped -- it cannot establish a trend yet (conservative).
    """
    today = as_of or timezone.localdate()
    rows = list(
        MacroSnapshot.objects.order_by('-date').values('date', 'metadata', *fields)
        [:consecutive + 4]
    )
    dark = {}
    for field in fields:
        lag = release_lag_days(field)
        due_rows = [row for row in rows if row['date'] + timedelta(days=lag) <= today]
        if len(due_rows) < consecutive:
            continue
        if all(row[field] is None for row in due_rows[:consecutive]):
            dark[field] = (rows[0]['metadata'] or {})
    return dark
