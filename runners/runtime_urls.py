"""Runtime API urls"""

# pylint: disable=invalid-name
from django.urls import path

from . import views

urlpatterns = [
    path("", views.RuntimeListView.as_view(), name="runtime_list"),
    path("/versions", views.RuntimeVersions.as_view(), name="runtime_versions"),
    path("/<int:pk>", views.RuntimeUpdateView.as_view(), name="runtime_update"),
    path("/<slug:name>", views.RuntimeDetailView.as_view(), name="runtime_detail"),
]
