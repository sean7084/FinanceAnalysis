"""Wire shape for the catch-up audit rows.

A ``CatchUpRun`` records what an outage cost and what was done about it, so the
row is evidence: every field is read-only. Editing one would not correct history,
it would falsify it -- the admin holds the same line by refusing add and change.
"""

from rest_framework import serializers

from .models import CatchUpRun


class CatchUpRunSerializer(serializers.ModelSerializer):
    class Meta:
        model = CatchUpRun
        fields = [
            'id',
            'series',
            'triggered_by',
            'outcome',
            'cause',
            'gap_start',
            'gap_end',
            'repaired_dates',
            'units_done',
            'units_remaining',
            'estimated_calls',
            'detail',
            'started_at',
            'finished_at',
        ]
        read_only_fields = fields
