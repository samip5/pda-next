from django.urls import path

from . import views

app_name = 'rbac'
urlpatterns = [
    path('permissions/', views.permissions, name='permissions'),
    path('permissions/<str:key>/', views.permission, name='permission'),
    path('roles/', views.roles, name='roles'),
    path('roles/<str:id>/', views.role, name='role'),
    path('roles/<str:id>/delete', views.delete_role, name='delete_role'),
    path('roles/<str:id>/assign', views.assign_role, name='assign_role'),
    path('access/<str:kind>/<str:id>/', views.access, name='access'),
]
