from django.contrib import admin
from .models import PatientProfile
# Register your models here.




@admin.register(PatientProfile)
class PatientProfileAdmin(admin.ModelAdmin):

    list_display = (
        'id',
        'user',
        'phone',
        'gender',
        'blood_group',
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
    )
