import secrets

from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare
from rest_framework import exceptions, status

from app.bookings.models import Provider

from .models import CleanerApplication, CleanerProfile, CleanerVerification, CustomerProfile, LoginChallenge, User
from .security import AuthUnavailable, digest
from .services import MAX_FAILURES, send_sms_code, start_challenge

class RegistrationConflict(exceptions.APIException):
    status_code = status.HTTP_409_CONFLICT


def start_registration_verification(phone):
    code = f"{secrets.randbelow(1_000_000):06d}"
    proof = digest("accounts-registration", f"{phone}:{code}")
    challenge = start_challenge(LoginChallenge.Kind.REG, phone, proof)
    try:
        send_sms_code(phone, code, challenge_id=challenge.pk)
    except AuthUnavailable:
        LoginChallenge.objects.filter(pk=challenge.pk, issued_at=challenge.issued_at).update(consumed=True)
        raise
    return challenge


def create_customer(fields, verification=None):
    try:
        with transaction.atomic():
            if verification:
                challenge_id, phone, code = verification
                challenges = LoginChallenge.objects.filter(pk=challenge_id, kind=LoginChallenge.Kind.REG, subject=phone)
                if not challenges.update(id=challenge_id):
                    return False
                challenge = challenges.get()
                if challenge.consumed or challenge.expires_at <= timezone.now() or challenge.failures >= MAX_FAILURES:
                    return False
                expected = digest("accounts-registration", f"{phone}:{code}")
                if not constant_time_compare(expected, challenge.proof):
                    challenge.failures += 1
                    challenge.save(update_fields=["failures"])
                    return False
                challenge.consumed = True
                challenge.save(update_fields=["consumed"])
                fields = {**fields, "phone_number": phone}
            customer = User.objects.create_user(role=User.Role.CUSTOMER, **fields)
            CustomerProfile.objects.create(user=customer)
            return True
    except IntegrityError as exc:
        raise RegistrationConflict() from exc


def create_cleaner_application(fields):
    fields = dict(fields)
    zones = fields.pop("service_zones")
    contact_phone = fields.pop("contact_phone")
    years = fields.pop("years_experience")
    experience = fields.pop("experience")
    fields.pop("consent")
    try:
        with transaction.atomic():
            user = User.objects.create_user(role=User.Role.CLEANER, **fields)
            cleaner = CleanerProfile.objects.create(user=user, service_zones=zones)
            CleanerVerification.objects.create(cleaner=cleaner, check_type=CleanerVerification.Check.BACKGROUND_CHECK)
            return CleanerApplication.objects.create(
                cleaner=cleaner, contact_phone="+1" + contact_phone[-10:], years_experience=years, experience=experience,
            )
    except IntegrityError as exc:
        raise RegistrationConflict() from exc


@transaction.atomic
def review_cleaner_application(application_id, reviewer, fields):
    application = CleanerApplication.objects.select_for_update().filter(pk=application_id).first()
    if application is None:
        raise exceptions.NotFound()
    cleaner = CleanerProfile.objects.select_for_update().get(pk=application.cleaner_id)
    decision = fields["decision"]
    states = CleanerProfile.Status
    if decision == "start":
        if cleaner.approval_status != states.PENDING:
            raise RegistrationConflict()
        if application.review_started_at is None:
            application.review_started_at = timezone.now()
            application.save(update_fields=["review_started_at"])
        application.cleaner = cleaner
        return application
    valid_states, next_state = {
        "approve": ({states.PENDING, states.SUSPENDED}, states.APPROVED),
        "reject": ({states.PENDING}, states.REJECTED),
        "suspend": ({states.APPROVED}, states.SUSPENDED),
    }[decision]
    if cleaner.approval_status not in valid_states:
        raise RegistrationConflict()

    now = timezone.now()
    if decision == "approve":
        CleanerVerification.objects.update_or_create(
            cleaner=cleaner, check_type=CleanerVerification.Check.BACKGROUND_CHECK,
            defaults={"status": CleanerVerification.Status.VERIFIED, "reviewed_by": reviewer, "reviewed_at": now},
        )
        Provider.objects.get_or_create(cleaner=cleaner, defaults={"zones": cleaner.service_zones, "cleaning": True})
    cleaner.approval_status = next_state
    cleaner.is_online = False
    cleaner.save(update_fields=["approval_status", "is_online"])
    application.reviewed_by = reviewer
    application.reviewed_at = now
    application.review_note = fields["note"]
    application.save(update_fields=["reviewed_by", "reviewed_at", "review_note"])
    application.cleaner = cleaner
    return application
