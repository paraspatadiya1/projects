import json
from datetime import datetime, time
from functools import wraps
from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import PasswordChangeForm
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.contrib.auth.tokens import default_token_generator
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.db import IntegrityError, transaction
from django.db.models import Avg, Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.encoding import force_bytes, force_str
from django.utils.http import (
    url_has_allowed_host_and_scheme,
    urlsafe_base64_decode,
    urlsafe_base64_encode,
)

from administrator.models import is_user_blocked, log_activity
from common.access import bookable_doctors
from doctor.models import Doctor
from .models import Appointment, Message, Notification, PatientProfile, Review


def patient_required(view_func):
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            login_url = reverse('patient:login')
            return redirect(f"{login_url}?next={request.get_full_path()}")
        if is_user_blocked(request.user):
            logout(request)
            messages.error(request, "Your account has been blocked by an administrator.")
            return redirect('patient:login')
        has_patient = PatientProfile.objects.filter(user=request.user).exists()
        if not has_patient:
            if hasattr(request.user, 'doctor_profile'):
                messages.warning(request, "Please use the Doctor Portal for doctor actions.")
                return redirect('doctor:dashboard')
            if request.user.is_staff or request.user.is_superuser:
                messages.warning(request, "Please use the Administrator Console for admin actions.")
                return redirect('administrator:home')
        return view_func(request, *args, **kwargs)
    return _wrapped


CLINIC_TIME_SLOTS = [
    ('09:00', '09:00 AM'),
    ('09:30', '09:30 AM'),
    ('10:00', '10:00 AM'),
    ('10:30', '10:30 AM'),
    ('11:00', '11:00 AM'),
    ('11:30', '11:30 AM'),
    ('12:00', '12:00 PM'),
    ('12:30', '12:30 PM'),
    ('14:00', '02:00 PM'),
    ('14:30', '02:30 PM'),
    ('15:00', '03:00 PM'),
    ('15:30', '03:30 PM'),
    ('16:00', '04:00 PM'),
    ('16:30', '04:30 PM'),
    ('17:00', '05:00 PM'),
    ('17:30', '05:30 PM'),
    ('18:00', '06:00 PM'),
]


def _create_notification(user, title, message, category='account', link=''):
    Notification.objects.create(
        user=user,
        title=title,
        message=message,
        category=category,
        link=link,
    )


def _booked_slots_for_doctor(doctor, exclude_appointment_id=None):
    qs = Appointment.objects.filter(
        doctor=doctor,
        appointment_date__gte=timezone.localdate(),
    ).exclude(status='Cancelled')
    if exclude_appointment_id:
        qs = qs.exclude(id=exclude_appointment_id)

    slots_by_date = {}
    for appt in qs:
        date_key = appt.appointment_date.strftime('%Y-%m-%d')
        slots_by_date.setdefault(date_key, []).append(
            appt.appointment_time.strftime('%H:%M')
        )
    return slots_by_date


# =====================================================
# FORMS
# =====================================================

class PatientRegistrationForm(forms.Form):

    full_name = forms.CharField(max_length=150, required=True)
    email = forms.EmailField(required=True)
    username = forms.CharField(max_length=150, required=True)
    phone = forms.CharField(max_length=15, required=False)
    password1 = forms.CharField(required=True, widget=forms.PasswordInput)
    password2 = forms.CharField(required=True, widget=forms.PasswordInput)

    def clean_full_name(self):
        full_name = self.cleaned_data['full_name'].strip()
        if not full_name:
            raise forms.ValidationError("Please enter your full name.")
        return full_name

    def clean_username(self):
        username = self.cleaned_data['username'].strip()
        if User.objects.filter(username__iexact=username).exists():
            raise forms.ValidationError("This username is already taken.")
        return username

    def clean_email(self):
        email = self.cleaned_data['email'].strip().lower()
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("An account with this email already exists.")
        return email

    def clean_phone(self):
        phone = self.cleaned_data['phone'].strip()
        cleaned = phone.replace('+', '').replace('-', '').replace(' ', '')
        if phone and not cleaned.isdigit():
            raise forms.ValidationError("Please enter a valid phone number.")
        return phone

    def clean(self):
        cleaned_data = super().clean()
        password1 = cleaned_data.get('password1')
        password2 = cleaned_data.get('password2')

        if password1 and password2:
            if password1 != password2:
                self.add_error('password2', "Passwords do not match.")
            else:
                try:
                    validate_password(password1)
                except ValidationError as error:
                    self.add_error('password1', error)

        return cleaned_data


class PatientLoginForm(forms.Form):
    username = forms.CharField(max_length=150, required=True)
    password = forms.CharField(required=True, widget=forms.PasswordInput)


class PatientProfileForm(forms.ModelForm):

    full_name = forms.CharField(max_length=150, required=True)

    class Meta:
        model = PatientProfile
        fields = [
            'profile_picture',
            'phone',
            'date_of_birth',
            'gender',
            'blood_group',
            'address',
            'city',
            'state',
            'pincode',
            'emergency_contact',
        ]
        widgets = {
            'profile_picture': forms.FileInput(attrs={'accept': 'image/*'}),
            'phone': forms.TextInput(attrs={'placeholder': 'Your phone number'}),
            'date_of_birth': forms.DateInput(attrs={'type': 'date'}),
            'gender': forms.Select(),
            'blood_group': forms.Select(),
            'address': forms.Textarea(attrs={'rows': 3, 'placeholder': 'Your address'}),
            'city': forms.TextInput(attrs={'placeholder': 'City'}),
            'state': forms.TextInput(attrs={'placeholder': 'State'}),
            'pincode': forms.TextInput(attrs={'placeholder': 'Pincode'}),
            'emergency_contact': forms.TextInput(attrs={'placeholder': 'Emergency contact'}),
        }

    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        super().__init__(*args, **kwargs)
        if user:
            self.fields['full_name'].initial = user.get_full_name()
        self.fields['full_name'].widget.attrs.update({'placeholder': 'Your full name'})

    def clean_full_name(self):
        full_name = self.cleaned_data['full_name'].strip()
        if not full_name:
            raise forms.ValidationError("Please enter your full name.")
        return full_name

    def clean_profile_picture(self):
        picture = self.cleaned_data.get('profile_picture')
        # Only freshly uploaded files carry a content_type / size worth checking.
        if picture and hasattr(picture, 'content_type') and picture.size > 2 * 1024 * 1024:
            raise forms.ValidationError("Profile picture must be smaller than 2 MB.")
        return picture

    def clean_phone(self):
        phone = (self.cleaned_data.get('phone') or '').strip()
        cleaned = phone.replace('+', '').replace('-', '').replace(' ', '')
        if phone and not cleaned.isdigit():
            raise forms.ValidationError("Please enter a valid phone number.")
        return phone

    def clean_emergency_contact(self):
        contact = (self.cleaned_data.get('emergency_contact') or '').strip()
        cleaned = contact.replace('+', '').replace('-', '').replace(' ', '')
        if contact and not cleaned.isdigit():
            raise forms.ValidationError("Please enter a valid emergency contact number.")
        return contact


class AppointmentForm(forms.ModelForm):

    class Meta:
        model = Appointment
        fields = [
            'appointment_date',
            'appointment_time',
            'reason',
        ]
        widgets = {
            'appointment_date': forms.DateInput(attrs={'type': 'date'}),
            'appointment_time': forms.TimeInput(attrs={'type': 'time'}),
            'reason': forms.Textarea(attrs={
                'rows': 4,
                'placeholder': 'Briefly describe the reason for your visit',
            }),
        }

    def __init__(self, *args, **kwargs):
        self.doctor = kwargs.pop('doctor')
        super().__init__(*args, **kwargs)

    def clean_appointment_date(self):
        appointment_date = self.cleaned_data['appointment_date']
        if appointment_date < timezone.localdate():
            raise forms.ValidationError("You cannot book an appointment in the past.")
        return appointment_date

    def clean_reason(self):
        reason = (self.cleaned_data.get('reason') or '').strip()
        if not reason:
            raise forms.ValidationError("Please describe the reason for your visit.")
        return reason

    def clean(self):
        cleaned_data = super().clean()
        appointment_date = cleaned_data.get('appointment_date')
        appointment_time = cleaned_data.get('appointment_time')

        if appointment_date and appointment_time:
            if not self.doctor.works_on(appointment_date):
                self.add_error(
                    'appointment_date',
                    f"Dr. {self.doctor.name} does not see patients on {appointment_date:%A}s. "
                    f"Available days: {self.doctor.available_days}.",
                )
                return cleaned_data

            if not self.doctor.within_hours(appointment_time):
                self.add_error(
                    'appointment_time',
                    f"Please choose a time between {self.doctor.available_from:%I:%M %p} "
                    f"and {self.doctor.available_to:%I:%M %p}.",
                )
                return cleaned_data

            now_local = timezone.localtime()
            if appointment_date == now_local.date() and appointment_time < now_local.time().replace(second=0, microsecond=0):
                self.add_error(
                    'appointment_time',
                    "Please choose an upcoming time slot for today.",
                )
                return cleaned_data

            existing = Appointment.objects.filter(
                doctor=self.doctor,
                appointment_date=appointment_date,
                appointment_time=appointment_time,
            ).exclude(status='Cancelled')

            if existing.exists():
                self.add_error(
                    'appointment_time',
                    "This time slot is already booked. Please choose another time.",
                )

        return cleaned_data


class RescheduleAppointmentForm(forms.Form):
    appointment_date = forms.DateField(required=True)
    appointment_time = forms.CharField(required=True)
    reason = forms.CharField(required=False, widget=forms.Textarea)

    def __init__(self, *args, **kwargs):
        self.appointment = kwargs.pop('appointment')
        super().__init__(*args, **kwargs)

    def clean_appointment_date(self):
        appointment_date = self.cleaned_data['appointment_date']
        if appointment_date < timezone.localdate():
            raise forms.ValidationError("You cannot reschedule an appointment to a past date.")
        return appointment_date

    def clean_appointment_time(self):
        raw_time = (self.cleaned_data.get('appointment_time') or '').strip()
        for fmt in ('%H:%M', '%H:%M:%S'):
            try:
                return datetime.strptime(raw_time, fmt).time()
            except ValueError:
                continue
        raise forms.ValidationError("Please choose a valid appointment time.")

    def clean(self):
        cleaned_data = super().clean()
        appointment_date = cleaned_data.get('appointment_date')
        appointment_time = cleaned_data.get('appointment_time')

        if appointment_date and isinstance(appointment_time, time):
            doctor = self.appointment.doctor
            if not doctor.works_on(appointment_date):
                self.add_error(
                    'appointment_date',
                    f"Dr. {doctor.name} does not see patients on {appointment_date:%A}s. "
                    f"Available days: {doctor.available_days}.",
                )
                return cleaned_data

            if not doctor.within_hours(appointment_time):
                self.add_error(
                    'appointment_time',
                    f"Please choose a time between {doctor.available_from:%I:%M %p} "
                    f"and {doctor.available_to:%I:%M %p}.",
                )
                return cleaned_data

            now_local = timezone.localtime()
            if appointment_date == now_local.date() and appointment_time < now_local.time().replace(second=0, microsecond=0):
                self.add_error('appointment_time', "Please choose an upcoming time slot for today.")
                return cleaned_data

            conflict = Appointment.objects.filter(
                doctor=self.appointment.doctor,
                appointment_date=appointment_date,
                appointment_time=appointment_time,
            ).exclude(status='Cancelled').exclude(id=self.appointment.id)

            if conflict.exists():
                self.add_error(
                    'appointment_time',
                    "This time slot is already booked. Please select another time.",
                )

        return cleaned_data


class ReviewForm(forms.Form):
    rating = forms.IntegerField(min_value=1, max_value=5, required=True)
    comment = forms.CharField(required=True, widget=forms.Textarea)

    def clean_comment(self):
        comment = (self.cleaned_data.get('comment') or '').strip()
        if len(comment) < 5:
            raise forms.ValidationError("Please write at least 5 characters of feedback.")
        return comment


# =====================================================
# HOME PAGE
# =====================================================

def home(request):
    approved_doctors = bookable_doctors().select_related('user').annotate(
        avg_rating=Avg('reviews__rating'),
        review_count=Count('reviews'),
    )

    specialties_count = (
        approved_doctors.values('specialization')
        .distinct()
        .count()
    )

    context = {
        'featured_doctors': approved_doctors.order_by('id')[:3],
        'total_doctors': approved_doctors.count(),
        'specialties_count': specialties_count,
    }
    return render(request, 'home.html', context)


# =====================================================
# AUTHENTICATION & ACCOUNT RECOVERY
# =====================================================

def register(request):
    if request.user.is_authenticated:
        return redirect('patient:dashboard')

    next_url = request.POST.get('next', request.GET.get('next', ''))
    form = PatientRegistrationForm(request.POST or None)

    if request.method == 'POST' and form.is_valid():
        full_name = form.cleaned_data['full_name']
        email = form.cleaned_data['email']
        username = form.cleaned_data['username']
        phone = form.cleaned_data['phone']
        password = form.cleaned_data['password1']

        name_parts = full_name.split(maxsplit=1)
        first_name = name_parts[0]
        last_name = name_parts[1] if len(name_parts) > 1 else ''

        try:
            with transaction.atomic():
                user = User.objects.create_user(
                    username=username,
                    email=email,
                    password=password,
                    first_name=first_name,
                    last_name=last_name,
                )
                PatientProfile.objects.create(user=user, phone=phone)

            _create_notification(
                user,
                title="Welcome to Aurelia Care",
                message="Your patient account is ready. Complete your profile and verify your email anytime.",
                category='account',
                link=reverse('patient:edit_profile'),
            )

            login(request, user)
            log_activity(request, user, "Patient registered", 'patient', f"New patient {user.username} registered.")
            messages.success(request, f"Welcome to Aurelia Care, {first_name}!")

            if next_url and url_has_allowed_host_and_scheme(
                next_url,
                allowed_hosts={request.get_host()},
                require_https=request.is_secure(),
            ):
                return redirect(next_url)

            return redirect('patient:dashboard')

        except IntegrityError:
            form.add_error(None, "Unable to create your account. Please try again.")

    return render(request, 'register.html', {'form': form, 'next': next_url})



def login_view(request):
    if request.user.is_authenticated:
        return redirect('patient:dashboard')

    next_url = request.POST.get('next', request.GET.get('next', ''))
    form = PatientLoginForm(request.POST or None)

    if request.method == 'POST' and form.is_valid():
        identifier = form.cleaned_data['username'].strip()
        password = form.cleaned_data['password']

        # Find user by username or email
        user_record = None

        if '@' in identifier:
            user_record = User.objects.filter(
                email__iexact=identifier
            ).order_by('id').first()
        else:
            user_record = User.objects.filter(
                username__iexact=identifier
            ).first()

        # Account does not exist
        if not user_record:
            form.add_error(
                None,
                "No account found. Please register first."
            )

        else:
            # Check patient profile
            patient_profile = PatientProfile.objects.filter(
                user=user_record
            ).exists()

            # Prevent doctor/admin login through patient login
            if (
                hasattr(user_record, 'doctor_profile')
                or user_record.is_staff
                or user_record.is_superuser
            ) and not patient_profile:
                form.add_error(
                    None,
                    "This is a Doctor or Administrator account. "
                    "Please use the correct login page."
                )

            elif not patient_profile:
                form.add_error(
                    None,
                    "No patient account found. Please register first."
                )

            elif is_user_blocked(user_record):
                form.add_error(
                    None,
                    "Your account has been blocked by an administrator. "
                    "Please contact support."
                )
                log_activity(
                    request,
                    user_record,
                    "Blocked patient login attempt",
                    'auth'
                )

            elif not user_record.is_active:
                form.add_error(
                    None,
                    "Your account is inactive. Please contact support."
                )

            else:
                # Verify password
                user = authenticate(
                    request,
                    username=user_record.username,
                    password=password
                )

                if user is None:
                    form.add_error(
                        None,
                        "Incorrect password. Please try again."
                    )

                else:
                    login(request, user)

                    log_activity(
                        request,
                        user,
                        "Patient signed in",
                        'auth',
                        f"Patient {user.username} signed in."
                    )

                    messages.success(
                        request,
                        f"Welcome back, {user.first_name or user.username}."
                    )

                    if next_url and url_has_allowed_host_and_scheme(
                        next_url,
                        allowed_hosts={request.get_host()},
                        require_https=request.is_secure(),
                    ):
                        return redirect(next_url)

                    return redirect('patient:dashboard')

    return render(
        request,
        'login.html',
        {
            'form': form,
            'next': next_url
        }
    )


def logout_view(request):
    if request.method == 'POST':
        if request.user.is_authenticated:
            log_activity(request, request.user, "Patient signed out", 'auth')
        logout(request)
        messages.info(request, "You have been signed out.")
        return redirect('patient:home')

    if request.user.is_authenticated:
        return redirect('patient:dashboard')
    return redirect('patient:home')


def email_verification(request):
    uid = request.GET.get('uid')
    token = request.GET.get('token')
    verified_now = False
    verification_url = None

    if uid and token:
        try:
            user_id = force_str(urlsafe_base64_decode(uid))
            target_user = User.objects.get(pk=user_id)
        except (TypeError, ValueError, OverflowError, User.DoesNotExist):
            target_user = None

        if target_user and default_token_generator.check_token(target_user, token):
            profile, _ = PatientProfile.objects.get_or_create(user=target_user)
            if not profile.email_verified:
                profile.email_verified = True
                profile.save(update_fields=['email_verified'])
                _create_notification(
                    target_user,
                    title="Email address verified",
                    message="Your email address has been verified successfully.",
                    category='account',
                    link=reverse('patient:profile'),
                )
            verified_now = True
            messages.success(request, "Your email address is now verified.")
        else:
            messages.error(request, "This verification link is invalid or has expired.")

    if request.method == 'POST':
        target_user = request.user if request.user.is_authenticated else None
        email_input = (request.POST.get('email') or '').strip().lower()
        if not target_user and email_input:
            target_user = User.objects.filter(email__iexact=email_input).first()

        if target_user and target_user.email:
            uid_b64 = urlsafe_base64_encode(force_bytes(target_user.pk))
            tok = default_token_generator.make_token(target_user)
            verification_url = request.build_absolute_uri(
                f"{reverse('patient:email_verification')}?uid={uid_b64}&token={tok}"
            )
            send_mail(
                subject="Verify your Aurelia Care email address",
                message=(
                    f"Hello {target_user.get_full_name() or target_user.username},\n\n"
                    f"Verify your email address by opening the link below:\n{verification_url}\n\n"
                    "Thank you,\nAurelia Care"
                ),
                from_email=settings.DEFAULT_FROM_EMAIL,
                recipient_list=[target_user.email],
                fail_silently=True,
            )
            messages.success(
                request,
                f"A verification email has been prepared for {target_user.email}.",
            )
        elif request.user.is_authenticated and not request.user.email:
            messages.warning(request, "Please add an email address to your account first.")
        else:
            messages.info(
                request,
                "If an account with that email exists, a verification link has been sent.",
            )

    profile = None
    if request.user.is_authenticated:
        profile, _ = PatientProfile.objects.get_or_create(user=request.user)

    return render(
        request,
        'email_verification.html',
        {
            'profile': profile,
            'verified_now': verified_now,
            'verification_url': verification_url if settings.DEBUG else None,
        },
    )


def forgot_password(request):
    reset_url = None
    submitted_email = ''

    if request.method == 'POST':
        submitted_email = (request.POST.get('email') or '').strip().lower()
        if not submitted_email:
            messages.error(request, "Please enter your registered email address.")
        else:
            target_user = User.objects.filter(
                email__iexact=submitted_email,
                is_active=True,
                patient_profile__isnull=False,
            ).order_by('id').first()
            if target_user and not is_user_blocked(target_user):
                uid_b64 = urlsafe_base64_encode(force_bytes(target_user.pk))
                tok = default_token_generator.make_token(target_user)
                reset_url = request.build_absolute_uri(
                    f"{reverse('patient:reset_password')}?uid={uid_b64}&token={tok}"
                )
                send_mail(
                    subject="Reset your Aurelia Care password",
                    message=(
                        f"Hello {target_user.get_full_name() or target_user.username},\n\n"
                        f"Use the link below to reset your password:\n{reset_url}\n\n"
                        "If you did not request this, you can safely ignore this message."
                    ),
                    from_email=settings.DEFAULT_FROM_EMAIL,
                    recipient_list=[target_user.email],
                    fail_silently=True,
                )

            messages.success(
                request,
                "If an account matches that email, password reset instructions have been sent.",
            )

    return render(
        request,
        'forgot_password.html',
        {
            'submitted_email': submitted_email,
            'reset_url': reset_url if settings.DEBUG else None,
        },
    )


def reset_password(request):
    uid = request.POST.get('uid') or request.GET.get('uid', '')
    token = request.POST.get('token') or request.GET.get('token', '')
    target_user = None
    valid_link = False

    if uid and token:
        try:
            user_id = force_str(urlsafe_base64_decode(uid))
            target_user = User.objects.get(pk=user_id, is_active=True, patient_profile__isnull=False)
        except (TypeError, ValueError, OverflowError, User.DoesNotExist):
            target_user = None

        if (
            target_user
            and not is_user_blocked(target_user)
            and default_token_generator.check_token(target_user, token)
        ):
            valid_link = True

    errors = []
    if request.method == 'POST':
        if not valid_link:
            errors.append("This password reset link is invalid or has expired.")
        else:
            password1 = request.POST.get('new_password1', '')
            password2 = request.POST.get('new_password2', '')
            if not password1 or not password2:
                errors.append("Please enter and confirm your new password.")
            elif password1 != password2:
                errors.append("Passwords do not match.")
            else:
                try:
                    validate_password(password1, target_user)
                except ValidationError as exc:
                    errors.extend(exc.messages)

            if not errors:
                target_user.set_password(password1)
                target_user.save()
                _create_notification(
                    target_user,
                    title="Password updated",
                    message="Your account password was recently changed.",
                    category='account',
                    link=reverse('patient:login'),
                )
                return redirect('patient:password_reset_success')

    return render(
        request,
        'reset_password.html',
        {
            'uid': uid,
            'token': token,
            'valid_link': valid_link,
            'errors': errors,
        },
    )


def password_reset_success(request):
    return render(request, 'password_reset_success.html')


# =====================================================
# PATIENT DASHBOARD & PROFILE
# =====================================================

@patient_required
def dashboard(request):
    profile, _ = PatientProfile.objects.get_or_create(user=request.user)

    required_fields = [
        profile.phone,
        profile.date_of_birth,
        profile.gender,
        profile.blood_group,
        profile.address,
        profile.city,
        profile.state,
        profile.pincode,
        profile.emergency_contact,
    ]
    completed_fields = sum(1 for f in required_fields if f)
    profile_completion_pct = int((completed_fields / len(required_fields)) * 100)
    profile_complete = all(required_fields)

    today = timezone.localdate()
    upcoming_qs = Appointment.objects.filter(
        patient=request.user,
        status__in=['Pending', 'Confirmed'],
        appointment_date__gte=today,
    ).select_related('doctor', 'doctor__user').order_by('appointment_date', 'appointment_time')

    upcoming_count = upcoming_qs.count()
    upcoming_appointments = upcoming_qs[:5]

    total_appointments_count = Appointment.objects.filter(patient=request.user).count()

    unread_messages_count = Message.objects.filter(
        patient=request.user,
        is_read=False,
    ).exclude(sender=request.user).count()

    recent_notifications = Notification.objects.filter(user=request.user)[:4]
    unread_notifications_count = Notification.objects.filter(user=request.user, is_read=False).count()
    reviews_count = Review.objects.filter(patient=request.user).count()

    context = {
        'profile': profile,
        'profile_complete': profile_complete,
        'profile_completion_pct': profile_completion_pct,
        'upcoming_count': upcoming_count,
        'total_appointments_count': total_appointments_count,
        'unread_messages_count': unread_messages_count,
        'unread_notifications_count': unread_notifications_count,
        'reviews_count': reviews_count,
        'upcoming_appointments': upcoming_appointments,
        'recent_notifications': recent_notifications,
    }
    return render(request, 'dashboard.html', context)


@patient_required
def profile(request):
    profile, _ = PatientProfile.objects.get_or_create(user=request.user)
    return render(request, 'profile.html', {'profile': profile})


@patient_required
def change_password(request):
    form = PasswordChangeForm(request.user, request.POST or None)
    if request.method == 'POST' and form.is_valid():
        user = form.save()
        update_session_auth_hash(request, user)
        log_activity(request, user, "Patient changed password", 'auth')
        _create_notification(
            user,
            title="Password updated",
            message="Your account password was changed successfully.",
            category='account',
            link=reverse('patient:profile'),
        )
        messages.success(request, "Your password has been updated.")
        return redirect('patient:profile')
    return render(request, 'change_password.html', {'form': form})


@patient_required
def edit_profile(request):
    profile, _ = PatientProfile.objects.get_or_create(user=request.user)

    if request.method == 'POST':
        form = PatientProfileForm(
            request.POST,
            request.FILES,
            instance=profile,
            user=request.user,
        )
        if form.is_valid():
            full_name = form.cleaned_data['full_name']
            name_parts = full_name.split(maxsplit=1)
            request.user.first_name = name_parts[0]
            request.user.last_name = name_parts[1] if len(name_parts) > 1 else ''
            request.user.save(update_fields=['first_name', 'last_name'])
            form.save()
            messages.success(request, "Your profile has been updated.")
            return redirect('patient:profile')
    else:
        form = PatientProfileForm(instance=profile, user=request.user)

    return render(request, 'edit_profile.html', {'form': form, 'profile': profile})


# =====================================================
# DOCTOR DIRECTORY
# =====================================================

def doctors(request):
    base_qs = bookable_doctors().select_related('user').annotate(
        avg_rating=Avg('reviews__rating'),
        review_count=Count('reviews'),
    )

    q = (request.GET.get('q') or '').strip()
    specialization = (request.GET.get('specialization') or '').strip()
    city = (request.GET.get('city') or '').strip()
    sort = (request.GET.get('sort') or '').strip()

    doctor_list = base_qs
    if q:
        doctor_list = doctor_list.filter(
            Q(user__first_name__icontains=q)
            | Q(user__last_name__icontains=q)
            | Q(specialization__icontains=q)
            | Q(qualification__icontains=q)
            | Q(clinic_name__icontains=q)
            | Q(city__icontains=q)
        )
    if specialization:
        doctor_list = doctor_list.filter(specialization__iexact=specialization)
    if city:
        doctor_list = doctor_list.filter(city__iexact=city)

    if sort == 'experience':
        doctor_list = doctor_list.order_by('-experience', 'id')
    elif sort == 'fee_low':
        doctor_list = doctor_list.order_by('consultation_fee', 'id')
    elif sort == 'fee_high':
        doctor_list = doctor_list.order_by('-consultation_fee', 'id')
    elif sort == 'rating':
        doctor_list = doctor_list.order_by('-avg_rating', '-review_count', 'id')
    else:
        doctor_list = doctor_list.order_by('id')

    specializations = (
        base_qs.values_list('specialization', flat=True)
        .distinct()
        .order_by('specialization')
    )
    cities = (
        base_qs.exclude(city='')
        .values_list('city', flat=True)
        .distinct()
        .order_by('city')
    )

    context = {
        'doctors': doctor_list,
        'total_doctors': doctor_list.count(),
        'specializations': specializations,
        'cities': cities,
        'selected_q': q,
        'selected_specialization': specialization,
        'selected_city': city,
        'selected_sort': sort,
    }
    return render(request, 'doctors.html', context)


@patient_required
def doctor_details(request, doctor_id):
    doctor = get_object_or_404(
        bookable_doctors().select_related('user'),
        id=doctor_id,
    )

    reviews = Review.objects.filter(doctor=doctor).select_related('patient')
    stats = reviews.aggregate(avg_rating=Avg('rating'), review_count=Count('id'))
    patient_review = reviews.filter(patient=request.user).first()

    context = {
        'doctor': doctor,
        'reviews': reviews[:10],
        'avg_rating': stats['avg_rating'],
        'review_count': stats['review_count'] or 0,
        'patient_review': patient_review,
    }
    return render(request, 'doctor_details.html', context)


# =====================================================
# APPOINTMENTS
# =====================================================

@patient_required
def book_appointment(request, doctor_id):
    doctor = get_object_or_404(
        bookable_doctors().select_related('user'),
        id=doctor_id,
    )

    if request.method == 'POST':
        form = AppointmentForm(request.POST, doctor=doctor)
        if form.is_valid():
            appointment = form.save(commit=False)
            appointment.patient = request.user
            appointment.doctor = doctor
            appointment.status = 'Pending'
            appointment.save()

            _create_notification(
                request.user,
                title="Appointment request submitted",
                message=(
                    f"Your request with Dr. {doctor.name} on "
                    f"{appointment.appointment_date:%d %b %Y} at "
                    f"{appointment.appointment_time:%I:%M %p} is pending confirmation."
                ),
                category='appointment',
                link=reverse('patient:appointment_details', args=[appointment.id]),
            )
            _create_notification(
                doctor.user,
                title="New appointment request",
                message=(
                    f"{request.user.get_full_name() or request.user.username} requested an appointment on "
                    f"{appointment.appointment_date:%d %b %Y} at {appointment.appointment_time:%I:%M %p}."
                ),
                category='appointment',
                link=reverse('doctor:appointments'),
            )

            messages.success(request, "Appointment request submitted! Awaiting clinic confirmation.")
            log_activity(
                request,
                request.user,
                f"Booked appointment #{appointment.id}",
                'appointment',
                f"Booked with Dr. {doctor.name} on {appointment.appointment_date}.",
            )
            return redirect('patient:appointment_details', appointment_id=appointment.id)
    else:
        form = AppointmentForm(doctor=doctor)

    booked_slots = _booked_slots_for_doctor(doctor)
    context = {
        'form': form,
        'doctor': doctor,
        'today': timezone.localdate(),
        'time_slots': doctor.get_time_slots() or CLINIC_TIME_SLOTS,
        'booked_slots_json': json.dumps(booked_slots),
    }
    return render(request, 'book_appointment.html', context)


@patient_required
def my_appointments(request):
    all_appointments = Appointment.objects.filter(
        patient=request.user
    ).select_related('doctor', 'doctor__user').order_by('-appointment_date', '-appointment_time')

    status_filter = (request.GET.get('status') or 'all').strip()
    today = timezone.localdate()

    if status_filter == 'upcoming':
        appointments = all_appointments.filter(
            status__in=['Pending', 'Confirmed'],
            appointment_date__gte=today,
        )
    elif status_filter in {'Pending', 'Confirmed', 'Completed', 'Cancelled'}:
        appointments = all_appointments.filter(status=status_filter)
    else:
        status_filter = 'all'
        appointments = all_appointments

    counts = {
        'all': all_appointments.count(),
        'upcoming': all_appointments.filter(status__in=['Pending', 'Confirmed'], appointment_date__gte=today).count(),
        'Pending': all_appointments.filter(status='Pending').count(),
        'Confirmed': all_appointments.filter(status='Confirmed').count(),
        'Completed': all_appointments.filter(status='Completed').count(),
        'Cancelled': all_appointments.filter(status='Cancelled').count(),
    }

    context = {
        'appointments': appointments,
        'total_appointments': all_appointments.count(),
        'filtered_count': appointments.count(),
        'status_filter': status_filter,
        'counts': counts,
    }
    return render(request, 'my_appointments.html', context)


@patient_required
def appointment_details(request, appointment_id):
    appointment = get_object_or_404(
        Appointment.objects.select_related('doctor', 'doctor__user'),
        id=appointment_id,
        patient=request.user,
    )
    can_modify = appointment.status in ['Pending', 'Confirmed']
    return render(
        request,
        'appointment_details.html',
        {
            'appointment': appointment,
            'can_modify': can_modify,
        },
    )


@patient_required
def reschedule_appointment(request, appointment_id):
    appointment = get_object_or_404(
        Appointment.objects.select_related('doctor', 'doctor__user'),
        id=appointment_id,
        patient=request.user,
    )

    if appointment.status not in ['Pending', 'Confirmed']:
        messages.warning(request, "Only pending or confirmed appointments can be rescheduled.")
        return redirect('patient:appointment_details', appointment_id=appointment.id)

    current_time_str = appointment.appointment_time.strftime('%H:%M')
    time_choices = appointment.doctor.get_time_slots() or list(CLINIC_TIME_SLOTS)
    if all(slot[0] != current_time_str for slot in time_choices):
        time_choices.insert(0, (current_time_str, appointment.appointment_time.strftime('%I:%M %p')))

    if request.method == 'POST':
        form = RescheduleAppointmentForm(request.POST, appointment=appointment)
        if form.is_valid():
            new_date = form.cleaned_data['appointment_date']
            new_time = form.cleaned_data['appointment_time']
            note = (form.cleaned_data.get('reason') or '').strip()

            appointment.appointment_date = new_date
            appointment.appointment_time = new_time
            appointment.status = 'Pending'
            if note:
                appointment.reason = f"{appointment.reason}\n[Reschedule note]: {note}"
            appointment.save()

            _create_notification(
                request.user,
                title="Appointment rescheduled",
                message=(
                    f"Your appointment with Dr. {appointment.doctor.name} has been updated to "
                    f"{new_date:%d %b %Y} at {new_time:%I:%M %p}."
                ),
                category='appointment',
                link=reverse('patient:appointment_details', args=[appointment.id]),
            )
            _create_notification(
                appointment.doctor.user,
                title="Appointment reschedule requested",
                message=(
                    f"{request.user.get_full_name() or request.user.username} rescheduled to "
                    f"{new_date:%d %b %Y} at {new_time:%I:%M %p}."
                ),
                category='appointment',
                link=reverse('doctor:appointments'),
            )

            messages.success(request, "Your reschedule request has been submitted.")
            return redirect('patient:appointment_details', appointment_id=appointment.id)
    else:
        form = RescheduleAppointmentForm(
            appointment=appointment,
            initial={
                'appointment_date': appointment.appointment_date.strftime('%Y-%m-%d'),
                'appointment_time': current_time_str,
            },
        )

    booked_slots = _booked_slots_for_doctor(appointment.doctor, exclude_appointment_id=appointment.id)
    return render(
        request,
        'reschedule_appointment.html',
        {
            'appointment': appointment,
            'form': form,
            'today': timezone.localdate(),
            'time_slots': time_choices,
            'selected_date': (
                request.POST.get('appointment_date')
                if request.method == 'POST'
                else appointment.appointment_date.strftime('%Y-%m-%d')
            ),
            'selected_time': (
                request.POST.get('appointment_time')
                if request.method == 'POST'
                else current_time_str
            ),
            'booked_slots_json': json.dumps(booked_slots),
        },
    )


@patient_required
def appointment_cancelled(request, appointment_id):
    appointment = get_object_or_404(
        Appointment.objects.select_related('doctor', 'doctor__user'),
        id=appointment_id,
        patient=request.user,
    )

    just_cancelled = False
    if request.method == 'POST' and appointment.status in ['Pending', 'Confirmed']:
        appointment.status = 'Cancelled'
        appointment.save(update_fields=['status', 'updated_at'])
        just_cancelled = True

        _create_notification(
            request.user,
            title="Appointment cancelled",
            message=(
                f"Your appointment with Dr. {appointment.doctor.name} on "
                f"{appointment.appointment_date:%d %b %Y} has been cancelled."
            ),
            category='appointment',
            link=reverse('patient:appointment_details', args=[appointment.id]),
        )
        _create_notification(
            appointment.doctor.user,
            title="Appointment cancelled by patient",
            message=(
                f"{request.user.get_full_name() or request.user.username} cancelled their appointment on "
                f"{appointment.appointment_date:%d %b %Y} at {appointment.appointment_time:%I:%M %p}."
            ),
            category='appointment',
            link=reverse('doctor:appointments'),
        )
        messages.info(request, "Appointment has been cancelled.")

    return render(
        request,
        'appointment_cancelled.html',
        {
            'appointment': appointment,
            'just_cancelled': just_cancelled,
        },
    )


# =====================================================
# PATIENT MESSAGES
# =====================================================

@patient_required
def conversations(request):
    doctor_ids = set(
        Message.objects.filter(patient=request.user).values_list('doctor_id', flat=True)
    )
    doctor_ids.update(
        Appointment.objects.filter(patient=request.user).values_list('doctor_id', flat=True)
    )

    doctors_map = {
        d.id: d
        for d in Doctor.objects.filter(id__in=doctor_ids).select_related('user')
    }

    conversation_list = []
    for doc_id, doc in doctors_map.items():
        thread_qs = Message.objects.filter(patient=request.user, doctor=doc)
        last_msg = thread_qs.order_by('-created_at').first()
        unread = thread_qs.filter(is_read=False).exclude(sender=request.user).count()
        conversation_list.append({
            'doctor': doc,
            'last_message': last_msg.content if last_msg else '',
            'last_message_at': last_msg.created_at if last_msg else None,
            'unread_count': unread,
        })

    conversation_list.sort(
        key=lambda item: item['last_message_at'] or timezone.make_aware(datetime.min)
        if timezone.is_aware(timezone.now()) else datetime.min,
        reverse=True,
    )

    available_doctors = bookable_doctors().select_related('user').order_by('user__first_name', 'id')

    return render(
        request,
        'conversations.html',
        {
            'conversations': conversation_list,
            'available_doctors': available_doctors,
        },
    )


@patient_required
def chat(request, doctor_id):
    doctor = get_object_or_404(
        Doctor.objects.select_related('user'),
        id=doctor_id,
        approval_status='Approved',
    )

    # Mark doctor messages to this patient as read
    Message.objects.filter(
        patient=request.user,
        doctor=doctor,
        is_read=False,
    ).exclude(sender=request.user).update(is_read=True)

    if request.method == 'POST':
        content = (request.POST.get('message') or '').strip()
        if content:
            Message.objects.create(
                patient=request.user,
                doctor=doctor,
                sender=request.user,
                content=content,
            )
            _create_notification(
                doctor.user,
                title="New patient message",
                message=f"{request.user.get_full_name() or request.user.username}: {content[:90]}",
                category='message',
                link=reverse('doctor:chat', args=[request.user.id]),
            )
            return redirect('patient:chat', doctor_id=doctor.id)
        messages.warning(request, "Please write a message before sending.")

    messages_list = Message.objects.filter(
        patient=request.user,
        doctor=doctor,
    ).select_related('sender').order_by('created_at')

    return render(
        request,
        'chat.html',
        {
            'doctor': doctor,
            'messages_list': messages_list,
        },
    )


# =====================================================
# PATIENT NOTIFICATIONS
# =====================================================

@patient_required
def notifications(request):
    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'mark_all_read':
            Notification.objects.filter(user=request.user, is_read=False).update(is_read=True)
            messages.success(request, "All notifications marked as read.")
        elif action == 'mark_read':
            notif_id = request.POST.get('notification_id')
            Notification.objects.filter(id=notif_id, user=request.user).update(is_read=True)
        elif action == 'clear_read':
            Notification.objects.filter(user=request.user, is_read=True).delete()
            messages.info(request, "Cleared read notifications.")
        return redirect('patient:notifications')

    notifications_qs = Notification.objects.filter(user=request.user)
    unread_count = notifications_qs.filter(is_read=False).count()

    return render(
        request,
        'notifications.html',
        {
            'notifications': notifications_qs,
            'unread_count': unread_count,
        },
    )


# =====================================================
# PATIENT REVIEWS
# =====================================================

@patient_required
def add_review(request, doctor_id):
    doctor = get_object_or_404(
        Doctor.objects.select_related('user'),
        id=doctor_id,
        approval_status='Approved',
    )

    existing_review = Review.objects.filter(patient=request.user, doctor=doctor).first()
    eligible_appointment = Appointment.objects.filter(
        patient=request.user,
        doctor=doctor,
    ).exclude(status='Cancelled').order_by('-appointment_date').first()

    if request.method == 'POST':
        form = ReviewForm(request.POST)
        if form.is_valid():
            rating = form.cleaned_data['rating']
            comment = form.cleaned_data['comment']

            if existing_review:
                existing_review.rating = rating
                existing_review.comment = comment
                if eligible_appointment and not existing_review.appointment:
                    existing_review.appointment = eligible_appointment
                existing_review.save()
                messages.success(request, f"Your review for Dr. {doctor.name} has been updated.")
            else:
                Review.objects.create(
                    patient=request.user,
                    doctor=doctor,
                    appointment=eligible_appointment,
                    rating=rating,
                    comment=comment,
                )
                _create_notification(
                    doctor.user,
                    title="New patient review",
                    message=f"{request.user.get_full_name() or request.user.username} rated {rating}/5.",
                    category='review',
                    link=reverse('doctor:dashboard'),
                )
                messages.success(request, f"Thank you for reviewing Dr. {doctor.name}!")

            return redirect('patient:my_reviews')
    else:
        initial = {}
        if existing_review:
            initial = {
                'rating': existing_review.rating,
                'comment': existing_review.comment,
            }
        form = ReviewForm(initial=initial)

    return render(
        request,
        'add_review.html',
        {
            'doctor': doctor,
            'form': form,
            'existing_review': existing_review,
            'rating_choices': [(i, f"{i} Star{'s' if i > 1 else ''}") for i in range(5, 0, -1)],
            'selected_rating': (
                request.POST.get('rating')
                if request.method == 'POST'
                else (str(existing_review.rating) if existing_review else '')
            ),
            'comment_value': (
                request.POST.get('comment', '')
                if request.method == 'POST'
                else (existing_review.comment if existing_review else '')
            ),
        },
    )


@patient_required
def my_reviews(request):
    if request.method == 'POST':
        review_id = request.POST.get('review_id')
        if review_id:
            deleted, _ = Review.objects.filter(id=review_id, patient=request.user).delete()
            if deleted:
                messages.info(request, "Your review has been removed.")
            return redirect('patient:my_reviews')

    reviews = Review.objects.filter(
        patient=request.user
    ).select_related('doctor', 'doctor__user').order_by('-created_at')

    return render(request, 'my_reviews.html', {'reviews': reviews})
