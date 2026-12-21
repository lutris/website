"""Library API urls"""

# pylint: disable=invalid-name
from django.urls import path

from . import views

urlpatterns = [
    path("", views.LibraryListView.as_view(), name="library_list"),
]
