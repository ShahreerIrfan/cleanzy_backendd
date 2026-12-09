from collections.abc import Mapping

from rest_framework import serializers

from .models import User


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
