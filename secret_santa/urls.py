from django.urls import path

from . import views

app_name = "secret_santa"

urlpatterns = [
    path("", views.index, name="index"),
    path("sessions/create/", views.create_session, name="create_session"),
    path("sessions/<int:session_id>/apply/", views.apply, name="apply"),
    path("my-secret-santee/", views.my_santee, name="my_santee"),
]
