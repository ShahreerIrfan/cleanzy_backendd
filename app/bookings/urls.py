from django.urls import path

from . import views

urlpatterns = [
    path("booking-catalog/", views.Catalog.as_view()),
    path("bookings/", views.BookingList.as_view()),
    path("bookings/quote/", views.Quote.as_view()),
    path("bookings/inbox/", views.BookingInbox.as_view()),
    path("bookings/<uuid:booking_id>/action/", views.Action.as_view()),
    path("provider/availability/", views.Availability.as_view()),
    path("provider/availability/windows/", views.AvailabilitySchedule.as_view()),
    path("admin/bookings/", views.AdminBookingQueue.as_view()),
    path("admin/bookings/<uuid:booking_id>/", views.AdminBookingDetail.as_view()),
    path("admin/bookings/<slug:reference>/", views.AdminBookingDetail.as_view()),
    path("admin/bookings/<uuid:booking_id>/history/", views.AdminBookingHistory.as_view()),
    path("admin/bookings/<uuid:booking_id>/messages/", views.AdminBookingMessages.as_view()),
    path("admin/variants/", views.VariantList.as_view()),
    path("admin/variants/<int:pk>/", views.VariantDetail.as_view()),
    path("admin/providers/", views.Providers.as_view()),
    path("admin/providers/<int:cleaner_id>/", views.ProviderDetail.as_view()),
]
