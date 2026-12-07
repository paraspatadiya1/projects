from django.urls import path
from . import views

app_name = 'administrator'

urlpatterns = [
    path('', views.home, name='home'),
    path('login/', views.admin_login, name='login'),
    path('logout/', views.admin_logout, name='logout'),

    # Patient Management
    path('patients/', views.patients_list, name='patients'),
    path('patients/add/', views.patient_add, name='patient_add'),
    path('patients/<int:patient_id>/', views.patient_details, name='patient_details'),
    path('patients/<int:patient_id>/edit/', views.patient_edit, name='patient_edit'),
    path('patients/<int:patient_id>/delete/', views.patient_delete, name='patient_delete'),
    path('patients/<int:patient_id>/toggle-block/', views.patient_toggle_block, name='patient_toggle_block'),
    path('patients/<int:patient_id>/toggle-active/', views.patient_toggle_active, name='patient_toggle_active'),
    path('patients/<int:patient_id>/reset-password/', views.patient_reset_password, name='patient_reset_password'),

    # Doctor Management
    path('doctors/', views.doctors_list, name='doctors'),
    path('doctors/add/', views.doctor_add, name='doctor_add'),
    path('doctors/<int:doctor_id>/', views.doctor_details, name='doctor_details'),
    path('doctors/<int:doctor_id>/edit/', views.doctor_edit, name='doctor_edit'),
    path('doctors/<int:doctor_id>/delete/', views.doctor_delete, name='doctor_delete'),
    path('doctors/<int:doctor_id>/action/', views.doctor_action, name='doctor_action'),
    path('doctors/<int:doctor_id>/reset-password/', views.doctor_reset_password, name='doctor_reset_password'),

    # Appointment Management
    path('appointments/', views.appointments_list, name='appointments'),
    path('appointments/<int:appointment_id>/', views.appointment_details, name='appointment_details'),
    path('appointments/<int:appointment_id>/edit/', views.appointment_edit, name='appointment_edit'),
    path('appointments/<int:appointment_id>/cancel/', views.appointment_cancel, name='appointment_cancel'),
    path('appointments/<int:appointment_id>/action/', views.appointment_action, name='appointment_action'),

    # Users, Settings & Activity Logs
    path('users/', views.users_list, name='users'),
    path('users/<int:user_id>/toggle-block/', views.user_toggle_block, name='user_toggle_block'),
    path('users/<int:user_id>/toggle-active/', views.user_toggle_active, name='user_toggle_active'),
    path('settings/', views.admin_settings, name='settings'),
    path('activity-logs/', views.activity_logs, name='activity_logs'),
]
