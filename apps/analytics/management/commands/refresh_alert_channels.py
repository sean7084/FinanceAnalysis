"""Point the seeded freshness rules at the channels this deployment actually configured.

``check_alert_rules`` seeds one ``FEED_STALE`` rule and one ``DATA_STALE`` rule per
alerted domain, and seeding is create-only: ``channels`` is a snapshot taken when the
rule was first seen. Changing ``ALERT_NOTIFY_EMAILS`` / ``ALERTS_ENABLE_SMS`` in ``.env``
therefore changes what the *next* seed would carry, never the eight existing rows. Those
rows kept ``['websocket']`` -- a channel no WSGI startup path can deliver over -- so every
event was marked ``SENT`` while nothing was listening, and configuring email alone fixed
nothing.

The sequence for a deployment that wants alert mail:

1. Set ``ALERT_NOTIFY_EMAILS`` (comma separated) and the ``EMAIL_*`` group; point
   ``EMAIL_BACKEND`` at ``django.core.mail.backends.smtp.EmailBackend``.
2. Run this command (``--dry-run`` first if you want to see the diff).
3. ``check_alert_rules`` on its next ``*/5`` tick dispatches over the new channels.

Operator-created price/indicator rules are left untouched: ``alert_notification_channels``
answers for the asset-less health rules, and overwriting a hand-curated channel list on a
traded asset's rule would silently unsubscribe its owner.
"""

from django.core.management.base import BaseCommand

from apps.analytics.models import AlertRule
from apps.analytics.tasks import alert_notification_channels

#: The condition types ``check_alert_rules`` seeds itself. Anything else was created by
#: an operator through the alert centre and owns its channel list.
SEEDED_CONDITION_TYPES = (
    AlertRule.ConditionType.FEED_STALE,
    AlertRule.ConditionType.DATA_STALE,
)


class Command(BaseCommand):
    help = 'Rewrite the channels of the seeded FEED_STALE / DATA_STALE rules from settings.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Print what would change without writing anything.',
        )

    def handle(self, *args, **options):
        channels = alert_notification_channels()
        rules = AlertRule.objects.filter(condition_type__in=SEEDED_CONDITION_TYPES)
        total = rules.count()
        if not channels:
            self.stdout.write(self.style.WARNING(
                'No alert channel is configured (ALERT_NOTIFY_EMAILS / ALERTS_ENABLE_SMS); '
                'the seeded rules will record FAILED until one is.'
            ))

        changed = [rule for rule in rules if rule.channels != channels]
        for rule in changed:
            self.stdout.write(f'{rule.name}: {rule.channels} -> {channels}')
            if not options['dry_run']:
                rule.channels = channels
                rule.save(update_fields=['channels'])

        if not changed:
            self.stdout.write(f'All {total} seeded rules already carry {channels}.')
            return
        verb = 'Would update' if options['dry_run'] else 'Updated'
        self.stdout.write(self.style.SUCCESS(f'{verb} {len(changed)} of {total} seeded rules.'))
