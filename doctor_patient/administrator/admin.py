from django.contrib import admin
from .models import AccountControl, ActivityLog


@admin.register(AccountControl)
class AccountControlAdmin(admin.ModelAdmin):
    list_display = ('user', 'is_blocked', 'blocked_reason', 'blocked_at', 'updated_at')
    list_filter = ('is_blocked',)
    search_fields = ('user__username', 'user__email', 'blocked_reason')


@admin.register(ActivityLog)
class ActivityLogAdmin(admin.ModelAdmin):
    list_display = ('created_at', 'category', 'actor', 'action', 'ip_address')
    list_filter = ('category', 'created_at')
    search_fields = ('actor__username', 'action', 'description')
