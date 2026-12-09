import os
from binascii import Error as Base32Error

import pyotp
from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.core.validators import validate_email
from django.db import IntegrityError, transaction

from app.accounts.models import User


class Command(BaseCommand):
    help = "Create the initial Cleenzy super admin from environment credentials."

    def handle(self, *args, **options):
        email = os.getenv("CLEENZY_ADMIN_EMAIL", "").strip().lower()
        password = os.getenv("CLEENZY_ADMIN_PASSWORD", "")
        secret = settings.ADMIN_TOTP_SECRETS.get(email, "")
        if not email or not password:
            raise CommandError("Set CLEENZY_ADMIN_EMAIL and CLEENZY_ADMIN_PASSWORD.")

        try:
            validate_email(email)
            if settings.CLEENZY_OTP_ENABLED:
                if len(secret) < 32:
                    raise ValueError()
                pyotp.TOTP(secret).now()
        except (ValidationError, ValueError, Base32Error):
            raise CommandError("Configure a valid admin email and a Base32 TOTP secret of at least 32 characters.") from None

        try:
            with transaction.atomic():
                user = User.objects.filter(email__iexact=email).first()
                if user is not None:
                    if user.role != User.Role.SUPER_ADMIN or not user.is_staff or not user.is_superuser:
                        raise CommandError("The configured email belongs to an existing account without super admin access.")
                    self.stdout.write("Configured super admin already exists.")
                    return
                validate_password(password, User(email=email))
                if len(password) < 12 or len(password) > 128:
                    raise CommandError("Bootstrap password must contain 12 to 128 characters.")
                User.objects.create_superuser(email=email, password=password)
        except ValidationError as exc:
            raise CommandError(" ".join(exc.messages)) from None
        except IntegrityError:
            raise CommandError("Admin creation conflicted with another write. Retry bootstrap.") from None
        self.stdout.write(self.style.SUCCESS("Created the configured Cleenzy super admin."))
