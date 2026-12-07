from .models import Message, Notification, PatientProfile


def portal_badges(request):
    """Provide live unread message and notification counts plus role flags."""
    if not getattr(request, 'user', None) or not request.user.is_authenticated:
        return {
            'unread_notifications_count': 0,
            'unread_messages_count': 0,
            'doctor_unread_notifications_count': 0,
            'doctor_unread_messages_count': 0,
            'is_doctor_user': False,
            'is_patient_user': False,
            'is_admin_user': False,
        }

    user = request.user
    is_doctor_user = hasattr(user, 'doctor_profile')
    is_admin_user = bool(user.is_staff or user.is_superuser)
    is_patient_user = PatientProfile.objects.filter(user=user).exists()

    unread_notifications_count = Notification.objects.filter(
        user=user,
        is_read=False,
    ).count()

    if is_doctor_user:
        doctor_unread_messages_count = Message.objects.filter(
            doctor=user.doctor_profile,
            is_read=False,
        ).exclude(sender=user).count()
    else:
        doctor_unread_messages_count = 0

    if is_patient_user:
        unread_messages_count = Message.objects.filter(
            patient=user,
            is_read=False,
        ).exclude(sender=user).count()
    else:
        unread_messages_count = doctor_unread_messages_count

    return {
        'unread_notifications_count': unread_notifications_count,
        'unread_messages_count': unread_messages_count,
        'doctor_unread_notifications_count': unread_notifications_count if is_doctor_user else 0,
        'doctor_unread_messages_count': doctor_unread_messages_count,
        'is_doctor_user': is_doctor_user,
        'is_patient_user': is_patient_user,
        'is_admin_user': is_admin_user,
    }
