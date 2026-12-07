from django.contrib import admin
from .models import Doctor


@admin.register(Doctor)
class DoctorAdmin(admin.ModelAdmin):
    list_display = ('id', 'name', 'specialization', 'city', 'consultation_fee', 'approval_status', 'is_available')
    list_filter = ('approval_status', 'is_available', 'specialization')
    search_fields = ('user__username', 'user__first_name', 'user__last_name', 'specialization', 'city')
