from django.urls import path

from .views import (
    AddOnDetail, AddOnList, CategoryDetail, CategoryList, PublicCatalog,
    PublicCategories, PublicServiceDetail, ServiceDetail, ServiceList,
)

urlpatterns = [
    path("services/", PublicCatalog.as_view(), name="public-catalog"),
    path("services/<slug:slug>/", PublicServiceDetail.as_view(), name="public-service"),
    path("service-categories/", PublicCategories.as_view(), name="public-service-categories"),
    path("admin/service-categories/", CategoryList.as_view(), name="admin-service-categories"),
    path("admin/service-categories/<int:pk>/", CategoryDetail.as_view(), name="admin-service-category"),
    path("admin/services/", ServiceList.as_view(), name="admin-services"),
    path("admin/services/<int:pk>/", ServiceDetail.as_view(), name="admin-service"),
    path("admin/add-ons/", AddOnList.as_view(), name="admin-add-ons"),
    path("admin/add-ons/<int:pk>/", AddOnDetail.as_view(), name="admin-add-on"),
]
