from django.urls import path
from . import views

app_name = 'doctor'

urlpatterns = [
    path('', views.home, name='home'),
    path('dashboard/', views.dashboard, name='dashboard'),
    path('login/', views.doctor_login, name='login'),
    path('register/', views.doctor_register, name='register'),
    path('logout/', views.doctor_logout, name='logout'),
    path('forgot-password/', views.forgot_password, name='forgot_password'),
    path('reset-password/', views.reset_password, name='reset_password'),
    path('password-reset-success/', views.password_reset_success, name='password_reset_success'),
    path('change-password/', views.change_password, name='change_password'),
    path('appointments/', views.appointments, name='appointments'),
    path('appointments/<int:appointment_id>/', views.appointment_details, name='appointment_details'),
    path('appointments/<int:appointment_id>/status/', views.update_appointment_status, name='update_appointment_status'),
    path('appointments/<int:appointment_id>/reschedule/', views.reschedule_appointment, name='reschedule_appointment'),
    path('messages/', views.conversations, name='conversations'),
    path('messages/<int:patient_id>/', views.chat, name='chat'),
    path('notifications/', views.notifications, name='notifications'),
    path('profile/', views.doctor_profile, name='profile'),
]
