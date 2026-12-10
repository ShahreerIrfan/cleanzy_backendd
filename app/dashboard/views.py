from datetime import timedelta

from django.db.models import Count, Q
from django.utils import timezone
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from app.accounts.models import CleanerProfile, User
from app.accounts.permissions import IsPortalAdmin
from app.bookings.models import Booking


class AdminOverviewView(APIView):
    permission_classes = [IsAuthenticated, IsPortalAdmin]
    http_method_names = ["get", "head", "options"]

    def get(self, request):
        counts = User.objects.aggregate(
            customers=Count("pk", filter=Q(role=User.Role.CUSTOMER)),
            active_cleaners=Count("pk", filter=Q(
                role=User.Role.CLEANER,
                is_active=True,
                cleaner_profile__approval_status=CleanerProfile.Status.APPROVED,
                cleaner_profile__is_online=True,
            )),
        )
        status = Booking.Status
        groups = {
            "complete": [status.COMPLETE],
            "upcoming": [status.REVIEW, status.APPROVAL, status.OFFERED, status.ASSIGNED],
            "in_progress": [status.EN_ROUTE, status.ACTIVE, status.IN_TRANSIT],
            "cancelled": [status.CANCELLED],
        }
        now = timezone.now()
        ranges = (7, 30, 90)
        aggregates = Booking.objects.aggregate(
            total=Count("pk"),
            **{
                f"{key}_{days}": Count("pk", filter=Q(
                    status__in=states, created_at__gte=now - timedelta(days=days),
                ))
                for days in ranges for key, states in groups.items()
            },
        )
        recent = Booking.objects.select_related("customer", "provider__cleaner__user")[:5]
        can_view_names = request.user.role != User.Role.SUPPORT
        return Response({
            **counts,
            "total_bookings": aggregates["total"],
            "booking_status": {str(days): {key: aggregates[f"{key}_{days}"] for key in groups} for days in ranges},
            "recent_bookings": [{
                "id": item.pk, "package_name": item.package_name, "scheduled_at": item.scheduled_at,
                "status_label": item.get_status_display(), "subtotal": str(item.subtotal),
                "customer_name": (item.customer.get_full_name() or "Customer") if can_view_names else "—",
                "provider_name": (item.provider.cleaner.user.get_full_name() or "Assigned")
                if can_view_names and item.provider_id else "—",
            } for item in recent],
        }, headers={"Cache-Control": "no-store"})
