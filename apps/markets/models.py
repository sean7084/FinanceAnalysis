from django.db import models
from django.utils.translation import gettext_lazy as _

class Market(models.Model):
    """
    Represents a financial market or exchange.
    e.g., SSE (Shanghai), SZSE (Shenzhen), HKEX (Hong Kong)
    """
    code = models.CharField(_("Market Code"), max_length=20, unique=True)
    name = models.CharField(_("Market Name"), max_length=100)

    class Meta:
        verbose_name = _("Market")
        verbose_name_plural = _("Markets")

    def __str__(self):
        return self.name

class Asset(models.Model):
    """
    Represents a financial asset, such as a stock or fund.
    """
    class ListingStatus(models.TextChoices):
        ACTIVE = 'A', _('Active')
        DELISTED = 'D', _('Delisted')

    market = models.ForeignKey(Market, on_delete=models.CASCADE, related_name='assets', verbose_name=_("Market"))
    symbol = models.CharField(_("Symbol"), max_length=20, help_text=_("e.g., 600519"))
    ts_code = models.CharField(_("Tushare Code"), max_length=30, unique=True, help_text=_("e.g., 600519.SH"))
    name = models.CharField(_("Asset Name"), max_length=255)
    listing_status = models.CharField(
        _("Listing Status"),
        max_length=1,
        choices=ListingStatus.choices,
        default=ListingStatus.ACTIVE
    )
    list_date = models.DateField(
        _("List Date"),
        null=True,
        blank=True,
        help_text=_("IPO/listing date from TuShare stock_basic")
    )
    delist_date = models.DateField(
        _("Delist Date"),
        null=True,
        blank=True,
        help_text=_("Delisting date from TuShare stock_basic")
    )
    membership_tags = models.JSONField(
        _("Membership Tags"),
        default=list,
        blank=True,
        help_text=_("Current benchmark/index memberships, e.g. CSI500."),
    )

    class Meta:
        verbose_name = _("Asset")
        verbose_name_plural = _("Assets")
        unique_together = ('market', 'symbol')

    def __str__(self):
        return f"{self.name} ({self.ts_code})"


class ExchangeTradingCalendar(models.Model):
    """
    Stores official exchange trading days sourced from TuShare trade_cal.
    """
    exchange_code = models.CharField(_("Exchange Code"), max_length=10, db_index=True)
    trade_date = models.DateField(_("Trade Date"), db_index=True)
    is_open = models.BooleanField(_("Is Open"), default=True, db_index=True)
    source = models.CharField(_("Source"), max_length=50, default='tushare_trade_cal')

    class Meta:
        verbose_name = _("Exchange Trading Calendar")
        verbose_name_plural = _("Exchange Trading Calendars")
        ordering = ['exchange_code', '-trade_date']
        indexes = [
            models.Index(fields=['exchange_code', 'trade_date']),
        ]
        unique_together = ('exchange_code', 'trade_date')

    def __str__(self):
        return f"{self.exchange_code} on {self.trade_date}"


class AssetSuspension(models.Model):
    """
    Stores daily suspension data sourced from TuShare suspend_d.
    """
    asset = models.ForeignKey(
        Asset,
        on_delete=models.CASCADE,
        related_name='suspension_days',
        verbose_name=_("Asset"),
    )
    trade_date = models.DateField(_("Trade Date"), db_index=True)
    suspend_type = models.CharField(_("Suspend Type"), max_length=1, default='S')
    suspend_timing = models.CharField(_("Suspend Timing"), max_length=40, null=True, blank=True)
    is_full_day = models.BooleanField(_("Is Full Day Suspension"), default=False, db_index=True)
    source = models.CharField(_("Source"), max_length=50, default='tushare_suspend_d')

    class Meta:
        verbose_name = _("Asset Suspension")
        verbose_name_plural = _("Asset Suspensions")
        ordering = ['-trade_date', 'asset_id']
        indexes = [
            models.Index(fields=['asset', 'trade_date']),
            models.Index(fields=['trade_date', 'is_full_day']),
        ]
        unique_together = ('asset', 'trade_date')

    def __str__(self):
        return f"{self.asset.ts_code} suspension on {self.trade_date}"


class IndexMembership(models.Model):
    """
    Stores historical benchmark/index membership snapshots for an asset.
    """
    asset = models.ForeignKey(
        Asset,
        on_delete=models.CASCADE,
        related_name='index_memberships',
        verbose_name=_("Asset"),
    )
    index_code = models.CharField(_("Index Code"), max_length=20, db_index=True)
    index_name = models.CharField(_("Index Name"), max_length=100)
    trade_date = models.DateField(_("Trade Date"), db_index=True)
    weight = models.DecimalField(_("Weight"), max_digits=12, decimal_places=6, null=True, blank=True)
    source = models.CharField(_("Source"), max_length=50, default='tushare_index_weight')

    class Meta:
        verbose_name = _("Index Membership")
        verbose_name_plural = _("Index Membership")
        ordering = ['-trade_date', 'index_code', 'asset_id']
        indexes = [
            models.Index(fields=['index_code', 'trade_date']),
            models.Index(fields=['asset', 'index_code']),
        ]
        unique_together = ('asset', 'index_code', 'trade_date')

    def __str__(self):
        return f"{self.asset.ts_code} {self.index_code} {self.trade_date}"


class BenchmarkIndexDaily(models.Model):
    """
    Stores official daily benchmark index history used for backtest comparisons.
    """
    index_code = models.CharField(_("Index Code"), max_length=20, db_index=True)
    index_name = models.CharField(_("Index Name"), max_length=100)
    trade_date = models.DateField(_("Trade Date"), db_index=True)
    open = models.DecimalField(_("Open"), max_digits=12, decimal_places=4, null=True, blank=True)
    high = models.DecimalField(_("High"), max_digits=12, decimal_places=4, null=True, blank=True)
    low = models.DecimalField(_("Low"), max_digits=12, decimal_places=4, null=True, blank=True)
    close = models.DecimalField(_("Close"), max_digits=12, decimal_places=4)
    source = models.CharField(_("Source"), max_length=50, default='tushare_index_daily')

    class Meta:
        verbose_name = _("Benchmark Index Daily")
        verbose_name_plural = _("Benchmark Index Daily")
        ordering = ['-trade_date', 'index_code']
        indexes = [
            models.Index(fields=['index_code', 'trade_date']),
        ]
        unique_together = ('index_code', 'trade_date')

    def __str__(self):
        return f"{self.index_code} on {self.trade_date}"


class PointInTimeBenchmarkDaily(models.Model):
    """
    Stores the internal point-in-time union benchmark used by backtests.
    """
    benchmark_code = models.CharField(_("Benchmark Code"), max_length=40, db_index=True)
    benchmark_name = models.CharField(_("Benchmark Name"), max_length=120)
    trade_date = models.DateField(_("Trade Date"), db_index=True)
    daily_return = models.DecimalField(_("Daily Return"), max_digits=12, decimal_places=8, default=0)
    nav = models.DecimalField(_("Net Asset Value"), max_digits=20, decimal_places=8)
    constituent_count = models.PositiveIntegerField(_("Constituent Count"), default=0)
    overlap_count = models.PositiveIntegerField(_("Overlap Count"), default=0)
    weighting_method = models.CharField(_("Weighting Method"), max_length=60, default='free_float_market_cap')
    metadata = models.JSONField(_("Metadata"), default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("Point In Time Benchmark Daily")
        verbose_name_plural = _("Point In Time Benchmark Daily")
        ordering = ['-trade_date', 'benchmark_code']
        indexes = [
            models.Index(fields=['benchmark_code', 'trade_date']),
        ]
        unique_together = ('benchmark_code', 'trade_date')

    def __str__(self):
        return f"{self.benchmark_code} on {self.trade_date}"

class OHLCV(models.Model):
    """
    Stores daily Open, High, Low, Close, and Volume data for an asset.

    ``open``/``high``/``low``/``close``/``adj_close`` hold the forward-adjusted (qfq)
    price; ``raw_close`` holds the price that actually traded. See
    ``docs/reference/price-adjustment.md`` -- the adjusted columns are only
    self-consistent when every row of an asset shares one ``adj_factor`` basis.
    """
    asset = models.ForeignKey(Asset, on_delete=models.CASCADE, related_name='ohlcv_data', verbose_name=_("Asset"), db_index=False)
    date = models.DateField(_("Date"))
    open = models.DecimalField(_("Open"), max_digits=12, decimal_places=4)
    high = models.DecimalField(_("High"), max_digits=12, decimal_places=4)
    low = models.DecimalField(_("Low"), max_digits=12, decimal_places=4)
    close = models.DecimalField(_("Close"), max_digits=12, decimal_places=4,
                                help_text=_("Forward-adjusted (qfq) close, not the traded price."))
    adj_close = models.DecimalField(_("Adjusted Close"), max_digits=12, decimal_places=4,
                                    help_text=_("Equal to close under the qfq convention; retained for API compatibility."))
    volume = models.BigIntegerField(_("Volume"))
    amount = models.DecimalField(_("Amount"), max_digits=20, decimal_places=4,
                                 help_text=_("Turnover amount in 千元 (TuShare's raw unit). ETFDaily.amount is in 元: 1000x apart, do not join."))
    raw_close = models.DecimalField(
        _("Raw Close"), max_digits=12, decimal_places=4, null=True, blank=True,
        help_text=_("Unadjusted traded close. Null on rows written before this column existed."),
    )
    adj_factor = models.DecimalField(
        _("Adjustment Factor"), max_digits=12, decimal_places=6, null=True, blank=True,
        help_text=_("TuShare adj_factor for the session; close = raw_close * adj_factor / basis."),
    )

    class Meta:
        verbose_name = _("OHLCV Data")
        verbose_name_plural = _("OHLCV Data")
        ordering = ['-date']
        # unique_together below already indexes (asset, date); the extra date-only index
        # serves the two consumers that constrain date alone — the catch-up detector's
        # 60-session cross-section and the freshness probe's newest-date read. Measured
        # before adding in docs/reports/ohlcv-date-index-measurement-2026-12-07.md.
        indexes = [models.Index(fields=['date'], name='markets_ohlcv_date_idx')]
        unique_together = ('asset', 'date')

    def __str__(self):
        return f"{self.asset.ts_code} on {self.date}"


class AssetDailyBasic(models.Model):
    """Raw TuShare ``daily_basic`` row per asset and session.

    Stores the unmodified provider values so the derived factors layer can be
    re-materialized without re-pulling history. The Decimal columns are a superset
    of ``FUNDAMENTAL_DAILY_BASIC_COLUMNS``: the extra turnover / volume-ratio,
    PS and dividend-yield fields stay raw because re-fetching them later is
    quota-bounded. ``metadata`` carries provider annotations (e.g. trade date and
    source), mirroring the other raw snapshot models in ``apps.factors``.
    """
    asset = models.ForeignKey(
        Asset,
        on_delete=models.CASCADE,
        related_name='daily_basic_rows',
        verbose_name=_("Asset"),
    )
    date = models.DateField(_("Date"), db_index=True)
    close = models.DecimalField(_("Close"), max_digits=12, decimal_places=4, null=True, blank=True)
    turnover_rate = models.DecimalField(_("Turnover Rate"), max_digits=12, decimal_places=4, null=True, blank=True)
    turnover_rate_f = models.DecimalField(_("Free Float Turnover Rate"), max_digits=12, decimal_places=4, null=True, blank=True)
    volume_ratio = models.DecimalField(_("Volume Ratio"), max_digits=12, decimal_places=4, null=True, blank=True)
    pe = models.DecimalField(_("PE"), max_digits=12, decimal_places=4, null=True, blank=True)
    pe_ttm = models.DecimalField(_("PE TTM"), max_digits=12, decimal_places=4, null=True, blank=True)
    pb = models.DecimalField(_("PB"), max_digits=12, decimal_places=4, null=True, blank=True)
    ps = models.DecimalField(_("PS"), max_digits=12, decimal_places=4, null=True, blank=True)
    ps_ttm = models.DecimalField(_("PS TTM"), max_digits=12, decimal_places=4, null=True, blank=True)
    dv_ratio = models.DecimalField(_("Dividend Yield"), max_digits=12, decimal_places=4, null=True, blank=True)
    dv_ttm = models.DecimalField(_("Dividend Yield TTM"), max_digits=12, decimal_places=4, null=True, blank=True)
    total_share = models.DecimalField(_("Total Share"), max_digits=20, decimal_places=4, null=True, blank=True)
    float_share = models.DecimalField(_("Float Share"), max_digits=20, decimal_places=4, null=True, blank=True)
    free_share = models.DecimalField(_("Free Float Share"), max_digits=20, decimal_places=4, null=True, blank=True)
    total_mv = models.DecimalField(_("Total Market Value"), max_digits=20, decimal_places=4, null=True, blank=True)
    circ_mv = models.DecimalField(_("Circulating Market Value"), max_digits=20, decimal_places=4, null=True, blank=True)
    metadata = models.JSONField(_("Metadata"), default=dict, blank=True)

    class Meta:
        verbose_name = _("Asset Daily Basic")
        verbose_name_plural = _("Asset Daily Basic")
        ordering = ['-date', 'asset_id']
        unique_together = ('asset', 'date')
        # unique_together already indexes (asset, date); the date-only index serves
        # the cross-section readers that constrain date alone.
        indexes = [
            models.Index(fields=['date']),
        ]

    def __str__(self):
        return f"{self.asset.ts_code} daily basic on {self.date}"


class AssetNameChange(models.Model):
    """Raw TuShare namechange record — a CHANGE, not a state (B2 / STK-12).

    Ingested through the ann_date <= start_date look-ahead gate; violating rows
    are quarantined to a report, never stored. A stock already ST before its
    first record never appears here — the reconciliation command bounds that
    blind spot against current stock_basic names before the ST layer enables.
    """
    asset = models.ForeignKey(Asset, on_delete=models.CASCADE, related_name='name_changes')
    name = models.CharField(_("Name"), max_length=100)
    start_date = models.DateField(_("Start Date"), db_index=True)
    end_date = models.DateField(_("End Date"), null=True, blank=True)
    ann_date = models.DateField(_("Announcement Date"), null=True, blank=True)
    change_reason = models.CharField(_("Change Reason"), max_length=100, blank=True, default='')
    source = models.CharField(_("Source"), max_length=50, default='tushare_namechange')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = _("Asset Name Change")
        verbose_name_plural = _("Asset Name Changes")
        unique_together = ('asset', 'start_date', 'name')
        indexes = [models.Index(fields=['asset', 'start_date'])]

    def __str__(self):
        return f"{self.asset.ts_code} {self.name} from {self.start_date}"


class AssetSTInterval(models.Model):
    """Derived as-of ST / *ST / delisting-consolidation interval [start_date, end_date).

    end_date null = open-ended. Rebuilt transactionally from AssetNameChange by
    apps.markets.st_history; the universe filter resolves these per trading day,
    never from the current asset name (look-ahead). Delisted non-ST assets keep
    their historical universe membership — this table never reads listing_status.
    """
    asset = models.ForeignKey(Asset, on_delete=models.CASCADE, related_name='st_intervals')
    start_date = models.DateField(_("Start Date"), db_index=True)
    end_date = models.DateField(_("End Date"), null=True, blank=True)
    ann_date = models.DateField(_("Announcement Date"), null=True, blank=True)
    change_reason = models.CharField(_("Change Reason"), max_length=100, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = _("Asset ST Interval")
        verbose_name_plural = _("Asset ST Intervals")
        indexes = [models.Index(fields=['asset', 'start_date'])]

    def __str__(self):
        return f"{self.asset.ts_code} ST [{self.start_date}, {self.end_date or 'open'})"
