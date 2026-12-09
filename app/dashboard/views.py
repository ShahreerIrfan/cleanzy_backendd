from django.db.models import Count, Q
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from app.accounts.models import CleanerProfile, User
from app.accounts.permissions import IsPortalAdmin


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
        return Response(counts, headers={"Cache-Control": "no-store"})
