from datetime import datetime, time
from functools import wraps

from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout, update_session_auth_hash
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
from django.utils.http import urlsafe_base64_decode, urlsafe_base64_encode

from administrator.models import is_user_blocked, log_activity
from common.access import safe_next_url
from patient.models import Appointment, Message, Notification, PatientProfile, Review
from .models import Doctor


def doctor_required(view_func):
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect('doctor:login')
        if is_user_blocked(request.user):
            logout(request)
            messages.error(request, "Your account has been blocked by an administrator.")
            return redirect('doctor:login')
        if not hasattr(request.user, 'doctor_profile'):
            messages.warning(request, "This area is restricted to registered doctor accounts.")
            if request.user.is_staff or request.user.is_superuser:
                return redirect('administrator:home')
            return redirect('patient:dashboard')
        doctor = request.user.doctor_profile
        if doctor.approval_status != 'Approved':
            logout(request)
            if doctor.approval_status == 'Pending':
                messages.warning(request, "Your doctor account is awaiting administrator approval.")
            else:
                messages.error(request, "Your doctor registration was rejected. Contact support.")
            return redirect('doctor:login')
        return view_func(request, *args, **kwargs)
    return _wrapped


class DoctorRegistrationForm(forms.Form):
    full_name = forms.CharField(max_length=150)
    email = forms.EmailField()
    username = forms.CharField(max_length=150)
    phone = forms.CharField(max_length=15, required=False)
    specialization = forms.CharField(max_length=150)
    qualification = forms.CharField(max_length=200)
    experience = forms.IntegerField(min_value=0, initial=0)
    license_number = forms.CharField(max_length=100, required=False)
    consultation_fee = forms.DecimalField(max_digits=10, decimal_places=2, min_value=0)
    clinic_name = forms.CharField(max_length=200, required=False)
    clinic_address = forms.CharField(required=False, widget=forms.Textarea(attrs={'rows': 2}))
    city = forms.CharField(max_length=100, required=False)
    state = forms.CharField(max_length=100, required=False)
    available_days = forms.CharField(max_length=120, initial='Mon, Tue, Wed, Thu, Fri, Sat')
    available_from = forms.TimeField(initial=time(9, 0), widget=forms.TimeInput(attrs={'type': 'time'}))
    available_to = forms.TimeField(initial=time(18, 0), widget=forms.TimeInput(attrs={'type': 'time'}))
    slot_duration = forms.IntegerField(min_value=10, max_value=120, initial=30)
    password1 = forms.CharField(widget=forms.PasswordInput)
    password2 = forms.CharField(widget=forms.PasswordInput)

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

    def clean_license_number(self):
        lic = (self.cleaned_data.get('license_number') or '').strip()
        if lic and Doctor.objects.filter(license_number__iexact=lic).exists():
            raise forms.ValidationError("This medical license number is already registered.")
        return lic or None

    def clean(self):
        cleaned = super().clean()
        p1 = cleaned.get('password1')
        p2 = cleaned.get('password2')
        if p1 and p2:
            if p1 != p2:
                self.add_error('password2', "Passwords do not match.")
            else:
                try:
                    validate_password(p1)
                except ValidationError as exc:
                    self.add_error('password1', exc)
        a_from = cleaned.get('available_from')
        a_to = cleaned.get('available_to')
        if a_from and a_to and a_to <= a_from:
            self.add_error('available_to', "End time must be after start time.")
        return cleaned


class DoctorProfileForm(forms.ModelForm):
    full_name = forms.CharField(max_length=150)

    class Meta:
        model = Doctor
        fields = [
            'profile_picture',
            'phone',
            'specialization',
            'qualification',
            'experience',
            'license_number',
            'consultation_fee',
            'about',
            'clinic_name',
            'clinic_address',
            'city',
            'state',
            'available_days',
            'available_from',
            'available_to',
            'slot_duration',
            'is_available',
        ]
        widgets = {
            'profile_picture': forms.FileInput(attrs={'accept': 'image/*'}),
            'about': forms.Textarea(attrs={'rows': 4}),
            'clinic_address': forms.Textarea(attrs={'rows': 3}),
            'available_from': forms.TimeInput(attrs={'type': 'time'}),
            'available_to': forms.TimeInput(attrs={'type': 'time'}),
        }

    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        super().__init__(*args, **kwargs)
        if user:
            self.fields['full_name'].initial = user.get_full_name()

    def clean_profile_picture(self):
        picture = self.cleaned_data.get('profile_picture')
        # Only freshly uploaded files carry a content_type / size worth checking.
        if picture and hasattr(picture, 'content_type') and picture.size > 2 * 1024 * 1024:
            raise forms.ValidationError("Profile picture must be smaller than 2 MB.")
        return picture

    def clean_license_number(self):
        lic = (self.cleaned_data.get('license_number') or '').strip()
        if lic and Doctor.objects.filter(license_number__iexact=lic).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError("This medical license number is already registered.")
        return lic or None

    def clean(self):
        cleaned = super().clean()
        a_from = cleaned.get('available_from')
        a_to = cleaned.get('available_to')
        if a_from and a_to and a_to <= a_from:
            self.add_error('available_to', "Closing time must be after opening time.")
        return cleaned


class DoctorRescheduleForm(forms.Form):
    appointment_date = forms.DateField(required=True, widget=forms.DateInput(attrs={'type': 'date'}))
    appointment_time = forms.CharField(required=True)
    note = forms.CharField(required=False, widget=forms.Textarea(attrs={'rows': 3}))

    def __init__(self, *args, **kwargs):
        self.appointment = kwargs.pop('appointment')
        super().__init__(*args, **kwargs)

    def clean_appointment_date(self):
        appt_date = self.cleaned_data['appointment_date']
        if appt_date < timezone.localdate():
            raise forms.ValidationError("Cannot reschedule to a past date.")
        return appt_date

    def clean_appointment_time(self):
        raw_time = (self.cleaned_data.get('appointment_time') or '').strip()
        for fmt in ('%H:%M', '%H:%M:%S'):
            try:
                return datetime.strptime(raw_time, fmt).time()
            except ValueError:
                continue
        raise forms.ValidationError("Select a valid appointment time.")

    def clean(self):
        cleaned = super().clean()
        appt_date = cleaned.get('appointment_date')
        appt_time = cleaned.get('appointment_time')
        if appt_date and isinstance(appt_time, time):
            doctor = self.appointment.doctor
            if not doctor.works_on(appt_date):
                self.add_error(
                    'appointment_date',
                    f"{appt_date:%A}s are not in your working days ({doctor.available_days}). "
                    "Update your timings in your profile first.",
                )
                return cleaned
            if not doctor.within_hours(appt_time):
                self.add_error(
                    'appointment_time',
                    f"Choose a time between {doctor.available_from:%I:%M %p} and {doctor.available_to:%I:%M %p}.",
                )
                return cleaned
            now_local = timezone.localtime()
            if appt_date == now_local.date() and appt_time < now_local.time().replace(second=0, microsecond=0):
                self.add_error('appointment_time', "Please choose an upcoming time slot for today.")
                return cleaned

            conflict = Appointment.objects.filter(
                doctor=self.appointment.doctor,
                appointment_date=appt_date,
                appointment_time=appt_time,
            ).exclude(status='Cancelled').exclude(id=self.appointment.id)
            if conflict.exists():
                self.add_error('appointment_time', "You already have another appointment in this time slot.")
        return cleaned


def home(request):
    if request.user.is_authenticated and hasattr(request.user, 'doctor_profile'):
        if request.user.doctor_profile.approval_status == 'Approved' and not is_user_blocked(request.user):
            return redirect('doctor:dashboard')
    return redirect('doctor:login')


def doctor_login(request):
    if request.user.is_authenticated and hasattr(request.user, 'doctor_profile'):
        if request.user.doctor_profile.approval_status == 'Approved' and not is_user_blocked(request.user):
            return redirect('doctor:dashboard')

    error = None
    identifier = ''
    if request.method == 'POST':
        identifier = (request.POST.get('username') or '').strip()
        password = request.POST.get('password') or ''

        username = identifier
        if '@' in identifier:
            matched = User.objects.filter(email__iexact=identifier, doctor_profile__isnull=False).first()
            if not matched:
                matched = User.objects.filter(email__iexact=identifier).first()
            username = matched.username if matched else None

        user = authenticate(request, username=username, password=password) if username else None
        if user is not None:
            if is_user_blocked(user):
                error = "Your account has been blocked by an administrator."
                log_activity(request, user, "Blocked doctor login attempt", 'auth', f"Blocked doctor {user.username} tried to sign in.")
            elif not hasattr(user, 'doctor_profile'):
                error = "This account does not have a doctor profile. Use Patient or Administrator login."
            elif not user.is_active:
                error = "Your account is deactivated. Please contact an administrator."
            elif user.doctor_profile.approval_status == 'Pending':
                error = "Your doctor account is pending administrator approval. Please wait for approval before logging in."
            elif user.doctor_profile.approval_status == 'Rejected':
                error = "Your doctor registration was rejected. Please contact the administrator."
            else:
                login(request, user)
                log_activity(request, user, "Doctor signed in", 'auth', f"Dr. {user.doctor_profile.name} signed in.")
                messages.success(request, f"Welcome back, Dr. {user.doctor_profile.name}.")
                return redirect('doctor:dashboard')
        else:
            # Check if an inactive user matched the username so we give clear feedback
            candidate = User.objects.filter(username=username).first() if username else None
            if candidate and not candidate.is_active and candidate.check_password(password):
                error = "Your account has been deactivated by an administrator."
            else:
                error = "Invalid doctor credentials."

    return render(request, 'doctor/login.html', {'error': error, 'identifier': identifier})


def doctor_register(request):
    if request.user.is_authenticated and hasattr(request.user, 'doctor_profile'):
        if request.user.doctor_profile.approval_status == 'Approved':
            return redirect('doctor:dashboard')

    form = DoctorRegistrationForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        data = form.cleaned_data
        parts = data['full_name'].strip().split(maxsplit=1)
        first_name = parts[0]
        last_name = parts[1] if len(parts) > 1 else ''
        try:
            with transaction.atomic():
                user = User.objects.create_user(
                    username=data['username'],
                    email=data['email'],
                    password=data['password1'],
                    first_name=first_name,
                    last_name=last_name,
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
                    approval_status='Pending',
                )
            log_activity(
                request,
                user,
                "Doctor registered",
                'doctor',
                f"Dr. {doctor.name} registered ({doctor.specialization}) - Pending approval.",
            )
            messages.success(
                request,
                "Doctor registration submitted! An administrator must approve your profile before you can log in and receive appointments.",
            )
            return redirect('doctor:login')
        except IntegrityError:
            form.add_error(None, "Unable to create doctor account. Please verify your details.")

    return render(request, 'doctor/register.html', {'form': form})


def doctor_logout(request):
    if request.method == 'POST':
        if request.user.is_authenticated:
            log_activity(request, request.user, "Doctor signed out", 'auth', f"{request.user.username} signed out.")
        logout(request)
        messages.info(request, "You have signed out of the Doctor Portal.")
    return redirect('doctor:login')


def forgot_password(request):
    reset_url = None
    submitted_email = ''

    if request.method == 'POST':
        submitted_email = (request.POST.get('email') or '').strip().lower()
        if not submitted_email:
            messages.error(request, "Please enter your registered doctor email address.")
        else:
            target_user = User.objects.filter(
                email__iexact=submitted_email,
                is_active=True,
                doctor_profile__isnull=False,
            ).first()
            if target_user and not is_user_blocked(target_user):
                uid_b64 = urlsafe_base64_encode(force_bytes(target_user.pk))
                tok = default_token_generator.make_token(target_user)
                reset_url = request.build_absolute_uri(
                    f"{reverse('doctor:reset_password')}?uid={uid_b64}&token={tok}"
                )
                send_mail(
                    subject="Reset your Aurelia Care Doctor Portal password",
                    message=(
                        f"Hello Dr. {target_user.doctor_profile.name},\n\n"
                        f"Reset your password using the link below:\n{reset_url}\n\n"
                        "If you did not request this, ignore this email."
                    ),
                    from_email=settings.DEFAULT_FROM_EMAIL,
                    recipient_list=[target_user.email],
                    fail_silently=True,
                )
                log_activity(request, target_user, "Doctor requested password reset", 'auth')
            messages.success(
                request,
                "If a doctor account matches that email, password reset instructions have been sent.",
            )

    return render(
        request,
        'doctor/forgot_password.html',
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
            target_user = User.objects.get(pk=user_id, is_active=True, doctor_profile__isnull=False)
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
            p1 = request.POST.get('new_password1', '')
            p2 = request.POST.get('new_password2', '')
            if not p1 or not p2:
                errors.append("Please enter and confirm your new password.")
            elif p1 != p2:
                errors.append("Passwords do not match.")
            else:
                try:
                    validate_password(p1, target_user)
                except ValidationError as exc:
                    errors.extend(exc.messages)

            if not errors:
                target_user.set_password(p1)
                target_user.save()
                log_activity(request, target_user, "Doctor password reset completed", 'auth')
                return redirect('doctor:password_reset_success')

    return render(
        request,
        'doctor/reset_password.html',
        {'uid': uid, 'token': token, 'valid_link': valid_link, 'errors': errors},
    )


def password_reset_success(request):
    return render(request, 'doctor/password_reset_success.html')


@doctor_required
def change_password(request):
    form = PasswordChangeForm(request.user, request.POST or None)
    if request.method == 'POST' and form.is_valid():
        user = form.save()
        update_session_auth_hash(request, user)
        log_activity(request, user, "Doctor changed password", 'auth')
        messages.success(request, "Your password has been updated.")
        return redirect('doctor:dashboard')
    return render(request, 'doctor/change_password.html', {'form': form, 'doctor': request.user.doctor_profile})


@doctor_required
def dashboard(request):
    doctor = request.user.doctor_profile
    all_appts = Appointment.objects.filter(doctor=doctor).select_related('patient')
    today = timezone.localdate()

    pending_count = all_appts.filter(status='Pending').count()
    confirmed_count = all_appts.filter(status='Confirmed', appointment_date__gte=today).count()
    completed_count = all_appts.filter(status='Completed').count()
    cancelled_count = all_appts.filter(status='Cancelled').count()
    unread_messages = Message.objects.filter(doctor=doctor, is_read=False).exclude(sender=request.user).count()
    unread_notifications = Notification.objects.filter(user=request.user, is_read=False).count()
    review_stats = Review.objects.filter(doctor=doctor).aggregate(avg=Avg('rating'), cnt=Count('id'))
    recent_reviews = Review.objects.filter(doctor=doctor).select_related('patient')[:4]

    upcoming_appointments = all_appts.filter(
        status__in=['Pending', 'Confirmed']
    ).order_by('appointment_date', 'appointment_time')[:8]

    return render(
        request,
        'doctor/dashboard.html',
        {
            'doctor': doctor,
            'pending_count': pending_count,
            'confirmed_count': confirmed_count,
            'completed_count': completed_count,
            'cancelled_count': cancelled_count,
            'unread_messages': unread_messages,
            'unread_notifications': unread_notifications,
            'avg_rating': review_stats['avg'],
            'review_count': review_stats['cnt'] or 0,
            'upcoming_appointments': upcoming_appointments,
            'recent_reviews': recent_reviews,
        },
    )


@doctor_required
def appointments(request):
    doctor = request.user.doctor_profile
    status_filter = (request.GET.get('status') or 'all').strip()
    q = (request.GET.get('q') or '').strip()

    qs = Appointment.objects.filter(doctor=doctor).select_related('patient').order_by(
        '-appointment_date', '-appointment_time'
    )
    if q:
        qs = qs.filter(
            Q(patient__first_name__icontains=q)
            | Q(patient__last_name__icontains=q)
            | Q(patient__username__icontains=q)
            | Q(reason__icontains=q)
        )
    if status_filter in {'Pending', 'Confirmed', 'Completed', 'Cancelled'}:
        filtered = qs.filter(status=status_filter)
    else:
        status_filter = 'all'
        filtered = qs

    return render(
        request,
        'doctor/appointments.html',
        {
            'doctor': doctor,
            'appointments': filtered,
            'status_filter': status_filter,
            'q': q,
        },
    )


@doctor_required
def appointment_details(request, appointment_id):
    doctor = request.user.doctor_profile
    appointment = get_object_or_404(
        Appointment.objects.select_related('patient'),
        id=appointment_id,
        doctor=doctor,
    )
    patient_profile = PatientProfile.objects.filter(user=appointment.patient).first()
    patient_history = Appointment.objects.filter(
        doctor=doctor,
        patient=appointment.patient,
    ).exclude(id=appointment.id).order_by('-appointment_date', '-appointment_time')[:10]

    return render(
        request,
        'doctor/appointment_details.html',
        {
            'doctor': doctor,
            'appointment': appointment,
            'patient_profile': patient_profile,
            'patient_history': patient_history,
        },
    )


ALLOWED_STATUS_CHANGES = {
    'Pending': {'Confirmed', 'Completed', 'Cancelled'},
    'Confirmed': {'Completed', 'Cancelled'},
    'Completed': set(),
    'Cancelled': set(),
}


@doctor_required
def update_appointment_status(request, appointment_id):
    doctor = request.user.doctor_profile
    appointment = get_object_or_404(Appointment, id=appointment_id, doctor=doctor)

    if request.method == 'POST':
        new_status = request.POST.get('status')
        if new_status not in {'Confirmed', 'Completed', 'Cancelled'}:
            messages.error(request, "Unknown appointment action.")
        elif new_status not in ALLOWED_STATUS_CHANGES.get(appointment.status, set()):
            messages.warning(
                request,
                f"Appointment #{appointment.id} is {appointment.status} and cannot be changed to {new_status}.",
            )
        else:
            appointment.status = new_status
            appointment.save(update_fields=['status', 'updated_at'])

            Notification.objects.create(
                user=appointment.patient,
                title=f"Appointment {new_status.lower()}",
                message=(
                    f"Dr. {doctor.name} marked your appointment on "
                    f"{appointment.appointment_date:%d %b %Y} at "
                    f"{appointment.appointment_time:%I:%M %p} as {new_status}."
                ),
                category='appointment',
                link=reverse('patient:appointment_details', args=[appointment.id]),
            )
            log_activity(
                request,
                request.user,
                f"Appointment #{appointment.id} {new_status}",
                'appointment',
                f"Dr. {doctor.name} updated appointment #{appointment.id} to {new_status}.",
            )
            messages.success(request, f"Appointment #{appointment.id} marked as {new_status}.")

    return redirect(safe_next_url(request, reverse('doctor:appointments')))


@doctor_required
def reschedule_appointment(request, appointment_id):
    doctor = request.user.doctor_profile
    appointment = get_object_or_404(Appointment.objects.select_related('patient'), id=appointment_id, doctor=doctor)

    if appointment.status not in {'Pending', 'Confirmed'}:
        messages.warning(request, "Only pending or confirmed appointments can be rescheduled.")
        return redirect('doctor:appointment_details', appointment_id=appointment.id)

    time_choices = doctor.get_time_slots()
    current_time_str = appointment.appointment_time.strftime('%H:%M')
    if all(slot[0] != current_time_str for slot in time_choices):
        time_choices.insert(0, (current_time_str, appointment.appointment_time.strftime('%I:%M %p')))

    if request.method == 'POST':
        form = DoctorRescheduleForm(request.POST, appointment=appointment)
        if form.is_valid():
            new_date = form.cleaned_data['appointment_date']
            new_time = form.cleaned_data['appointment_time']
            note = (form.cleaned_data.get('note') or '').strip()

            appointment.appointment_date = new_date
            appointment.appointment_time = new_time
            appointment.status = 'Confirmed'
            if note:
                appointment.reason = f"{appointment.reason}\n[Doctor reschedule note]: {note}"
            appointment.save()

            Notification.objects.create(
                user=appointment.patient,
                title="Appointment rescheduled by doctor",
                message=(
                    f"Dr. {doctor.name} rescheduled your appointment to "
                    f"{new_date:%d %b %Y} at {new_time:%I:%M %p}."
                ),
                category='appointment',
                link=reverse('patient:appointment_details', args=[appointment.id]),
            )
            log_activity(
                request,
                request.user,
                f"Rescheduled appointment #{appointment.id}",
                'appointment',
                f"Dr. {doctor.name} rescheduled appointment #{appointment.id} to {new_date} {new_time}.",
            )
            messages.success(request, "Appointment rescheduled and patient notified.")
            return redirect('doctor:appointment_details', appointment_id=appointment.id)
    else:
        form = DoctorRescheduleForm(
            appointment=appointment,
            initial={'appointment_date': appointment.appointment_date.strftime('%Y-%m-%d')},
        )

    return render(
        request,
        'doctor/reschedule_appointment.html',
        {
            'doctor': doctor,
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
        },
    )


@doctor_required
def conversations(request):
    doctor = request.user.doctor_profile
    patient_ids = set(Message.objects.filter(doctor=doctor).values_list('patient_id', flat=True))
    patient_ids.update(Appointment.objects.filter(doctor=doctor).values_list('patient_id', flat=True))

    patients_map = {u.id: u for u in User.objects.filter(id__in=patient_ids)}
    threads = []
    for pid, pat in patients_map.items():
        qs = Message.objects.filter(doctor=doctor, patient=pat)
        last_msg = qs.order_by('-created_at').first()
        unread = qs.filter(is_read=False).exclude(sender=request.user).count()
        threads.append({
            'patient': pat,
            'last_message': last_msg.content if last_msg else '',
            'last_message_at': last_msg.created_at if last_msg else None,
            'unread_count': unread,
        })

    threads.sort(
        key=lambda x: x['last_message_at'] or timezone.make_aware(datetime.min)
        if timezone.is_aware(timezone.now()) else datetime.min,
        reverse=True,
    )
    return render(request, 'doctor/conversations.html', {'doctor': doctor, 'threads': threads})


@doctor_required
def chat(request, patient_id):
    doctor = request.user.doctor_profile
    patient = get_object_or_404(User, id=patient_id, patient_profile__isnull=False)

    has_relationship = (
        Appointment.objects.filter(doctor=doctor, patient=patient).exists()
        or Message.objects.filter(doctor=doctor, patient=patient).exists()
    )
    if not has_relationship:
        messages.warning(request, "You can only message patients who have booked with you or written to you.")
        return redirect('doctor:conversations')

    Message.objects.filter(
        doctor=doctor,
        patient=patient,
        is_read=False,
    ).exclude(sender=request.user).update(is_read=True)

    if request.method == 'POST':
        content = (request.POST.get('message') or '').strip()
        if content:
            Message.objects.create(
                patient=patient,
                doctor=doctor,
                sender=request.user,
                content=content,
            )
            Notification.objects.create(
                user=patient,
                title=f"New message from Dr. {doctor.name}",
                message=content[:100],
                category='message',
                link=reverse('patient:chat', args=[doctor.id]),
            )
            return redirect('doctor:chat', patient_id=patient.id)

    messages_list = Message.objects.filter(
        doctor=doctor,
        patient=patient,
    ).select_related('sender').order_by('created_at')

    return render(
        request,
        'doctor/chat.html',
        {
            'doctor': doctor,
            'patient': patient,
            'messages_list': messages_list,
        },
    )


@doctor_required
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
        return redirect('doctor:notifications')

    notifications_qs = Notification.objects.filter(user=request.user)
    return render(
        request,
        'doctor/notifications.html',
        {
            'doctor': request.user.doctor_profile,
            'notifications': notifications_qs,
            'unread_count': notifications_qs.filter(is_read=False).count(),
        },
    )


@doctor_required
def doctor_profile(request):
    doctor = request.user.doctor_profile
    if request.method == 'POST':
        form = DoctorProfileForm(request.POST, request.FILES, instance=doctor, user=request.user)
        if form.is_valid():
            parts = form.cleaned_data['full_name'].strip().split(maxsplit=1)
            request.user.first_name = parts[0]
            request.user.last_name = parts[1] if len(parts) > 1 else ''
            request.user.save(update_fields=['first_name', 'last_name'])
            form.save()
            log_activity(request, request.user, "Doctor updated profile", 'doctor')
            messages.success(request, "Doctor profile and timings updated.")
            return redirect('doctor:profile')
    else:
        form = DoctorProfileForm(instance=doctor, user=request.user)

    return render(request, 'doctor/profile.html', {'doctor': doctor, 'form': form})
