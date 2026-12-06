"""Audit stored predictions against realised forward returns, per horizon (#148).

The backtest answers "would this book have made money". This answers "is the prediction
itself informative", using only stored predictions and the trainer's **own** label
builder — so the audit cannot drift from what training optimises, and the label join
needs no re-definition that could introduce look-ahead.

The join is exact on ``(date, asset_id)``: a prediction made for date D is scored
against the label the trainer computed for D. There is no shifting in this command;
``_label_records_for_training`` owns the forward window and its purge.
"""
from collections import defaultdict

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from apps.prediction import tasks_lightgbm as tl
from apps.prediction.models_lightgbm import LightGBMPrediction

UP = 'UP'
DOWN = 'DOWN'
FLAT = 'FLAT'
DECILES = 10
CALIBRATION_BINS = 10


def join_predictions_to_labels(predictions, labels):
    """Pair each prediction with the label keyed by the same ``(date, asset_id)``.

    A label under any other date is not a match — deliberately, so a future-dated label
    cannot leak into a prediction's row. Returns ``(joined, unmatched)``.
    """
    joined = []
    unmatched = 0
    for prediction in predictions:
        key = (prediction['date'], prediction['asset_id'])
        label = labels.get(key)
        if label is None:
            unmatched += 1
            continue
        joined.append({**prediction, 'label': label[0], 'fwd_return': label[1]})
    return joined, unmatched


def _quantile_edges(values, buckets):
    ordered = sorted(values)
    if not ordered:
        return []
    edges = []
    for index in range(1, buckets):
        position = (len(ordered) - 1) * index / buckets
        low = int(position)
        high = min(low + 1, len(ordered) - 1)
        weight = position - low
        edges.append(ordered[low] * (1 - weight) + ordered[high] * weight)
    return edges


def _bucket_index(value, edges):
    for index, edge in enumerate(edges):
        if value <= edge:
            return index
    return len(edges)


def summarise(rows):
    """Hit rate, probability deciles and calibration for one horizon's joined rows.

    Hit rate counts directional predictions only: a FLAT call has no direction to be
    right or wrong about, and counting it as a miss would punish a model for a class it
    was trained to emit. The directional count is reported alongside so the denominator
    is visible.
    """
    # The model's own directional calls: a FLAT prediction has no direction to score,
    # and the realised label is what it is judged against.
    directional = [row for row in rows if row['predicted_label'] in (UP, DOWN)]
    hits = sum(1 for row in directional if row['label'] == row['predicted_label'])
    probabilities = [float(row['up_probability']) for row in rows]
    edges = _quantile_edges(probabilities, DECILES)

    deciles = defaultdict(lambda: {'n': 0, 'return_sum': 0.0, 'up': 0})
    for row in rows:
        bucket = deciles[_bucket_index(float(row['up_probability']), edges)]
        bucket['n'] += 1
        bucket['return_sum'] += float(row['fwd_return'] or 0.0)
        bucket['up'] += 1 if float(row['fwd_return'] or 0.0) > 0 else 0

    calibration = defaultdict(lambda: {'n': 0, 'prob_sum': 0.0, 'up': 0})
    for row in rows:
        probability = float(row['up_probability'])
        index = min(int(probability * CALIBRATION_BINS), CALIBRATION_BINS - 1)
        bucket = calibration[index]
        bucket['n'] += 1
        bucket['prob_sum'] += probability
        bucket['up'] += 1 if float(row['fwd_return'] or 0.0) > 0 else 0

    return {
        'predictions': len(rows),
        'directional': len(directional),
        'hits': hits,
        'hit_rate': (hits / len(directional)) if directional else None,
        'deciles': [
            {'bucket': index, 'n': value['n'],
             'mean_return': value['return_sum'] / value['n'] if value['n'] else None,
             'up_share': value['up'] / value['n'] if value['n'] else None}
            for index, value in sorted(deciles.items())
        ],
        'calibration': [
            {'bucket': index, 'n': value['n'],
             'mean_probability': value['prob_sum'] / value['n'] if value['n'] else None,
             'up_frequency': value['up'] / value['n'] if value['n'] else None}
            for index, value in sorted(calibration.items())
        ],
    }


def _format_report(horizon, window, versions, summary, unmatched):
    hit_rate = 'n/a' if summary['hit_rate'] is None else f'{summary["hit_rate"]:.4f}'
    lines = [
        f'## {horizon}d — {window[0]}..{window[1]}',
        '',
        f'- predictions used: {summary["predictions"]} (unmatched labels: {unmatched})',
        f'- directional calls: {summary["directional"]}, hits: {summary["hits"]}, '
        f'hit rate: {hit_rate}',
        f'- model versions: {", ".join(sorted(versions)) or "none recorded"}',
        '',
        '| probability decile | n | mean realised return | up share |',
        '| :--- | :--- | :--- | :--- |',
    ]
    for bucket in summary['deciles']:
        mean_return = 'n/a' if bucket['mean_return'] is None else f'{bucket["mean_return"]:.4f}'
        up_share = 'n/a' if bucket['up_share'] is None else f'{bucket["up_share"]:.3f}'
        lines.append(f'| {bucket["bucket"] + 1} | {bucket["n"]} | {mean_return} | {up_share} |')
    lines += ['', '| probability bin | n | mean predicted P(up) | realised up frequency |',
              '| :--- | :--- | :--- | :--- |']
    for bucket in summary['calibration']:
        probability = 'n/a' if bucket['mean_probability'] is None else f'{bucket["mean_probability"]:.3f}'
        frequency = 'n/a' if bucket['up_frequency'] is None else f'{bucket["up_frequency"]:.3f}'
        lines.append(f'| {bucket["bucket"] / CALIBRATION_BINS:.1f}–{(bucket["bucket"] + 1) / CALIBRATION_BINS:.1f} '
                     f'| {bucket["n"]} | {probability} | {frequency} |')
    lines.append('')
    return '\n'.join(lines)


class Command(BaseCommand):
    help = 'Audit stored predictions against realised forward returns, per horizon (#148).'

    def add_arguments(self, parser):
        parser.add_argument('--horizons', default='3,7,30')
        parser.add_argument('--start-date', default=None,
                            help='Defaults to 120 calendar days before the newest stored prediction.')
        parser.add_argument('--end-date', default=None,
                            help='Defaults to the newest stored prediction date.')
        parser.add_argument('--output', default=None, help='Write the markdown report here instead of stdout.')

    def handle(self, *args, **options):
        from datetime import timedelta

        horizons = []
        for token in str(options['horizons'] or '').split(','):
            token = token.strip()
            if not token:
                continue
            try:
                horizon = int(token)
            except ValueError as exc:
                raise CommandError(f'Invalid horizon: {token}') from exc
            if horizon not in (3, 7, 30):
                raise CommandError('Only horizons 3, 7 and 30 are supported.')
            horizons.append(horizon)
        if not horizons:
            raise CommandError('At least one horizon is required.')

        newest = LightGBMPrediction.objects.order_by('-date').values_list('date', flat=True).first()
        if newest is None:
            raise CommandError('No stored predictions.')
        end_date = options['end_date'] or newest.isoformat()
        start_date = options['start_date'] or (newest - timedelta(days=120)).isoformat()

        sections = ['# Prediction audit — stored predictions vs realised returns', '',
                    f'Window: {start_date}..{end_date}. Labels are the trainer\'s own '
                    '(`_label_records_for_training`); the join is exact on `(date, asset_id)`.', '']
        for horizon in horizons:
            predictions = list(
                LightGBMPrediction.objects.filter(
                    horizon_days=horizon, date__gte=start_date, date__lte=end_date,
                ).values('date', 'asset_id', 'up_probability', 'predicted_label',
                         'model_artifact__version')
            )
            labels = tl._label_records_for_training(start_date, end_date, horizon)
            joined, unmatched = join_predictions_to_labels(predictions, labels)
            versions = {row['model_artifact__version'] for row in predictions
                        if row['model_artifact__version']}
            sections.append(_format_report(horizon, (start_date, end_date), versions,
                                           summarise(joined), unmatched))

        report = '\n'.join(sections)
        if options['output']:
            from pathlib import Path
            Path(options['output']).write_text(report, encoding='utf-8')
            self.stdout.write(f'wrote {options["output"]}')
        else:
            self.stdout.write(report)
