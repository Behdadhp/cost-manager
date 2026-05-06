from django.urls import path

from . import views

urlpatterns = [
    path('', views.dashboard, name='dashboard'),

    path('statements/', views.statement_list, name='statement_list'),
    path('statements/upload/', views.statement_upload, name='statement_upload'),
    path('statements/<uuid:pk>/', views.statement_detail, name='statement_detail'),
    path('statements/<uuid:pk>/delete/', views.statement_delete, name='statement_delete'),
    path('statements/<uuid:pk>/dismiss/<str:warning>/', views.statement_dismiss_warning, name='statement_dismiss_warning'),
    path('statements/replace/', views.statement_replace_confirm, name='statement_replace_confirm'),

    path('costs/', views.cost_list, name='cost_list'),
    path('costs/add/', views.cost_add, name='cost_add'),
    path('costs/<uuid:pk>/edit/', views.cost_edit, name='cost_edit'),
    path('costs/<uuid:pk>/delete/', views.cost_delete, name='cost_delete'),
    path('costs/<uuid:pk>/set-category/', views.cost_set_category, name='cost_set_category'),

    path('categories/', views.category_list, name='category_list'),
    path('categories/<uuid:pk>/edit/', views.category_edit, name='category_edit'),
    path('categories/<uuid:pk>/delete/', views.category_delete, name='category_delete'),
]
