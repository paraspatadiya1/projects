from datetime import time
from functools import wraps

from django import forms
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout, update_session_auth_hash
from django.contrib.auth.forms import PasswordChangeForm, SetPasswordForm
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Avg, Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date

from common.access import (
    admin_perm_required,
    login_clear_failures,
    login_is_throttled,
    login_register_failure,
    safe_next_url,
    target_is_protected,
)
from doctor.models import Doctor
from patient.models import Appointment, Notification, PatientProfile, Review
from .models import AccountControl, ActivityLog, is_user_blocked, log_activity


def staff_required(view_func):
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect('administrator:login')
        if is_user_blocked(request.user):
            logout(request)
            messages.error(request, "This administrator account has been blocked.")
            return redirect('administrator:login')
        if not (request.user.is_staff or request.user.is_superuser):
            messages.error(request, "Administrator access is restricted to authorized staff.")
            if hasattr(request.user, 'doctor_profile'):
                return redirect('doctor:dashboard')
            return redirect('patient:dashboard')
        return view_func(request, *args, **kwargs)
    return _wrapped


def _protected(request, target, back_url, allow_self=False):
    """
    Return a redirect response when the acting admin may not touch `target`
    (another superuser, or themselves for block/deactivate/delete), else None.
    """
    if target_is_protected(request.user, target, allow_self=allow_self):
        if target.pk == request.user.pk and not allow_self:
            messages.error(request, "You cannot perform this action on your own account.")
        else:
            messages.error(request, "Only a superuser can change another superuser's account.")
        return redirect(back_url)
    return None


def _toggle_user_block(request, target_user, reason=''):
    control, _ = AccountControl.objects.get_or_create(user=target_user)
    control.is_blocked = not control.is_blocked
    if control.is_blocked:
        control.blocked_reason = reason or "Blocked by administrator"
        control.blocked_at = timezone.now()
    else:
        control.blocked_reason = ''
        control.blocked_at = None
    control.save()
    state = "blocked" if control.is_blocked else "unblocked"
    log_activity(
        request,
        request.user,
        f"User {target_user.username} {state}",
        'admin',
        f"Admin {request.user.username} {state} user {target_user.username}.",
    )
    return control.is_blocked


# =====================================================
# FORMS
# =====================================================

class AdminPatientCreateForm(forms.Form):
    full_name = forms.CharField(max_length=150)
    username = forms.CharField(max_length=150)
    email = forms.EmailField()
    phone = forms.CharField(max_length=15, required=False)
    date_of_birth = forms.DateField(required=False, widget=forms.DateInput(attrs={'type': 'date'}))
    gender = forms.ChoiceField(choices=[('', '---------')] + PatientProfile.GENDER_CHOICES, required=False)
    blood_group = forms.ChoiceField(choices=[('', '---------')] + PatientProfile.BLOOD_GROUP_CHOICES, required=False)
    city = forms.CharField(max_length=100, required=False)
    state = forms.CharField(max_length=100, required=False)
    pincode = forms.CharField(max_length=10, required=False)
    address = forms.CharField(required=False, widget=forms.Textarea(attrs={'rows': 2}))
    emergency_contact = forms.CharField(max_length=15, required=False)
    password1 = forms.CharField(widget=forms.PasswordInput)
    password2 = forms.CharField(widget=forms.PasswordInput)

    def clean_username(self):
        u = self.cleaned_data['username'].strip()
        if User.objects.filter(username__iexact=u).exists():
            raise forms.ValidationError("Username already exists.")
        return u

    def clean_email(self):
        e = self.cleaned_data['email'].strip().lower()
        if User.objects.filter(email__iexact=e).exists():
            raise forms.ValidationError("Email already exists.")
        return e

    def clean(self):
        cleaned = super().clean()
        p1, p2 = cleaned.get('password1'), cleaned.get('password2')
        if p1 and p2:
            if p1 != p2:
                self.add_error('password2', "Passwords do not match.")
            else:
                try:
                    validate_password(p1)
                except ValidationError as exc:
                    self.add_error('password1', exc)
        return cleaned


class AdminPatientEditForm(forms.ModelForm):
    full_name = forms.CharField(max_length=150)
    email = forms.EmailField()
    is_active = forms.BooleanField(required=False)

    class Meta:
        model = PatientProfile
        fields = [
            'phone', 'date_of_birth', 'gender', 'blood_group',
            'address', 'city', 'state', 'pincode', 'emergency_contact', 'email_verified',
        ]
        widgets = {
            'date_of_birth': forms.DateInput(attrs={'type': 'date'}),
            'address': forms.Textarea(attrs={'rows': 2}),
        }

    def __init__(self, *args, **kwargs):
        self.user_obj = kwargs.pop('user_obj')
        super().__init__(*args, **kwargs)
        self.fields['full_name'].initial = self.user_obj.get_full_name()
        self.fields['email'].initial = self.user_obj.email
        self.fields['is_active'].initial = self.user_obj.is_active

    def clean_email(self):
        email = self.cleaned_data['email'].strip().lower()
        if User.objects.filter(email__iexact=email).exclude(id=self.user_obj.id).exists():
            raise forms.ValidationError("Another user already uses this email.")
        return email


class AdminDoctorCreateForm(forms.Form):
    full_name = forms.CharField(max_length=150)
    username = forms.CharField(max_length=150)
    email = forms.EmailField()
    phone = forms.CharField(max_length=15, required=False)
    specialization = forms.CharField(max_length=150)
    qualification = forms.CharField(max_length=200)
    experience = forms.IntegerField(min_value=0, initial=0)
    license_number = forms.CharField(max_length=100, required=False)
    consultation_fee = forms.DecimalField(max_digits=10, decimal_places=2, min_value=0, initial=500)
    clinic_name = forms.CharField(max_length=200, required=False)
    clinic_address = forms.CharField(required=False, widget=forms.Textarea(attrs={'rows': 2}))
    city = forms.CharField(max_length=100, required=False)
    state = forms.CharField(max_length=100, required=False)
    available_days = forms.CharField(max_length=120, initial='Mon, Tue, Wed, Thu, Fri, Sat')
    available_from = forms.TimeField(initial=time(9, 0), widget=forms.TimeInput(attrs={'type': 'time'}))
    available_to = forms.TimeField(initial=time(18, 0), widget=forms.TimeInput(attrs={'type': 'time'}))
    slot_duration = forms.IntegerField(min_value=10, max_value=120, initial=30)
    approval_status = forms.ChoiceField(choices=Doctor.APPROVAL_STATUS, initial='Approved')
    is_available = forms.BooleanField(required=False, initial=True)
    password1 = forms.CharField(widget=forms.PasswordInput)
    password2 = forms.CharField(widget=forms.PasswordInput)

    def clean_username(self):
        u = self.cleaned_data['username'].strip()
        if User.objects.filter(username__iexact=u).exists():
            raise forms.ValidationError("Username already exists.")
        return u

    def clean_email(self):
        e = self.cleaned_data['email'].strip().lower()
        if User.objects.filter(email__iexact=e).exists():
            raise forms.ValidationError("Email already exists.")
        return e

    def clean_license_number(self):
        lic = (self.cleaned_data.get('license_number') or '').strip()
        if lic and Doctor.objects.filter(license_number__iexact=lic).exists():
            raise forms.ValidationError("License number already registered.")
        return lic or None

    def clean(self):
        cleaned = super().clean()
        p1, p2 = cleaned.get('password1'), cleaned.get('password2')
        if p1 and p2:
            if p1 != p2:
                self.add_error('password2', "Passwords do not match.")
            else:
                try:
                    validate_password(p1)
                except ValidationError as exc:
                    self.add_error('password1', exc)
        return cleaned


class AdminDoctorEditForm(forms.ModelForm):
    full_name = forms.CharField(max_length=150)
    email = forms.EmailField()
    is_active = forms.BooleanField(required=False)

    class Meta:
        model = Doctor
        fields = [
            'phone', 'specialization', 'qualification', 'experience',
            'license_number', 'consultation_fee', 'about',
            'clinic_name', 'clinic_address', 'city', 'state',
            'available_days', 'available_from', 'available_to', 'slot_duration',
            'approval_status', 'is_available',
        ]
        widgets = {
            'about': forms.Textarea(attrs={'rows': 3}),
            'clinic_address': forms.Textarea(attrs={'rows': 2}),
            'available_from': forms.TimeInput(attrs={'type': 'time'}),
            'available_to': forms.TimeInput(attrs={'type': 'time'}),
        }

    def __init__(self, *args, **kwargs):
        self.user_obj = kwargs.pop('user_obj')
        super().__init__(*args, **kwargs)
        self.fields['full_name'].initial = self.user_obj.get_full_name()
        self.fields['email'].initial = self.user_obj.email
        self.fields['is_active'].initial = self.user_obj.is_active

    def clean_email(self):
        email = self.cleaned_data['email'].strip().lower()
        if User.objects.filter(email__iexact=email).exclude(id=self.user_obj.id).exists():
            raise forms.ValidationError("Another user already uses this email.")
        return email


class AdminAppointmentEditForm(forms.ModelForm):
    class Meta:
        model = Appointment
        fields = ['doctor', 'appointment_date', 'appointment_time', 'status', 'reason']
        widgets = {
            'appointment_date': forms.DateInput(attrs={'type': 'date'}),
            'appointment_time': forms.TimeInput(attrs={'type': 'time'}),
            'reason': forms.Textarea(attrs={'rows': 3}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Only approved doctors can be assigned; keep the current doctor selectable
        # so an old appointment can still be edited after its doctor was un-approved.
        allowed = Q(approval_status='Approved')
        if self.instance and self.instance.pk:
            allowed |= Q(pk=self.instance.doctor_id)
        self.fields['doctor'].queryset = Doctor.objects.filter(allowed).select_related('user')

    def clean_reason(self):
        reason = (self.cleaned_data.get('reason') or '').strip()
        if not reason:
            raise forms.ValidationError("Please enter the reason for the visit.")
        return reason

    def clean(self):
        cleaned = super().clean()
        doctor = cleaned.get('doctor')
        day = cleaned.get('appointment_date')
        at = cleaned.get('appointment_time')
        status = cleaned.get('status')
        if doctor and day and at and status != 'Cancelled':
            clash = Appointment.objects.filter(
                doctor=doctor,
                appointment_date=day,
                appointment_time=at,
            ).exclude(status='Cancelled')
            if self.instance.pk:
                clash = clash.exclude(pk=self.instance.pk)
            if clash.exists():
                self.add_error(
                    'appointment_time',
                    "This doctor already has an appointment at that date and time.",
                )
        return cleaned


class AdminProfileForm(forms.Form):
    first_name = forms.CharField(max_length=150)
    last_name = forms.CharField(max_length=150, required=False)
    email = forms.EmailField()

    def __init__(self, *args, **kwargs):
        self.user_obj = kwargs.pop('user_obj', None)
        super().__init__(*args, **kwargs)

    def clean_email(self):
        email = self.cleaned_data['email'].strip().lower()
        others = User.objects.filter(email__iexact=email)
        if self.user_obj is not None:
            others = others.exclude(pk=self.user_obj.pk)
        if others.exists():
            raise forms.ValidationError("Another account already uses this email.")
        return email


# =====================================================
# AUTHENTICATION & DASHBOARD
# =====================================================

def admin_login(request):
    if request.user.is_authenticated and (request.user.is_staff or request.user.is_superuser):
        if not is_user_blocked(request.user):
            return redirect('administrator:home')

    error = None
    identifier = ''
    if request.method == 'POST':
        identifier = (request.POST.get('username') or '').strip()
        password = request.POST.get('password') or ''

        if login_is_throttled(request, identifier):
            error = "Too many failed sign-in attempts. Please wait 15 minutes and try again."
            log_activity(request, None, "Admin login throttled", 'auth', f"Too many attempts for '{identifier[:60]}'.")
        else:
            username = identifier
            if '@' in identifier:
                matched = User.objects.filter(email__iexact=identifier, is_staff=True).order_by('id').first()
                username = matched.username if matched else None

            user = authenticate(request, username=username, password=password) if username else None
            if user is not None:
                if is_user_blocked(user):
                    error = "This administrator account is blocked."
                    login_register_failure(request, identifier)
                elif not (user.is_staff or user.is_superuser):
                    error = "Access denied. Patients and doctors cannot sign in to the Administrator Console."
                    login_register_failure(request, identifier)
                    log_activity(request, user, "Unauthorized admin login attempt", 'auth', f"Non-admin {user.username} tried admin login.")
                elif not user.is_active:
                    error = "This administrator account is inactive."
                else:
                    login_clear_failures(request, identifier)
                    login(request, user)
                    log_activity(request, user, "Administrator signed in", 'auth', f"Admin {user.username} signed in.")
                    messages.success(request, "Signed in to Administrator Console.")
                    return redirect('administrator:home')
            else:
                error = "Invalid administrator credentials."
                login_register_failure(request, identifier)
                log_activity(request, None, "Failed admin login", 'auth', f"Failed admin sign-in for '{identifier[:60]}'.")

    return render(request, 'administrator/login.html', {'error': error, 'identifier': identifier})


def admin_logout(request):
    if request.method == 'POST':
        if request.user.is_authenticated:
            log_activity(request, request.user, "Administrator signed out", 'auth')
        logout(request)
        messages.info(request, "Signed out of Administrator Console.")
    return redirect('administrator:login')


@staff_required
def home(request):
    doctors_qs = Doctor.objects.select_related('user').order_by('-created_at')
    appointments_qs = Appointment.objects.select_related('patient', 'doctor', 'doctor__user').order_by(
        '-appointment_date', '-appointment_time'
    )
    patients_qs = PatientProfile.objects.select_related('user').order_by('-created_at')

    blocked_users_count = AccountControl.objects.filter(is_blocked=True).count()
    recent_logs = ActivityLog.objects.select_related('actor')[:8]

    context = {
        'doctors': doctors_qs[:10],
        'pending_doctor_list': doctors_qs.filter(approval_status='Pending')[:10],
        'appointments': appointments_qs[:10],
        'patients': patients_qs[:8],
        'recent_logs': recent_logs,
        'total_patients': patients_qs.count(),
        'total_doctors': doctors_qs.count(),
        'approved_doctors': doctors_qs.filter(approval_status='Approved').count(),
        'pending_doctors': doctors_qs.filter(approval_status='Pending').count(),
        'blocked_users': blocked_users_count,
        'total_appointments': appointments_qs.count(),
        'pending_appointments': appointments_qs.filter(status='Pending').count(),
        'confirmed_appointments': appointments_qs.filter(status='Confirmed').count(),
        'completed_appointments': appointments_qs.filter(status='Completed').count(),
        'cancelled_appointments': appointments_qs.filter(status='Cancelled').count(),
        'today_appointments': appointments_qs.filter(appointment_date=timezone.localdate()).count(),
        'total_reviews': Review.objects.count(),
    }
    return render(request, 'administrator/dashboard.html', context)


# =====================================================
# PATIENT MANAGEMENT
# =====================================================

@staff_required
def patients_list(request):
    q = (request.GET.get('q') or '').strip()
    status = (request.GET.get('status') or 'all').strip()

    qs = PatientProfile.objects.select_related('user', 'user__account_control').order_by('-created_at')
    if q:
        qs = qs.filter(
            Q(user__username__icontains=q)
            | Q(user__first_name__icontains=q)
            | Q(user__last_name__icontains=q)
            | Q(user__email__icontains=q)
            | Q(phone__icontains=q)
            | Q(city__icontains=q)
        )
    if status == 'blocked':
        qs = qs.filter(user__account_control__is_blocked=True)
    elif status == 'inactive':
        qs = qs.filter(user__is_active=False)
    elif status == 'active':
        qs = qs.filter(user__is_active=True).exclude(user__account_control__is_blocked=True)

    return render(request, 'administrator/patients.html', {
        'patients': qs,
        'q': q,
        'status': status,
    })


@staff_required
@admin_perm_required('auth.add_user')
def patient_add(request):
    form = AdminPatientCreateForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        data = form.cleaned_data
        parts = data['full_name'].strip().split(maxsplit=1)
        try:
            with transaction.atomic():
                user = User.objects.create_user(
                    username=data['username'],
                    email=data['email'],
                    password=data['password1'],
                    first_name=parts[0],
                    last_name=parts[1] if len(parts) > 1 else '',
                )
                profile = PatientProfile.objects.create(
                    user=user,
                    phone=data['phone'],
                    date_of_birth=data['date_of_birth'],
                    gender=data['gender'],
                    blood_group=data['blood_group'],
                    city=data['city'],
                    state=data['state'],
                    pincode=data['pincode'],
                    address=data['address'],
                    emergency_contact=data['emergency_contact'],
                )
            log_activity(request, request.user, f"Added patient {user.username}", 'patient', f"Created patient account {user.username}.")
            messages.success(request, f"Patient {user.get_full_name() or user.username} added.")
            return redirect('administrator:patient_details', patient_id=profile.id)
        except IntegrityError:
            form.add_error(None, "Could not create patient account.")

    return render(request, 'administrator/patient_form.html', {'form': form, 'mode': 'add'})


@staff_required
def patient_details(request, patient_id):
    profile = get_object_or_404(PatientProfile.objects.select_related('user'), id=patient_id)
    appointments = Appointment.objects.filter(patient=profile.user).select_related('doctor', 'doctor__user').order_by('-appointment_date', '-appointment_time')
    is_blocked = is_user_blocked(profile.user)
    return render(request, 'administrator/patient_details.html', {
        'patient_profile': profile,
        'appointments': appointments,
        'is_blocked': is_blocked,
    })


@staff_required
@admin_perm_required('auth.change_user')
def patient_edit(request, patient_id):
    profile = get_object_or_404(PatientProfile.objects.select_related('user'), id=patient_id)
    denied = _protected(request, profile.user, reverse('administrator:patient_details', args=[profile.id]), allow_self=True)
    if denied:
        return denied

    form = AdminPatientEditForm(request.POST or None, instance=profile, user_obj=profile.user)
    if request.method == 'POST' and form.is_valid():
        parts = form.cleaned_data['full_name'].strip().split(maxsplit=1)
        profile.user.first_name = parts[0]
        profile.user.last_name = parts[1] if len(parts) > 1 else ''
        profile.user.email = form.cleaned_data['email']
        # An admin can never lock themselves out through this form.
        profile.user.is_active = True if profile.user.pk == request.user.pk else form.cleaned_data['is_active']
        profile.user.save(update_fields=['first_name', 'last_name', 'email', 'is_active'])
        form.save()
        log_activity(request, request.user, f"Updated patient {profile.user.username}", 'patient')
        messages.success(request, "Patient profile updated.")
        return redirect('administrator:patient_details', patient_id=profile.id)

    return render(request, 'administrator/patient_form.html', {
        'form': form,
        'patient_profile': profile,
        'mode': 'edit',
    })


@staff_required
@admin_perm_required('auth.delete_user')
def patient_delete(request, patient_id):
    profile = get_object_or_404(PatientProfile.objects.select_related('user'), id=patient_id)
    details_url = reverse('administrator:patient_details', args=[profile.id])
    denied = _protected(request, profile.user, details_url)
    if denied:
        return denied

    if request.method == 'POST':
        target_user = profile.user

        # Never delete an account that also holds another role.
        if target_user.is_staff or hasattr(target_user, 'doctor_profile'):
            messages.error(request, "This account also has a doctor or administrator role and cannot be deleted here.")
            return redirect(details_url)

        appt_count = Appointment.objects.filter(patient=target_user).count()
        if appt_count and not request.POST.get('delete_history'):
            messages.error(
                request,
                f"{target_user.username} has {appt_count} appointment(s). Tick 'also delete appointment history' "
                "to confirm, or block / deactivate the account instead.",
            )
            return redirect(details_url)

        username = target_user.username
        with transaction.atomic():
            target_user.delete()
        log_activity(
            request, request.user, f"Deleted patient {username}", 'patient',
            f"Deleted patient {username} and {appt_count} appointment(s).",
        )
        messages.success(request, f"Patient {username} was deleted.")
    return redirect('administrator:patients')


@staff_required
@admin_perm_required('auth.change_user')
def patient_toggle_block(request, patient_id):
    profile = get_object_or_404(PatientProfile.objects.select_related('user'), id=patient_id)
    default_url = reverse('administrator:patient_details', args=[profile.id])
    denied = _protected(request, profile.user, default_url)
    if denied:
        return denied
    if request.method == 'POST':
        blocked = _toggle_user_block(request, profile.user, request.POST.get('reason', ''))
        messages.info(request, f"Patient {profile.user.username} is now {'blocked' if blocked else 'unblocked'}.")
    return redirect(safe_next_url(request, default_url))


@staff_required
@admin_perm_required('auth.change_user')
def patient_toggle_active(request, patient_id):
    profile = get_object_or_404(PatientProfile.objects.select_related('user'), id=patient_id)
    default_url = reverse('administrator:patient_details', args=[profile.id])
    denied = _protected(request, profile.user, default_url)
    if denied:
        return denied
    if request.method == 'POST':
        profile.user.is_active = not profile.user.is_active
        profile.user.save(update_fields=['is_active'])
        state = "activated" if profile.user.is_active else "deactivated"
        log_activity(request, request.user, f"Patient {profile.user.username} {state}", 'patient')
        messages.info(request, f"Patient {profile.user.username} account {state}.")
    return redirect(safe_next_url(request, default_url))


@staff_required
@admin_perm_required('auth.change_user')
def patient_reset_password(request, patient_id):
    profile = get_object_or_404(PatientProfile.objects.select_related('user'), id=patient_id)
    denied = _protected(request, profile.user, reverse('administrator:patient_details', args=[profile.id]), allow_self=True)
    if denied:
        return denied
    form = SetPasswordForm(profile.user, request.POST or None)
    if request.method == 'POST' and form.is_valid():
        form.save()
        log_activity(request, request.user, f"Reset password for patient {profile.user.username}", 'patient')
        Notification.objects.create(
            user=profile.user,
            title="Password reset by administrator",
            message="Your account password was reset by an administrator. Please use your new password to sign in.",
            category='account',
        )
        messages.success(request, f"Password securely reset for {profile.user.username}.")
        return redirect('administrator:patient_details', patient_id=profile.id)

    return render(request, 'administrator/patient_reset_password.html', {
        'patient_profile': profile,
        'form': form,
    })


# =====================================================
# DOCTOR MANAGEMENT
# =====================================================

@staff_required
def doctors_list(request):
    q = (request.GET.get('q') or '').strip()
    approval = (request.GET.get('approval') or 'all').strip()
    specialization = (request.GET.get('specialization') or '').strip()

    qs = Doctor.objects.select_related('user', 'user__account_control').order_by('-created_at')
    if q:
        qs = qs.filter(
            Q(user__username__icontains=q)
            | Q(user__first_name__icontains=q)
            | Q(user__last_name__icontains=q)
            | Q(user__email__icontains=q)
            | Q(specialization__icontains=q)
            | Q(city__icontains=q)
        )
    if approval in {'Pending', 'Approved', 'Rejected'}:
        qs = qs.filter(approval_status=approval)
    else:
        approval = 'all'
    if specialization:
        qs = qs.filter(specialization__iexact=specialization)

    specialization_summary = (
        Doctor.objects.values('specialization')
        .annotate(doctor_count=Count('id'), avg_fee=Avg('consultation_fee'))
        .order_by('specialization')
    )

    return render(request, 'administrator/doctors.html', {
        'doctors': qs,
        'q': q,
        'approval': approval,
        'selected_specialization': specialization,
        'specialization_summary': specialization_summary,
    })


@staff_required
@admin_perm_required('auth.add_user', 'doctor.add_doctor')
def doctor_add(request):
    form = AdminDoctorCreateForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        data = form.cleaned_data
        parts = data['full_name'].strip().split(maxsplit=1)
        try:
            with transaction.atomic():
                user = User.objects.create_user(
                    username=data['username'],
                    email=data['email'],
                    password=data['password1'],
                    first_name=parts[0],
                    last_name=parts[1] if len(parts) > 1 else '',
                )
                doctor = Doctor.objects.create(
                    user=user,
                    phone=data['phone'],
                    specialization=data['specialization'],
                    qualification=data['qualification'],
                    experience=data['experience'],
                    license_number=data['license_number'],
                    consultation_fee=data['consultation_fee'],
                    clinic_name=data['clinic_name'],
                    clinic_address=data['clinic_address'],
                    city=data['city'],
                    state=data['state'],
                    available_days=data['available_days'],
                    available_from=data['available_from'],
                    available_to=data['available_to'],
                    slot_duration=data['slot_duration'],
                    approval_status=data['approval_status'],
                    is_available=data['is_available'],
                )
            log_activity(request, request.user, f"Added doctor Dr. {doctor.name}", 'doctor')
            messages.success(request, f"Doctor Dr. {doctor.name} created ({doctor.approval_status}).")
            return redirect('administrator:doctor_details', doctor_id=doctor.id)
        except IntegrityError:
            form.add_error(None, "Could not create doctor account.")

    return render(request, 'administrator/doctor_form.html', {'form': form, 'mode': 'add'})


@staff_required
def doctor_details(request, doctor_id):
    doctor = get_object_or_404(Doctor.objects.select_related('user'), id=doctor_id)
    appointments = Appointment.objects.filter(doctor=doctor).select_related('patient').order_by('-appointment_date', '-appointment_time')
    is_blocked = is_user_blocked(doctor.user)
    return render(request, 'administrator/doctor_details.html', {
        'doctor': doctor,
        'appointments': appointments,
        'is_blocked': is_blocked,
    })


@staff_required
@admin_perm_required('doctor.change_doctor')
def doctor_edit(request, doctor_id):
    doctor = get_object_or_404(Doctor.objects.select_related('user'), id=doctor_id)
    denied = _protected(request, doctor.user, reverse('administrator:doctor_details', args=[doctor.id]), allow_self=True)
    if denied:
        return denied

    form = AdminDoctorEditForm(request.POST or None, instance=doctor, user_obj=doctor.user)
    if request.method == 'POST' and form.is_valid():
        parts = form.cleaned_data['full_name'].strip().split(maxsplit=1)
        doctor.user.first_name = parts[0]
        doctor.user.last_name = parts[1] if len(parts) > 1 else ''
        doctor.user.email = form.cleaned_data['email']
        doctor.user.is_active = True if doctor.user.pk == request.user.pk else form.cleaned_data['is_active']
        doctor.user.save(update_fields=['first_name', 'last_name', 'email', 'is_active'])
        form.save()
        log_activity(request, request.user, f"Updated doctor Dr. {doctor.name}", 'doctor')
        messages.success(request, f"Dr. {doctor.name} updated.")
        return redirect('administrator:doctor_details', doctor_id=doctor.id)

    return render(request, 'administrator/doctor_form.html', {
        'form': form,
        'doctor': doctor,
        'mode': 'edit',
    })


@staff_required
@admin_perm_required('auth.delete_user', 'doctor.delete_doctor')
def doctor_delete(request, doctor_id):
    doctor = get_object_or_404(Doctor.objects.select_related('user'), id=doctor_id)
    details_url = reverse('administrator:doctor_details', args=[doctor.id])
    denied = _protected(request, doctor.user, details_url)
    if denied:
        return denied

    if request.method == 'POST':
        if doctor.user.is_staff or hasattr(doctor.user, 'patient_profile'):
            messages.error(request, "This account also has a patient or administrator role and cannot be deleted here.")
            return redirect(details_url)

        appt_count = Appointment.objects.filter(doctor=doctor).count()
        if appt_count > 0:
            messages.error(
                request,
                f"Cannot delete Dr. {doctor.name} because {appt_count} appointment(s) are linked to this doctor. "
                "Deactivate or block the account instead, or reassign/cancel appointments first.",
            )
            return redirect(details_url)

        name = doctor.name
        user_obj = doctor.user
        with transaction.atomic():
            user_obj.delete()
        log_activity(request, request.user, f"Deleted doctor Dr. {name}", 'doctor')
        messages.success(request, f"Doctor Dr. {name} was deleted.")
    return redirect('administrator:doctors')


@staff_required
@admin_perm_required('doctor.change_doctor')
def doctor_action(request, doctor_id):
    doctor = get_object_or_404(Doctor.objects.select_related('user'), id=doctor_id)
    default_url = reverse('administrator:doctors')

    if request.method == 'POST':
        action = request.POST.get('action')

        if action in {'toggle_block', 'toggle_active'}:
            denied = _protected(request, doctor.user, default_url)
            if denied:
                return denied
            if not request.user.has_perm('auth.change_user'):
                messages.error(request, "You do not have permission to perform this action.")
                return redirect(safe_next_url(request, default_url))

        if action in {'Approved', 'Rejected', 'Pending'}:
            doctor.approval_status = action
            doctor.save(update_fields=['approval_status', 'updated_at'])
            Notification.objects.create(
                user=doctor.user,
                title=f"Doctor profile {action.lower()}",
                message=(
                    "Your doctor account has been approved. You can now sign in and receive appointments."
                    if action == 'Approved'
                    else f"Your doctor account status has been updated to {action}."
                ),
                category='account',
                link=reverse('doctor:dashboard') if action == 'Approved' else '',
            )
            log_activity(request, request.user, f"Dr. {doctor.name} marked {action}", 'doctor')
            messages.success(request, f"Dr. {doctor.name} status updated to {action}.")
        elif action == 'toggle_availability':
            doctor.is_available = not doctor.is_available
            doctor.save(update_fields=['is_available', 'updated_at'])
            state = "available" if doctor.is_available else "unavailable"
            log_activity(request, request.user, f"Dr. {doctor.name} marked {state}", 'doctor')
            messages.info(request, f"Dr. {doctor.name} is now {state}.")
        elif action == 'toggle_block':
            blocked = _toggle_user_block(request, doctor.user, request.POST.get('reason', ''))
            messages.info(request, f"Dr. {doctor.name} is now {'blocked' if blocked else 'unblocked'}.")
        elif action == 'toggle_active':
            doctor.user.is_active = not doctor.user.is_active
            doctor.user.save(update_fields=['is_active'])
            state = "activated" if doctor.user.is_active else "deactivated"
            log_activity(request, request.user, f"Dr. {doctor.name} account {state}", 'doctor')
            messages.info(request, f"Dr. {doctor.name} account {state}.")

    return redirect(safe_next_url(request, default_url))


@staff_required
@admin_perm_required('auth.change_user')
def doctor_reset_password(request, doctor_id):
    doctor = get_object_or_404(Doctor.objects.select_related('user'), id=doctor_id)
    denied = _protected(request, doctor.user, reverse('administrator:doctor_details', args=[doctor.id]), allow_self=True)
    if denied:
        return denied
    form = SetPasswordForm(doctor.user, request.POST or None)
    if request.method == 'POST' and form.is_valid():
        form.save()
        log_activity(request, request.user, f"Reset password for Dr. {doctor.name}", 'doctor')
        Notification.objects.create(
            user=doctor.user,
            title="Password reset by administrator",
            message="Your doctor portal password was reset by an administrator.",
            category='account',
        )
        messages.success(request, f"Password securely reset for Dr. {doctor.name}.")
        return redirect('administrator:doctor_details', doctor_id=doctor.id)

    return render(request, 'administrator/doctor_reset_password.html', {
        'doctor': doctor,
        'form': form,
    })


# =====================================================
# APPOINTMENT MANAGEMENT
# =====================================================

@staff_required
def appointments_list(request):
    q = (request.GET.get('q') or '').strip()
    doctor_id = (request.GET.get('doctor') or '').strip()
    patient_id = (request.GET.get('patient') or '').strip()
    date_filter = (request.GET.get('date') or '').strip()
    status = (request.GET.get('status') or 'all').strip()

    qs = Appointment.objects.select_related('patient', 'doctor', 'doctor__user').order_by('-appointment_date', '-appointment_time')
    if q:
        qs = qs.filter(
            Q(patient__username__icontains=q)
            | Q(patient__first_name__icontains=q)
            | Q(patient__last_name__icontains=q)
            | Q(doctor__user__first_name__icontains=q)
            | Q(doctor__user__last_name__icontains=q)
            | Q(reason__icontains=q)
        )
    if doctor_id.isdigit():
        qs = qs.filter(doctor_id=int(doctor_id))
    if patient_id.isdigit():
        qs = qs.filter(patient_id=int(patient_id))
    if date_filter:
        try:
            parsed_date = parse_date(date_filter)
        except ValueError:
            parsed_date = None
        if parsed_date is None:
            messages.warning(request, "The date filter was not a valid date and was ignored.")
            date_filter = ''
        else:
            qs = qs.filter(appointment_date=parsed_date)
    if status in {'Pending', 'Confirmed', 'Completed', 'Cancelled'}:
        qs = qs.filter(status=status)
    else:
        status = 'all'

    doctors = Doctor.objects.select_related('user').order_by('user__first_name')
    patients = User.objects.filter(patient_profile__isnull=False).order_by('first_name', 'username')

    return render(request, 'administrator/appointments.html', {
        'appointments': qs,
        'doctors': doctors,
        'patients': patients,
        'q': q,
        'selected_doctor': doctor_id,
        'selected_patient': patient_id,
        'selected_date': date_filter,
        'selected_status': status,
    })


@staff_required
def appointment_details(request, appointment_id):
    appointment = get_object_or_404(
        Appointment.objects.select_related('patient', 'doctor', 'doctor__user'),
        id=appointment_id,
    )
    patient_profile = PatientProfile.objects.filter(user=appointment.patient).first()
    return render(request, 'administrator/appointment_details.html', {
        'appointment': appointment,
        'patient_profile': patient_profile,
    })


@staff_required
@admin_perm_required('patient.change_appointment')
def appointment_edit(request, appointment_id):
    appointment = get_object_or_404(
        Appointment.objects.select_related('patient', 'doctor', 'doctor__user'),
        id=appointment_id,
    )
    original_doctor = appointment.doctor  # captured before the form mutates the instance
    form = AdminAppointmentEditForm(request.POST or None, instance=appointment)
    if request.method == 'POST' and form.is_valid():
        updated = form.save()
        Notification.objects.create(
            user=updated.patient,
            title=f"Appointment #{updated.id} updated",
            message=(
                f"Your appointment is scheduled with Dr. {updated.doctor.name} on "
                f"{updated.appointment_date:%d %b %Y} at {updated.appointment_time:%I:%M %p} ({updated.status})."
            ),
            category='appointment',
            link=reverse('patient:appointment_details', args=[updated.id]),
        )
        Notification.objects.create(
            user=updated.doctor.user,
            title=f"Appointment #{updated.id} updated by administrator",
            message=(
                f"{updated.patient.get_full_name() or updated.patient.username} - "
                f"{updated.appointment_date:%d %b %Y} at {updated.appointment_time:%I:%M %p} ({updated.status})."
            ),
            category='appointment',
            link=reverse('doctor:appointment_details', args=[updated.id]),
        )
        if original_doctor.pk != updated.doctor_id:
            Notification.objects.create(
                user=original_doctor.user,
                title=f"Appointment #{updated.id} reassigned",
                message=f"An administrator moved this appointment to Dr. {updated.doctor.name}.",
                category='appointment',
            )
        log_activity(request, request.user, f"Edited appointment #{updated.id}", 'appointment')
        messages.success(request, f"Appointment #{updated.id} updated.")
        return redirect('administrator:appointment_details', appointment_id=updated.id)

    return render(request, 'administrator/appointment_edit.html', {
        'appointment': appointment,
        'form': form,
    })


@staff_required
@admin_perm_required('patient.change_appointment')
def appointment_cancel(request, appointment_id):
    appointment = get_object_or_404(Appointment.objects.select_related('patient', 'doctor', 'doctor__user'), id=appointment_id)
    if request.method == 'POST':
        if appointment.status == 'Cancelled':
            messages.info(request, f"Appointment #{appointment.id} is already cancelled.")
        else:
            appointment.status = 'Cancelled'
            appointment.save(update_fields=['status', 'updated_at'])
            Notification.objects.create(
                user=appointment.patient,
                title=f"Appointment #{appointment.id} cancelled",
                message=f"An administrator cancelled your appointment with Dr. {appointment.doctor.name}.",
                category='appointment',
                link=reverse('patient:appointment_details', args=[appointment.id]),
            )
            Notification.objects.create(
                user=appointment.doctor.user,
                title=f"Appointment #{appointment.id} cancelled by administrator",
                message=(
                    f"{appointment.appointment_date:%d %b %Y} at {appointment.appointment_time:%I:%M %p} "
                    f"with {appointment.patient.get_full_name() or appointment.patient.username}."
                ),
                category='appointment',
                link=reverse('doctor:appointments'),
            )
            log_activity(request, request.user, f"Cancelled appointment #{appointment.id}", 'appointment')
            messages.info(request, f"Appointment #{appointment.id} cancelled.")
    return redirect(safe_next_url(request, reverse('administrator:appointments')))


@staff_required
@admin_perm_required('patient.change_appointment')
def appointment_action(request, appointment_id):
    appointment = get_object_or_404(Appointment.objects.select_related('patient', 'doctor', 'doctor__user'), id=appointment_id)
    if request.method == 'POST':
        new_status = request.POST.get('status')
        if new_status in {'Pending', 'Confirmed', 'Completed', 'Cancelled'} and new_status != appointment.status:
            appointment.status = new_status
            appointment.save(update_fields=['status', 'updated_at'])
            Notification.objects.create(
                user=appointment.patient,
                title=f"Appointment #{appointment.id} {new_status.lower()}",
                message=(
                    f"An administrator set your appointment with Dr. {appointment.doctor.name} on "
                    f"{appointment.appointment_date:%d %b %Y} to {new_status}."
                ),
                category='appointment',
                link=reverse('patient:appointment_details', args=[appointment.id]),
            )
            log_activity(request, request.user, f"Appointment #{appointment.id} -> {new_status}", 'appointment')
            messages.success(request, f"Appointment #{appointment.id} updated to {new_status}.")
    return redirect(safe_next_url(request, reverse('administrator:appointments')))


# =====================================================
# USERS, ADMIN SETTINGS & ACTIVITY LOGS
# =====================================================

@staff_required
def users_list(request):
    q = (request.GET.get('q') or '').strip()
    role = (request.GET.get('role') or 'all').strip()

    qs = User.objects.select_related('account_control').order_by('-date_joined')
    if q:
        qs = qs.filter(
            Q(username__icontains=q)
            | Q(first_name__icontains=q)
            | Q(last_name__icontains=q)
            | Q(email__icontains=q)
        )
    if role == 'admin':
        qs = qs.filter(Q(is_staff=True) | Q(is_superuser=True))
    elif role == 'doctor':
        qs = qs.filter(doctor_profile__isnull=False)
    elif role == 'patient':
        qs = qs.filter(patient_profile__isnull=False)

    return render(request, 'administrator/users.html', {
        'users': qs,
        'q': q,
        'role': role,
    })


@staff_required
@admin_perm_required('auth.change_user')
def user_toggle_block(request, user_id):
    target = get_object_or_404(User, id=user_id)
    denied = _protected(request, target, reverse('administrator:users'))
    if denied:
        return denied
    if request.method == 'POST':
        blocked = _toggle_user_block(request, target, request.POST.get('reason', ''))
        messages.info(request, f"User {target.username} {'blocked' if blocked else 'unblocked'}.")
    return redirect('administrator:users')


@staff_required
@admin_perm_required('auth.change_user')
def user_toggle_active(request, user_id):
    target = get_object_or_404(User, id=user_id)
    denied = _protected(request, target, reverse('administrator:users'))
    if denied:
        return denied
    if request.method == 'POST':
        target.is_active = not target.is_active
        target.save(update_fields=['is_active'])
        state = "activated" if target.is_active else "deactivated"
        log_activity(request, request.user, f"User {target.username} {state}", 'admin')
        messages.info(request, f"User {target.username} {state}.")
    return redirect('administrator:users')


@staff_required
def admin_settings(request):
    profile_form = AdminProfileForm(
        request.POST if request.POST.get('form_type') == 'profile' else None,
        user_obj=request.user,
        initial={
            'first_name': request.user.first_name,
            'last_name': request.user.last_name,
            'email': request.user.email,
        },
    )
    password_form = PasswordChangeForm(
        request.user,
        request.POST if request.POST.get('form_type') == 'password' else None,
    )

    if request.method == 'POST':
        form_type = request.POST.get('form_type')
        if form_type == 'profile' and profile_form.is_valid():
            request.user.first_name = profile_form.cleaned_data['first_name']
            request.user.last_name = profile_form.cleaned_data['last_name']
            request.user.email = profile_form.cleaned_data['email']
            request.user.save(update_fields=['first_name', 'last_name', 'email'])
            log_activity(request, request.user, "Updated administrator profile", 'admin')
            messages.success(request, "Administrator profile updated.")
            return redirect('administrator:settings')
        elif form_type == 'password' and password_form.is_valid():
            user = password_form.save()
            update_session_auth_hash(request, user)
            log_activity(request, user, "Changed administrator password", 'auth')
            messages.success(request, "Administrator password updated.")
            return redirect('administrator:settings')

    return render(request, 'administrator/settings.html', {
        'profile_form': profile_form,
        'password_form': password_form,
    })


@staff_required
def activity_logs(request):
    category = (request.GET.get('category') or 'all').strip()
    q = (request.GET.get('q') or '').strip()

    qs = ActivityLog.objects.select_related('actor').order_by('-created_at')
    if category in {'auth', 'patient', 'doctor', 'appointment', 'admin'}:
        qs = qs.filter(category=category)
    if q:
        qs = qs.filter(
            Q(action__icontains=q)
            | Q(description__icontains=q)
            | Q(actor__username__icontains=q)
        )

    return render(request, 'administrator/activity_logs.html', {
        'logs': qs[:150],
        'category': category,
        'q': q,
    })
