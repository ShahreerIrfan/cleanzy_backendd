from collections.abc import Mapping

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from rest_framework import serializers

from app.bookings.models import Zone

from .models import CleanerApplication, User


class StrictSerializer(serializers.Serializer):
    def to_internal_value(self, data):
        if not isinstance(data, Mapping) or set(data) - self.fields.keys():
            raise serializers.ValidationError({"non_field_errors": ["Invalid request fields."]})
        return super().to_internal_value(data)


class LoginSerializer(StrictSerializer):
    email = serializers.EmailField(required=False, max_length=254)
    phone_number = serializers.RegexField(r"\A(?:\+1)?[2-9][0-9]{9}\Z", required=False, max_length=12)
    password = serializers.CharField(required=False, max_length=128, trim_whitespace=False, write_only=True)

    def validate(self, attrs):
        email = attrs.get("email")
        phone = attrs.get("phone_number")
        if bool(email) == bool(phone) or (email and "password" not in attrs):
            raise serializers.ValidationError("Provide one valid login identifier.")
        if email:
            attrs["email"] = email.lower()
        if phone:
            attrs["phone_number"] = "+1" + phone[-10:]
        return attrs


class VerifySerializer(StrictSerializer):
    challenge_id = serializers.UUIDField()
    code = serializers.RegexField(r"\A[0-9]{6}\Z", trim_whitespace=False, write_only=True)


class RefreshSerializer(StrictSerializer):
    refresh = serializers.CharField(max_length=2048, trim_whitespace=False, write_only=True)


class UserSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ("id", "email", "phone_number", "first_name", "last_name", "role")
        read_only_fields = fields


class RegistrationSerializer(StrictSerializer):
    first_name = serializers.CharField(max_length=150)
    last_name = serializers.CharField(max_length=150)
    email = serializers.EmailField(max_length=254)
    password = serializers.CharField(min_length=8, max_length=128, trim_whitespace=False, write_only=True)

    def validate(self, attrs):
        attrs["email"] = attrs["email"].lower()
        candidate = User(first_name=attrs["first_name"], last_name=attrs["last_name"], email=attrs["email"])
        try:
            validate_password(attrs["password"], candidate)
        except ValidationError as exc:
            raise serializers.ValidationError({"password": exc.messages}) from exc
        return attrs


class CustomerRegistrationSerializer(RegistrationSerializer):
    phone_number = serializers.RegexField(r"\A(?:\+1)?[2-9][0-9]{9}\Z", required=False)
    challenge_id = serializers.UUIDField(required=False)
    code = serializers.RegexField(r"\A[0-9]{6}\Z", required=False, trim_whitespace=False)


class CleanerRegistrationSerializer(RegistrationSerializer):
    contact_phone = serializers.RegexField(r"\A(?:\+1)?[2-9][0-9]{9}\Z")
    service_zones = serializers.ListField(
        child=serializers.ChoiceField(choices=Zone.choices), min_length=1, max_length=len(Zone),
    )
    years_experience = serializers.IntegerField(min_value=0, max_value=60)
    experience = serializers.CharField(min_length=20, max_length=1500)
    consent = serializers.BooleanField()

    def validate_consent(self, value):
        if not value:
            raise serializers.ValidationError("Confirm that Cleenzy can review your application.")
        return value

    def validate_service_zones(self, value):
        return list(dict.fromkeys(value))


class CleanerApplicationSerializer(serializers.ModelSerializer):
    name = serializers.CharField(source="cleaner.user.get_full_name")
    email = serializers.EmailField(source="cleaner.user.email")
    status = serializers.SerializerMethodField()
    service_zones = serializers.ListField(source="cleaner.service_zones")
    reviewed_by = serializers.EmailField(source="reviewed_by.email", allow_null=True)
    profile_photo = serializers.URLField(source="cleaner.profile_photo")
    checks = serializers.SerializerMethodField()
    availability_confirmed = serializers.BooleanField(read_only=True)
    has_truck = serializers.BooleanField(source="cleaner.dispatch.truck", default=False, read_only=True)

    def get_status(self, application):
        state = application.cleaner.approval_status
        return "UNDER_REVIEW" if state == "PENDING" and application.review_started_at else state

    def get_checks(self, application):
        verifications = list(application.cleaner.verifications.all())
        background = next((record.status for record in verifications if record.check_type == "BACKGROUND_CHECK"), None)
        return {
            "documents_submitted": any(record.document_reference for record in verifications),
            "background": background,
        }

    class Meta:
        model = CleanerApplication
        fields = (
            "id", "name", "email", "status", "service_zones", "contact_phone", "years_experience", "experience",
            "submitted_at", "reviewed_at", "reviewed_by", "review_note", "profile_photo", "checks",
            "availability_confirmed", "has_truck",
        )


class CleanerReviewSerializer(StrictSerializer):
    decision = serializers.ChoiceField(choices=("start", "approve", "reject", "suspend"))
    note = serializers.CharField(max_length=500, allow_blank=True, default="")
    background_verified = serializers.BooleanField(default=False)

    def validate(self, attrs):
        if attrs["decision"] == "approve" and not attrs["background_verified"]:
            raise serializers.ValidationError("Confirm the background check before approving.")
        if attrs["decision"] in {"reject", "suspend"} and not attrs["note"]:
            raise serializers.ValidationError("Enter a review note.")
        return attrs
