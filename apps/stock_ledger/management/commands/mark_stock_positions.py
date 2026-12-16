from django.core.management.base import BaseCommand

from apps.stock_ledger.position_ledger import mark_positions


class Command(BaseCommand):
    help = 'Mark the stock ledger open legs to the newest close and close displaced ones.'

    def add_arguments(self, parser):
        parser.add_argument('--date', default=None, help='Mark as of this date (YYYY-MM-DD).')
        parser.add_argument('--dry-run', action='store_true', help='Report only.')

    def handle(self, *args, **options):
        from datetime import date

        mark_date = date.fromisoformat(options['date']) if options['date'] else None
        if options['dry_run']:
            self.stdout.write('dry run: nothing changed')
            return
        result = mark_positions(mark_date)
        self.stdout.write(str(result))
