from datetime import time, timedelta

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from administrator.models import AccountControl
from doctor.models import Doctor
from .models import Appointment, PatientProfile


def next_weekday(weekday):
    """Next date (after today) that falls on `weekday` (Mon=0 ... Sun=6)."""
    day = timezone.localdate() + timedelta(days=1)
    while day.weekday() != weekday:
        day += timedelta(days=1)
    return day


def make_doctor(username, status='Approved', **extra):
    user = User.objects.create_user(
        username=username, email=f'{username}@example.com',
        password='StrongPassword123!', first_name=username.title(), last_name='Doc',
    )
    doctor = Doctor.objects.create(
        user=user, specialization='Cardiologist', qualification='MD',
        experience=5, consultation_fee=500, approval_status=status, is_available=True, **extra,
    )
    return user, doctor


class PatientAccessTests(TestCase):

    def setUp(self):
        self.patient = User.objects.create_user(
            username='pat', email='pat@example.com', password='StrongPassword123!', first_name='Pat', last_name='Ient')
        PatientProfile.objects.create(user=self.patient)
        self.doctor_user, self.doctor = make_doctor('docapproved')

    def test_protected_pages_require_login(self):
        for name, args in [
            ('patient:dashboard', []), ('patient:my_appointments', []), ('patient:profile', []),
            ('patient:notifications', []), ('patient:change_password', []),
            ('patient:book_appointment', [self.doctor.id]), ('patient:doctor_details', [self.doctor.id]),
        ]:
            url = reverse(name, args=args)
            res = self.client.get(url)
            self.assertEqual(res.status_code, 302, name)
            self.assertIn(reverse('patient:login'), res['Location'], name)

    def test_login_page_links_to_other_portals(self):
        res = self.client.get(reverse('patient:login'))
        for name in ['patient:register', 'doctor:login', 'doctor:register', 'administrator:login']:
            self.assertContains(res, reverse(name))

    def test_doctor_account_is_sent_to_doctor_portal(self):
        self.client.force_login(self.doctor_user)
        res = self.client.get(reverse('patient:dashboard'))
        self.assertRedirects(res, reverse('doctor:dashboard'), fetch_redirect_response=False)

    def test_patient_change_password(self):
        self.client.force_login(self.patient)
        self.assertEqual(self.client.get(reverse('patient:change_password')).status_code, 200)
        res = self.client.post(reverse('patient:change_password'), {
            'old_password': 'StrongPassword123!',
            'new_password1': 'AnotherStrong789!',
            'new_password2': 'AnotherStrong789!',
        })
        self.assertRedirects(res, reverse('patient:profile'))
        self.patient.refresh_from_db()
        self.assertTrue(self.patient.check_password('AnotherStrong789!'))

    def test_pending_blocked_and_inactive_doctors_are_not_bookable(self):
        _, pending = make_doctor('docpending', status='Pending')
        blocked_user, blocked = make_doctor('docblocked')
        AccountControl.objects.create(user=blocked_user, is_blocked=True)
        inactive_user, inactive = make_doctor('docinactive')
        inactive_user.is_active = False
        inactive_user.save()

        listing = self.client.get(reverse('patient:doctors'))
        self.assertContains(listing, 'Docapproved')
        for hidden in ('Docpending', 'Docblocked', 'Docinactive'):
            self.assertNotContains(listing, hidden)

        self.client.force_login(self.patient)
        for doc in (pending, blocked, inactive):
            self.assertEqual(self.client.get(reverse('patient:book_appointment', args=[doc.id])).status_code, 404)
            self.assertEqual(self.client.get(reverse('patient:doctor_details', args=[doc.id])).status_code, 404)

    def test_booking_respects_working_days_and_hours(self):
        self.client.force_login(self.patient)
        url = reverse('patient:book_appointment', args=[self.doctor.id])

        sunday = next_weekday(6)  # default working days are Mon-Sat
        res = self.client.post(url, {'appointment_date': sunday.isoformat(), 'appointment_time': '10:00', 'reason': 'Checkup'})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(Appointment.objects.count(), 0)

        monday = next_weekday(0)
        res = self.client.post(url, {'appointment_date': monday.isoformat(), 'appointment_time': '22:00', 'reason': 'Checkup'})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(Appointment.objects.count(), 0)

        res = self.client.post(url, {'appointment_date': monday.isoformat(), 'appointment_time': '10:00', 'reason': 'Checkup'})
        self.assertEqual(Appointment.objects.count(), 1)
        self.assertEqual(res.status_code, 302)

    def test_double_booking_same_slot_rejected(self):
        monday = next_weekday(0)
        Appointment.objects.create(patient=self.patient, doctor=self.doctor, appointment_date=monday,
                                   appointment_time=time(10, 0), reason='First', status='Confirmed')
        other = User.objects.create_user(username='pat2', email='pat2@example.com', password='StrongPassword123!')
        PatientProfile.objects.create(user=other)
        self.client.force_login(other)
        self.client.post(reverse('patient:book_appointment', args=[self.doctor.id]),
                         {'appointment_date': monday.isoformat(), 'appointment_time': '10:00', 'reason': 'Second'})
        self.assertEqual(Appointment.objects.count(), 1)

    def test_blocked_patient_cannot_log_in(self):
        AccountControl.objects.create(user=self.patient, is_blocked=True)
        res = self.client.post(reverse('patient:login'), {'username': 'pat', 'password': 'StrongPassword123!'})
        self.assertEqual(res.status_code, 200)
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_patient_cannot_view_other_patients_appointment(self):
        other = User.objects.create_user(username='pat3', email='pat3@example.com', password='StrongPassword123!')
        PatientProfile.objects.create(user=other)
        appt = Appointment.objects.create(patient=other, doctor=self.doctor, appointment_date=next_weekday(0),
                                          appointment_time=time(10, 0), reason='Private')
        self.client.force_login(self.patient)
        self.assertEqual(self.client.get(reverse('patient:appointment_details', args=[appt.id])).status_code, 404)

    @override_settings(DEBUG=True)
    def test_patient_reset_link_not_issued_for_doctor_accounts(self):
        res = self.client.post(reverse('patient:forgot_password'), {'email': self.doctor_user.email})
        self.assertEqual(res.status_code, 200)
        self.assertIsNone(res.context['reset_url'])
