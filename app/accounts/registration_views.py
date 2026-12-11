import csv
from datetime import timedelta
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db.models import Count, Exists, OuterRef, Q, TextField, Value
from django.db.models.functions import Cast, Concat
from django.http import HttpResponse
from django.utils import timezone
from rest_framework import exceptions, status
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from app.bookings.models import ProviderAvailability, Zone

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
    page_size_query_param = "page_size"
    max_page_size = 100


class CleanerApplications(AuthView):
    permission_classes = [IsAuthenticated, IsPortalAdmin]
    http_method_names = ["get", "head", "options"]

    def get(self, request):
        applications = CleanerApplication.objects.select_related("cleaner__user", "cleaner__dispatch", "reviewed_by")
        pending = Q(cleaner__approval_status=CleanerProfile.Status.PENDING)
        approved = Q(cleaner__approval_status=CleanerProfile.Status.APPROVED)
        local_now = timezone.localtime(timezone.now(), ZoneInfo("America/Toronto"))
        week_start = (local_now - timedelta(days=local_now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
        if request.query_params.get("export") == "csv" and request.user.role not in {User.Role.SUPER_ADMIN, User.Role.OPERATIONS}:
            raise exceptions.PermissionDenied()
        state = request.query_params.get("status", "")
        search = request.query_params.get("search", "").strip()
        area = request.query_params.get("area", "")
        experience = request.query_params.get("experience", "")
        metric = request.query_params.get("metric", "")
        bands = {"0-2": (0, 2), "3-5": (3, 5), "6+": (6, 60)}
        if len(search) > 120 or (area and area not in Zone.values) or (experience and experience not in bands) or metric not in {"", "approved_week"}:
            raise exceptions.ValidationError()
        counters = {
            "pending": pending & Q(review_started_at__isnull=True),
            "under_review": pending & Q(review_started_at__isnull=False),
            "approved_week": approved & Q(reviewed_at__gte=week_start),
            "rejected": Q(cleaner__approval_status=CleanerProfile.Status.REJECTED),
        }
        counts = applications.aggregate(**{key: Count("pk", filter=value) for key, value in counters.items()})
        if state:
            if state == "UNDER_REVIEW":
                applications = applications.filter(counters["under_review"])
            elif state == "PENDING":
                applications = applications.filter(counters["pending"])
            elif state in CleanerProfile.Status.values:
                applications = applications.filter(cleaner__approval_status=state)
            else:
                raise exceptions.ValidationError()
        if metric:
            applications = applications.filter(counters[metric])
        if search:
            applications = applications.alias(full_name=Concat("cleaner__user__first_name", Value(" "), "cleaner__user__last_name"))
            match = Q(full_name__icontains=search) | Q(cleaner__user__email__icontains=search) | Q(contact_phone__icontains=search)
            digits = "".join(char for char in search if char.isascii() and char.isdigit())
            if len(digits) >= 3 and all(char.isdigit() or char in "+-(). " for char in search):
                match |= Q(contact_phone__contains=digits)
            applications = applications.filter(match)
        if experience:
            applications = applications.filter(years_experience__range=bands[experience])
        if area:
            # Match a quoted JSON array member on both SQLite and PostgreSQL.
            applications = applications.alias(zones_text=Cast("cleaner__service_zones", TextField())).filter(zones_text__contains=f'"{area}"')
        if request.query_params.get("export") == "csv":
            return self.export(applications)
        applications = applications.prefetch_related("cleaner__verifications").annotate(
            availability_confirmed=Exists(ProviderAvailability.objects.filter(
                provider__cleaner_id=OuterRef("cleaner_id"), ends_at__gt=timezone.now(),
            ))
        )
        paginator = CleanerApplicationPagination()
        page = paginator.paginate_queryset(applications, request)
        response = paginator.get_paginated_response(CleanerApplicationSerializer(page, many=True).data)
        response.data["metrics"] = counts
        return response

    def export(self, applications):
        response = HttpResponse(content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = 'attachment; filename="cleaner-applications.csv"'
        writer = csv.writer(response)
        writer.writerow(["Applicant", "Email", "Phone", "Service Areas", "Experience (years)", "Status", "Applied at"])

        def safe_cell(value):
            value = str(value or "")
            return "'" + value if value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\r", "\n")) else value

        for application in applications.iterator():
            cleaner = application.cleaner
            state = CleanerApplicationSerializer().get_status(application)
            writer.writerow([
                safe_cell(cleaner.user.get_full_name()), safe_cell(cleaner.user.email), safe_cell(application.contact_phone),
                safe_cell(", ".join(cleaner.service_zones)), application.years_experience, state, application.submitted_at.isoformat(),
            ])
        return response


class CleanerApplicationReview(AuthView):
    permission_classes = [IsAuthenticated, IsPortalAdmin]

    def post(self, request, application_id):
        if request.user.role not in {User.Role.SUPER_ADMIN, User.Role.OPERATIONS}:
            raise exceptions.PermissionDenied()
        serializer = CleanerReviewSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        application = review_cleaner_application(application_id, request.user, serializer.validated_data)
        return Response(CleanerApplicationSerializer(application).data)
