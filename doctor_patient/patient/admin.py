from django.contrib import admin
from .models import Appointment, Message, Notification, PatientProfile, Review


@admin.register(PatientProfile)
class PatientProfileAdmin(admin.ModelAdmin):

    list_display = (
        'id',
        'user',
        'phone',
        'gender',
        'blood_group',
        'email_verified',
        'created_at',
    )

    search_fields = (
        'user__username',
        'user__email',
        'phone',
    )

    list_filter = (
        'gender',
        'blood_group',
        'email_verified',
    )


@admin.register(Appointment)
class AppointmentAdmin(admin.ModelAdmin):
    list_display = ('id', 'patient', 'doctor', 'appointment_date', 'appointment_time', 'status')
    list_filter = ('status', 'appointment_date')
    search_fields = ('patient__username', 'doctor__user__first_name', 'doctor__user__last_name', 'reason')


@admin.register(Message)
class MessageAdmin(admin.ModelAdmin):
    list_display = ('id', 'patient', 'doctor', 'sender', 'is_read', 'created_at')
    list_filter = ('is_read',)
    search_fields = ('patient__username', 'doctor__user__username', 'content')


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = ('id', 'user', 'title', 'category', 'is_read', 'created_at')
    list_filter = ('category', 'is_read')
    search_fields = ('user__username', 'title', 'message')


@admin.register(Review)
class ReviewAdmin(admin.ModelAdmin):
    list_display = ('id', 'patient', 'doctor', 'rating', 'created_at')
    list_filter = ('rating',)
    search_fields = ('patient__username', 'doctor__user__first_name', 'comment')
