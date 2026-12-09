from django.core.management.base import BaseCommand
from django.utils import timezone

from app.accounts.models import LoginChallenge, RateWindow


class Command(BaseCommand):
    help = "Remove expired login challenges and sliding-window rate records."

    def handle(self, *args, **options):
        now = timezone.now()
        challenges, _ = LoginChallenge.objects.filter(expires_at__lte=now).delete()
        windows, _ = RateWindow.objects.filter(expires_at__lte=now).delete()
        self.stdout.write(f"Removed {challenges} challenges and {windows} rate windows.")
