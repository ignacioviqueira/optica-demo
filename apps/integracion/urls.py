from django.urls import path

from .views import purgar_recetas

app_name = "integracion"
urlpatterns = [
    path("purgar-recetas/", purgar_recetas, name="purgar_recetas"),
]
