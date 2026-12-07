
from django.urls import path
from . import views
from django.conf import settings
from django.conf.urls.static import static

app_name = 'patient'

urlpatterns = [

    path('', views.home, name='home'),

    path('register/', views.register, name='register'),
    path('login/', views.login_view, name='login'),
    path('logout/', views.logout_view, name='logout'),
    path('email-verification/', views.email_verification, name='email_verification'),
    path('forgot-password/', views.forgot_password, name='forgot_password'),
    path('reset-password/', views.reset_password, name='reset_password'),
    path('password-reset-success/', views.password_reset_success, name='password_reset_success'),
    path('dashboard/', views.dashboard, name='dashboard'),
    path('profile/', views.profile, name='profile'),
    path('edit-profile/', views.edit_profile, name='edit_profile'),
    path('change-password/', views.change_password, name='change_password'),
    path('doctors/', views.doctors, name='doctors'),
    path('doctors/<int:doctor_id>/', views.doctor_details, name='doctor_details'),
    path('book-appointment/<int:doctor_id>/', views.book_appointment, name='book_appointment'),
    path('my-appointments/', views.my_appointments, name='my_appointments'),
    path('appointments/<int:appointment_id>/',views.appointment_details,name='appointment_details'),    
    path('appointment/<int:appointment_id>/reschedule/', views.reschedule_appointment, name='reschedule_appointment'),
    path('appointment/<int:appointment_id>/cancelled/', views.appointment_cancelled, name='appointment_cancelled'),
    path('messages/', views.conversations, name='conversations'),
    path('messages/<int:doctor_id>/', views.chat, name='chat'),
    path('notifications/', views.notifications, name='notifications'),
    path('add-review/<int:doctor_id>/', views.add_review, name='add_review'),
    path('my-reviews/', views.my_reviews, name='my_reviews'),

]

if settings.DEBUG:
    urlpatterns += static(
        settings.MEDIA_URL,
        document_root=settings.MEDIA_ROOT
    )