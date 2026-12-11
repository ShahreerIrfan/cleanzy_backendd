import uuid

from django.contrib.auth.base_user import BaseUserManager
from django.contrib.auth.models import AbstractUser
from django.db import models
from django.db.models.functions import Lower


class UserManager(BaseUserManager):
    use_in_migrations = True

    def create_user(self, email=None, password=None, *, phone_number=None, **fields):
        email = email.strip().lower() if email else None
        if not (email or phone_number):
            raise ValueError("An email or phone number is required.")
        user = self.model(email=email, phone_number=phone_number, **fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, email, password=None, **fields):
        if not email or not password:
            raise ValueError("Super admins require an email and password.")
        fields.update(role=User.Role.SUPER_ADMIN, is_staff=True, is_superuser=True)
        return self.create_user(email=email, password=password, **fields)


class User(AbstractUser):
    class Role(models.TextChoices):
        CUSTOMER = "CUSTOMER", "Customer"
        CLEANER = "CLEANER", "Cleaner"
        SUPER_ADMIN = "SUPER_ADMIN", "Super Admin"
        OPERATIONS = "OPERATIONS", "Operations"
        SUPPORT = "SUPPORT", "Support"

    username = None
    email = models.EmailField(unique=True, null=True, blank=True)
    phone_number = models.CharField(max_length=12, unique=True, null=True, blank=True)
    role = models.CharField(max_length=12, choices=Role.choices, default=Role.CUSTOMER)
    last_mfa_step = models.BigIntegerField(default=-1)

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = []
    objects = UserManager()

    class Meta:
        constraints = [
            models.UniqueConstraint(Lower("email"), name="accounts_unique_email_ci"),
            models.CheckConstraint(
                condition=(models.Q(email__isnull=False) | models.Q(phone_number__isnull=False)),
                name="accounts_user_has_identifier",
            ),
        ]


class CustomerProfile(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="customer_profile")
    preferred_service_zone = models.CharField(max_length=100, blank=True)


class CustomerAddress(models.Model):
    customer = models.ForeignKey(CustomerProfile, on_delete=models.CASCADE, related_name="addresses")
    label = models.CharField(max_length=50, blank=True)
    address_line_1 = models.CharField(max_length=200)
    unit = models.CharField(max_length=30, blank=True)
    city = models.CharField(max_length=100, default="Toronto")
    province = models.CharField(max_length=2, default="ON")
    postal_code = models.CharField(max_length=7)
    is_default = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["customer"], condition=models.Q(is_default=True),
                name="accounts_one_default_address",
            ),
        ]


class CleanerProfile(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        APPROVED = "APPROVED", "Approved"
        REJECTED = "REJECTED", "Rejected"
        SUSPENDED = "SUSPENDED", "Suspended"

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="cleaner_profile")
    profile_photo = models.URLField(blank=True)
    approval_status = models.CharField(max_length=9, choices=Status.choices, default=Status.PENDING)
    is_online = models.BooleanField(default=False)
    service_zones = models.JSONField(default=list, blank=True)
    nearby_job_notifications_enabled = models.BooleanField(default=True)


class CleanerApplication(models.Model):
    cleaner = models.OneToOneField(CleanerProfile, on_delete=models.CASCADE, related_name="application")
    contact_phone = models.CharField(max_length=12)
    years_experience = models.PositiveSmallIntegerField()
    experience = models.TextField(max_length=1500)
    submitted_at = models.DateTimeField(auto_now_add=True)
    review_started_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_note = models.CharField(max_length=500, blank=True)

    class Meta:
        ordering = ["-submitted_at", "-pk"]


class CleanerVerification(models.Model):
    class Check(models.TextChoices):
        ID = "ID", "ID"
        BACKGROUND_CHECK = "BACKGROUND_CHECK", "Background check"
        INSURANCE = "INSURANCE", "Insurance"

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        VERIFIED = "VERIFIED", "Verified"
        REJECTED = "REJECTED", "Rejected"

    cleaner = models.ForeignKey(CleanerProfile, on_delete=models.CASCADE, related_name="verifications")
    check_type = models.CharField(max_length=16, choices=Check.choices)
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.PENDING)
    document_reference = models.CharField(max_length=255, blank=True)
    reviewed_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)
    reviewed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["cleaner", "check_type"], name="accounts_unique_cleaner_check"),
        ]


class AdminLoginAudit(models.Model):
    user = models.ForeignKey(User, null=True, on_delete=models.SET_NULL)
    ip_address = models.GenericIPAddressField(null=True)
    outcome = models.CharField(max_length=30)
    attempted_at = models.DateTimeField(auto_now_add=True)


class LoginChallenge(models.Model):
    class Kind(models.TextChoices):
        SMS = "SMS", "SMS"
        ADMIN = "ADMIN", "Admin MFA"
        REG = "REG", "Customer registration"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    kind = models.CharField(max_length=5, choices=Kind.choices)
    subject = models.CharField(max_length=254)
    proof = models.CharField(max_length=64)
    issued_at = models.DateTimeField()
    expires_at = models.DateTimeField(db_index=True)
    failures = models.PositiveSmallIntegerField(default=0)
    consumed = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["kind", "subject"], name="accounts_unique_login_challenge"),
        ]


class RateWindow(models.Model):
    key = models.CharField(max_length=64, primary_key=True)
    hits = models.JSONField(default=list)
    expires_at = models.DateTimeField(db_index=True)
