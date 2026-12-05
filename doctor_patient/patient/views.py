import doctor
from doctor.models import Doctor
from django.shortcuts import render, redirect
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.models import User
from django.contrib.auth.decorators import login_required
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.utils.http import url_has_allowed_host_and_scheme
from django import forms
from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404
from doctor.models import Doctor
from django.shortcuts import render, redirect, get_object_or_404
from doctor.models import Doctor
from .models import PatientProfile, Appointment
from doctor.models import Doctor
from django.shortcuts import get_object_or_404
from django.contrib.auth.decorators import login_required
from django.utils import timezone

# =====================================================
# PATIENT REGISTRATION FORM
# =====================================================

class PatientRegistrationForm(forms.Form):

    full_name = forms.CharField(
        max_length=150,
        required=True
    )

    email = forms.EmailField(
        required=True
    )

    username = forms.CharField(
        max_length=150,
        required=True
    )

    phone = forms.CharField(
        max_length=15,
        required=False
    )

    password1 = forms.CharField(
        required=True,
        widget=forms.PasswordInput
    )

    password2 = forms.CharField(
        required=True,
        widget=forms.PasswordInput
    )

    def clean_full_name(self):
        full_name = self.cleaned_data['full_name'].strip()

        if not full_name:
            raise forms.ValidationError(
                "Please enter your full name."
            )

        return full_name

    def clean_username(self):
        username = self.cleaned_data['username'].strip()

        if User.objects.filter(username__iexact=username).exists():
            raise forms.ValidationError(
                "This username is already taken."
            )

        return username

    def clean_email(self):
        email = self.cleaned_data['email'].strip().lower()

        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError(
                "An account with this email already exists."
            )

        return email

    def clean_phone(self):
        phone = self.cleaned_data['phone'].strip()

        if phone and not phone.replace('+', '').isdigit():
            raise forms.ValidationError(
                "Please enter a valid phone number."
            )

        return phone

    def clean(self):
        cleaned_data = super().clean()

        password1 = cleaned_data.get('password1')
        password2 = cleaned_data.get('password2')

        if password1 and password2:

            if password1 != password2:
                self.add_error(
                    'password2',
                    "Passwords do not match."
                )
            else:
                try:
                    validate_password(password1)
                except ValidationError as error:
                    self.add_error('password1', error)

        return cleaned_data


# =====================================================
# PATIENT LOGIN FORM
# =====================================================

class PatientLoginForm(forms.Form):

    username = forms.CharField(
        max_length=150,
        required=True
    )

    password = forms.CharField(
        required=True,
        widget=forms.PasswordInput
    )


# =====================================================
# HOME PAGE
# =====================================================

def home(request):
    return render(request, 'home.html')


# =====================================================
# PATIENT REGISTRATION
# =====================================================

def register(request):

    if request.user.is_authenticated:
        return redirect('patient:dashboard')

    next_url = request.POST.get(
        'next',
        request.GET.get('next', '')
    )

    form = PatientRegistrationForm(request.POST or None)

    if request.method == 'POST':

        if form.is_valid():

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
                        last_name=last_name
                    )

                    PatientProfile.objects.create(
                        user=user,
                        phone=phone
                    )

                login(request, user)

                if next_url and url_has_allowed_host_and_scheme(
                    next_url,
                    allowed_hosts={request.get_host()},
                    require_https=request.is_secure()
                ):
                    return redirect(next_url)

                return redirect('patient:dashboard')

            except IntegrityError:
                form.add_error(
                    None,
                    "Unable to create your account. Please try again."
                )

    return render(
        request,
        'register.html',
        {
            'form': form,
            'next': next_url
        }
    )


# =====================================================
# PATIENT LOGIN
# =====================================================

def login_view(request):

    if request.user.is_authenticated:
        return redirect('patient:dashboard')

    next_url = request.POST.get(
        'next',
        request.GET.get('next', '')
    )

    form = PatientLoginForm(request.POST or None)

    if request.method == 'POST':

        if form.is_valid():

            identifier = form.cleaned_data['username'].strip()
            password = form.cleaned_data['password']

            username = identifier

            # Login using either username or email
            if '@' in identifier:

                user_record = User.objects.filter(
                    email__iexact=identifier
                ).first()

                username = (
                    user_record.username
                    if user_record else None
                )

            user = None

            if username:
                user = authenticate(
                    request,
                    username=username,
                    password=password
                )

            if user is not None:

                if not user.is_active:
                    form.add_error(
                        None,
                        "Your account is inactive. Please contact support."
                    )

                else:
                    login(request, user)

                    if next_url and url_has_allowed_host_and_scheme(
                        next_url,
                        allowed_hosts={request.get_host()},
                        require_https=request.is_secure()
                    ):
                        return redirect(next_url)

                    return redirect('patient:dashboard')

            else:
                form.add_error(
                    None,
                    "Invalid email/username or password."
                )

    return render(
        request,
        'login.html',
        {
            'form': form,
            'next': next_url
        }
    )


# =====================================================
# PATIENT LOGOUT
# =====================================================

def logout_view(request):

    if request.method == 'POST':
        logout(request)

    return redirect('patient:home')


# =====================================================
# PUBLIC AUTHENTICATION PAGES
# =====================================================

def email_verification(request):
    return render(request, 'email_verification.html')


def forgot_password(request):
    return render(request, 'forgot_password.html')


def reset_password(request):
    return render(request, 'reset_password.html')


def password_reset_success(request):
    return render(request, 'password_reset_success.html')


# =====================================================
# PATIENT DASHBOARD
# LOGIN REQUIRED
# =====================================================


@login_required(login_url='patient:login')
def dashboard(request):

    profile, created = PatientProfile.objects.get_or_create(
        user=request.user
    )

    # Check whether the patient's profile is complete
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

    profile_complete = all(required_fields)

    # Appointment and messaging models are not connected yet.
    upcoming_count = 0
    unread_messages_count = 0
    upcoming_appointments = []

    context = {
        'profile': profile,
        'profile_complete': profile_complete,
        'upcoming_count': upcoming_count,
        'unread_messages_count': unread_messages_count,
        'upcoming_appointments': upcoming_appointments,
    }

    return render(request, 'dashboard.html', context)



# =====================================================
# PATIENT PROFILE
# LOGIN REQUIRED
# =====================================================

@login_required(login_url='patient:login')
def profile(request):

    profile, created = PatientProfile.objects.get_or_create(
        user=request.user
    )

    return render(
        request,
        'profile.html',
        {
            'profile': profile
        }
    )



@login_required(login_url='patient:login')
def edit_profile(request):

    profile, created = PatientProfile.objects.get_or_create(
        user=request.user
    )

    if request.method == 'POST':

        form = PatientProfileForm(
            request.POST,
            request.FILES,
            instance=profile,
            user=request.user
        )

        if form.is_valid():

            full_name = form.cleaned_data['full_name']

            name_parts = full_name.split(maxsplit=1)

            request.user.first_name = name_parts[0]
            request.user.last_name = (
                name_parts[1] if len(name_parts) > 1 else ''
            )

            request.user.save(
                update_fields=['first_name', 'last_name']
            )

            form.save()

            return redirect('patient:profile')

    else:

        form = PatientProfileForm(
            instance=profile,
            user=request.user
        )

    return render(
        request,
        'edit_profile.html',
        {
            'form': form,
            'profile': profile,
        }
    )


# =====================================================
# DOCTOR DIRECTORY
# PUBLIC DIRECTORY
# =====================================================


def doctors(request):

    doctor_list = Doctor.objects.filter(
        approval_status='Approved',
        is_available=True
    ).select_related('user').order_by('id')

    context = {
        'doctors': doctor_list,
        'total_doctors': doctor_list.count(),
    }

    return render(
        request,
        'doctors.html',
        context
    )





@login_required(login_url='patient:login')
def doctor_details(request, doctor_id):

    doctor = get_object_or_404(
        Doctor,
        id=doctor_id,
        approval_status='Approved',
        is_available=True
    )

    context = {
        'doctor': doctor,
    }

    return render(
        request,
        'doctor_details.html',
        context
    )

# =====================================================
# APPOINTMENTS
# LOGIN REQUIRED
# =====================================================


# =====================================================
# PATIENT BOOK APPOINTMENT
# =====================================================

@login_required(login_url='patient:login')
def book_appointment(request, doctor_id):

    doctor = get_object_or_404(
        Doctor,
        id=doctor_id,
        approval_status='Approved',
        is_available=True
    )

    if request.method == 'POST':

        form = AppointmentForm(
            request.POST,
            doctor=doctor
        )

        if form.is_valid():

            appointment = form.save(commit=False)

            appointment.patient = request.user
            appointment.doctor = doctor
            appointment.status = 'Pending'

            appointment.save()

            return redirect('patient:my_appointments')

    else:

        form = AppointmentForm(doctor=doctor)

    context = {
        'form': form,
        'doctor': doctor,
        'today': timezone.localdate(),

    }

    return render(
        request,
        'book_appointment.html',
        context
    )






@login_required(login_url='patient:login')
def my_appointments(request):

    appointments = Appointment.objects.filter(
        patient=request.user
    ).select_related(
        'doctor',
        'doctor__user'
    ).order_by(
        '-appointment_date',
        '-appointment_time'
    )

    context = {
        'appointments': appointments,
        'total_appointments': appointments.count(),
    }

    return render(
        request,
        'my_appointments.html',
        context
    )


@login_required(login_url='patient:login')
def appointment_details(request, appointment_id):
    return render(request, 'appointment_details.html')


@login_required(login_url='patient:login')
def reschedule_appointment(request, appointment_id):
    return render(request, 'reschedule_appointment.html')


@login_required(login_url='patient:login')
def appointment_cancelled(request, appointment_id):
    return render(request, 'appointment_cancelled.html')


# =====================================================
# PATIENT MESSAGES
# LOGIN REQUIRED
# =====================================================

@login_required(login_url='patient:login')
def conversations(request):
    return render(request, 'conversations.html')


@login_required(login_url='patient:login')
def chat(request, doctor_id):
    return render(request, 'chat.html')


# =====================================================
# PATIENT NOTIFICATIONS
# LOGIN REQUIRED
# =====================================================

@login_required(login_url='patient:login')
def notifications(request):
    return render(request, 'notifications.html')


# =====================================================
# PATIENT REVIEWS
# LOGIN REQUIRED
# =====================================================

@login_required(login_url='patient:login')
def add_review(request, doctor_id):
    return render(request, 'add_review.html')


@login_required(login_url='patient:login')
def my_reviews(request):
    return render(request, 'my_reviews.html')


@login_required(login_url='patient:login')
def logout_view(request):

    if request.method == 'POST':
        logout(request)
        return redirect('patient:home')

    return redirect('patient:dashboard')

# =====================================================
# PATIENT PROFILE UPDATE FORM
# =====================================================

class PatientProfileForm(forms.ModelForm):

    full_name = forms.CharField(
        max_length=150,
        required=True
    )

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
            'profile_picture': forms.FileInput(attrs={
                'accept': 'image/*'
            }),

            'phone': forms.TextInput(attrs={
                'placeholder': 'Your phone number'
            }),

            'date_of_birth': forms.DateInput(attrs={
                'type': 'date'
            }),

            'gender': forms.Select(),

            'blood_group': forms.Select(),

            'address': forms.Textarea(attrs={
                'rows': 3,
                'placeholder': 'Your address'
            }),

            'city': forms.TextInput(attrs={
                'placeholder': 'City'
            }),

            'state': forms.TextInput(attrs={
                'placeholder': 'State'
            }),

            'pincode': forms.TextInput(attrs={
                'placeholder': 'Pincode'
            }),

            'emergency_contact': forms.TextInput(attrs={
                'placeholder': 'Emergency contact'
            }),
        }

    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)

        super().__init__(*args, **kwargs)

        if user:
            self.fields['full_name'].initial = user.get_full_name()

        self.fields['full_name'].widget.attrs.update({
            'placeholder': 'Your full name'
        })

    def clean_full_name(self):
        full_name = self.cleaned_data['full_name'].strip()

        if not full_name:
            raise forms.ValidationError(
                "Please enter your full name."
            )

        return full_name


# =====================================================
# PATIENT APPOINTMENT FORM
# =====================================================

class AppointmentForm(forms.ModelForm):

    class Meta:
        model = Appointment

        fields = [
            'appointment_date',
            'appointment_time',
            'reason',
        ]

        widgets = {
            'appointment_date': forms.DateInput(attrs={
                'type': 'date',
                'min': ''
            }),

            'appointment_time': forms.TimeInput(attrs={
                'type': 'time'
            }),

            'reason': forms.Textarea(attrs={
                'rows': 4,
                'placeholder': 'Briefly describe the reason for your visit'
            }),
        }

    def __init__(self, *args, **kwargs):
        self.doctor = kwargs.pop('doctor')
        super().__init__(*args, **kwargs)

    def clean_appointment_date(self):
        appointment_date = self.cleaned_data['appointment_date']

        from django.utils import timezone

        if appointment_date < timezone.localdate():
            raise forms.ValidationError(
                "You cannot book an appointment in the past."
            )

        return appointment_date

    def clean(self):
        cleaned_data = super().clean()

        appointment_date = cleaned_data.get('appointment_date')
        appointment_time = cleaned_data.get('appointment_time')

        if appointment_date and appointment_time:

            existing = Appointment.objects.filter(
                doctor=self.doctor,
                appointment_date=appointment_date,
                appointment_time=appointment_time,
            ).exclude(status='Cancelled')

            if existing.exists():
                self.add_error(
                    'appointment_time',
                    "This time slot is already booked. Please choose another time."
                )

        return cleaned_data
