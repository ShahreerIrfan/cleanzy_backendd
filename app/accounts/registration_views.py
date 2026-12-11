from django.conf import settings
from rest_framework import exceptions, status
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from .models import CleanerApplication, CleanerProfile, User
from .permissions import IsPortalAdmin
from .registration import create_cleaner_application, create_customer, review_cleaner_application, start_registration_verification
from .security import client_ip, limit_attempts
from .serializers import (
    CleanerApplicationSerializer, CleanerRegistrationSerializer, CleanerReviewSerializer, CustomerRegistrationSerializer,
)
from .views import AuthView


class CustomerRegistration(AuthView):
    authentication_classes = []
    http_method_names = ["get", "post", "options"]

    def get(self, request):
        return Response({"phone_verification_required": settings.CLEENZY_OTP_ENABLED})

    def post(self, request):
        serializer = CustomerRegistrationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        fields = dict(serializer.validated_data)
        phone = fields.pop("phone_number", None)
        challenge_id = fields.pop("challenge_id", None)
        code = fields.pop("code", None)
        limit_attempts("customer-registration", client_ip(request), limit=15, seconds=3600)
        verification = None
        if settings.CLEENZY_OTP_ENABLED:
            if not phone or bool(challenge_id) != bool(code):
                raise exceptions.ValidationError()
            phone = "+1" + phone[-10:]
            if not challenge_id:
                limit_attempts("registration-sms", phone, limit=5, seconds=3600)
                challenge = start_registration_verification(phone)
                return Response({"challenge_id": challenge.pk}, status=status.HTTP_202_ACCEPTED)
            verification = (challenge_id, phone, code)
        elif phone or challenge_id or code:
            raise exceptions.ValidationError()
        if not create_customer(fields, verification):
            return Response({"error": "Invalid or expired verification code."}, status=status.HTTP_401_UNAUTHORIZED)
        return Response({"status": "created"}, status=status.HTTP_201_CREATED)


class CleanerRegistration(AuthView):
    authentication_classes = []

    def post(self, request):
        limit_attempts("cleaner-registration", client_ip(request), limit=10, seconds=3600)
        serializer = CleanerRegistrationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        create_cleaner_application(serializer.validated_data)
        return Response({"status": "pending"}, status=status.HTTP_201_CREATED)


class CleanerApplicationPagination(PageNumberPagination):
    page_size = 25


class CleanerApplications(AuthView):
    permission_classes = [IsAuthenticated, IsPortalAdmin]
    http_method_names = ["get", "head", "options"]

    def get(self, request):
        applications = CleanerApplication.objects.select_related("cleaner__user", "reviewed_by")
        state = request.query_params.get("status")
        if state:
            if state not in CleanerProfile.Status.values:
                raise exceptions.ValidationError()
            applications = applications.filter(cleaner__approval_status=state)
        paginator = CleanerApplicationPagination()
        page = paginator.paginate_queryset(applications, request)
        return paginator.get_paginated_response(CleanerApplicationSerializer(page, many=True).data)


class CleanerApplicationReview(AuthView):
    permission_classes = [IsAuthenticated, IsPortalAdmin]

    def post(self, request, application_id):
        if request.user.role not in {User.Role.SUPER_ADMIN, User.Role.OPERATIONS}:
            raise exceptions.PermissionDenied()
        serializer = CleanerReviewSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        application = review_cleaner_application(application_id, request.user, serializer.validated_data)
        return Response(CleanerApplicationSerializer(application).data)
