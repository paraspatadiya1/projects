from datetime import time, timedelta

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from administrator.models import AccountControl
from patient.models import Appointment, Notification, PatientProfile
from .models import Doctor


def working_day(offset):
    day = timezone.localdate() + timedelta(days=offset)
    while day.weekday() == 6:
        day += timedelta(days=1)
    return day


class DoctorPortalTests(TestCase):

    def setUp(self):
        self.doctor_user = User.objects.create_user(
            username='drone', email='drone@example.com', password='StrongPassword123!',
            first_name='Asha', last_name='Rao')
        self.doctor = Doctor.objects.create(
            user=self.doctor_user, specialization='Dermatologist', qualification='MD',
            experience=8, consultation_fee=700, approval_status='Approved')
        self.patient = User.objects.create_user(
            username='patone', email='patone@example.com', password='StrongPassword123!',
            first_name='Ravi', last_name='Kumar')
        PatientProfile.objects.create(user=self.patient, phone='9999999999', city='Rajkot')
        self.appt = Appointment.objects.create(
            patient=self.patient, doctor=self.doctor, appointment_date=working_day(2),
            appointment_time=time(10, 0), reason='Skin rash', status='Pending')

    # ---------------------------------------------------------------- signup / login
    def test_signup_creates_pending_doctor_who_cannot_log_in_or_be_seen(self):
        res = self.client.post(reverse('doctor:register'), {
            'full_name': 'Neha Sharma', 'email': 'neha@example.com', 'username': 'drneha',
            'phone': '9876501234', 'specialization': 'Neurologist', 'qualification': 'DM Neurology',
            'experience': 6, 'consultation_fee': '900', 'available_days': 'Mon, Tue, Wed',
            'available_from': '09:00', 'available_to': '17:00', 'slot_duration': 30,
            'password1': 'VeryStrongPass123!', 'password2': 'VeryStrongPass123!',
        })
        self.assertRedirects(res, reverse('doctor:login'))
        new_doctor = Doctor.objects.get(user__username='drneha')
        self.assertEqual(new_doctor.approval_status, 'Pending')
        self.assertEqual(User.objects.filter(email__iexact='neha@example.com').count(), 1)

        login = self.client.post(reverse('doctor:login'), {'username': 'drneha', 'password': 'VeryStrongPass123!'})
        self.assertEqual(login.status_code, 200)
        self.assertNotIn('_auth_user_id', self.client.session)

        listing = self.client.get(reverse('patient:doctors'))
        self.assertNotContains(listing, 'Neha Sharma')

    def test_duplicate_email_or_username_rejected_on_signup(self):
        res = self.client.post(reverse('doctor:register'), {
            'full_name': 'Dup Doctor', 'email': 'DRONE@example.com', 'username': 'drone',
            'specialization': 'X', 'qualification': 'Y', 'experience': 1, 'consultation_fee': '100',
            'available_days': 'Mon', 'available_from': '09:00', 'available_to': '17:00', 'slot_duration': 30,
            'password1': 'VeryStrongPass123!', 'password2': 'VeryStrongPass123!',
        })
        self.assertEqual(res.status_code, 200)
        self.assertEqual(User.objects.filter(email__iexact='drone@example.com').count(), 1)

    def test_login_logout_and_cross_links(self):
        page = self.client.get(reverse('doctor:login'))
        for name in ['doctor:register', 'patient:login', 'administrator:login', 'doctor:forgot_password']:
            self.assertContains(page, reverse(name))

        res = self.client.post(reverse('doctor:login'), {'username': 'drone', 'password': 'StrongPassword123!'})
        self.assertRedirects(res, reverse('doctor:dashboard'))
        out = self.client.post(reverse('doctor:logout'))
        self.assertRedirects(out, reverse('doctor:login'))
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_blocked_doctor_cannot_log_in(self):
        AccountControl.objects.create(user=self.doctor_user, is_blocked=True)
        res = self.client.post(reverse('doctor:login'), {'username': 'drone', 'password': 'StrongPassword123!'})
        self.assertEqual(res.status_code, 200)
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_patient_cannot_open_doctor_portal(self):
        self.client.force_login(self.patient)
        res = self.client.get(reverse('doctor:dashboard'))
        self.assertRedirects(res, reverse('patient:dashboard'), fetch_redirect_response=False)

    # ---------------------------------------------------------------- pages
    def test_every_doctor_page_renders(self):
        self.client.force_login(self.doctor_user)
        urls = [
            reverse('doctor:dashboard'), reverse('doctor:appointments'),
            reverse('doctor:appointments') + '?status=Pending&q=rash',
            reverse('doctor:appointment_details', args=[self.appt.id]),
            reverse('doctor:reschedule_appointment', args=[self.appt.id]),
            reverse('doctor:notifications'), reverse('doctor:profile'),
            reverse('doctor:change_password'), reverse('doctor:conversations'),
            reverse('doctor:chat', args=[self.patient.id]),
        ]
        for url in urls:
            self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_anonymous_doctor_pages_render(self):
        for name in ['doctor:login', 'doctor:register', 'doctor:forgot_password',
                     'doctor:reset_password', 'doctor:password_reset_success']:
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)

    # ---------------------------------------------------------------- appointments
    def test_accept_then_complete_and_invalid_transition(self):
        self.client.force_login(self.doctor_user)
        url = reverse('doctor:update_appointment_status', args=[self.appt.id])
        self.client.post(url, {'status': 'Confirmed'})
        self.appt.refresh_from_db()
        self.assertEqual(self.appt.status, 'Confirmed')
        self.assertTrue(Notification.objects.filter(user=self.patient, category='appointment').exists())

        self.client.post(url, {'status': 'Completed'})
        self.appt.refresh_from_db()
        self.assertEqual(self.appt.status, 'Completed')

        self.client.post(url, {'status': 'Confirmed'})  # completed visits cannot be re-opened
        self.appt.refresh_from_db()
        self.assertEqual(self.appt.status, 'Completed')

    def test_reject_cancels_and_notifies_patient(self):
        self.client.force_login(self.doctor_user)
        self.client.post(reverse('doctor:update_appointment_status', args=[self.appt.id]), {'status': 'Cancelled'})
        self.appt.refresh_from_db()
        self.assertEqual(self.appt.status, 'Cancelled')
        self.assertTrue(Notification.objects.filter(user=self.patient, title__icontains='cancelled').exists())

    def test_status_update_ignores_external_redirect(self):
        self.client.force_login(self.doctor_user)
        res = self.client.post(
            reverse('doctor:update_appointment_status', args=[self.appt.id]),
            {'status': 'Confirmed', 'next': 'https://evil.example/phish'})
        self.assertRedirects(res, reverse('doctor:appointments'), fetch_redirect_response=False)

    def test_reschedule_confirms_and_validates_working_day(self):
        self.client.force_login(self.doctor_user)
        url = reverse('doctor:reschedule_appointment', args=[self.appt.id])
        new_day = working_day(6)
        res = self.client.post(url, {'appointment_date': new_day.isoformat(), 'appointment_time': '15:00', 'note': 'Emergency'})
        self.assertRedirects(res, reverse('doctor:appointment_details', args=[self.appt.id]))
        self.appt.refresh_from_db()
        self.assertEqual((self.appt.appointment_date, self.appt.appointment_time, self.appt.status),
                         (new_day, time(15, 0), 'Confirmed'))

        sunday = timezone.localdate() + timedelta(days=1)
        while sunday.weekday() != 6:
            sunday += timedelta(days=1)
        res = self.client.post(url, {'appointment_date': sunday.isoformat(), 'appointment_time': '10:00'})
        self.assertEqual(res.status_code, 200)
        self.appt.refresh_from_db()
        self.assertEqual(self.appt.appointment_date, new_day)

    def test_doctor_cannot_touch_another_doctors_appointment(self):
        other_user = User.objects.create_user(username='drtwo', email='drtwo@example.com', password='StrongPassword123!')
        other = Doctor.objects.create(user=other_user, specialization='ENT', qualification='MS',
                                      consultation_fee=300, approval_status='Approved')
        self.client.force_login(other_user)
        self.assertEqual(self.client.get(reverse('doctor:appointment_details', args=[self.appt.id])).status_code, 404)
        self.client.post(reverse('doctor:update_appointment_status', args=[self.appt.id]), {'status': 'Cancelled'})
        self.appt.refresh_from_db()
        self.assertEqual(self.appt.status, 'Pending')

    def test_doctor_cannot_chat_with_non_patient_or_stranger(self):
        stranger = User.objects.create_user(username='stranger', email='s@example.com', password='StrongPassword123!')
        PatientProfile.objects.create(user=stranger)
        self.client.force_login(self.doctor_user)
        res = self.client.get(reverse('doctor:chat', args=[stranger.id]))
        self.assertRedirects(res, reverse('doctor:conversations'), fetch_redirect_response=False)
        self.assertEqual(self.client.get(reverse('doctor:chat', args=[self.doctor_user.id])).status_code, 404)

    # ---------------------------------------------------------------- profile & password
    def test_profile_update_with_timings(self):
        self.client.force_login(self.doctor_user)
        res = self.client.post(reverse('doctor:profile'), {
            'full_name': 'Asha Rao', 'phone': '9000000000', 'specialization': 'Dermatologist',
            'qualification': 'MD, DNB', 'experience': 9, 'consultation_fee': '850',
            'about': 'Skin specialist', 'clinic_name': 'Glow Clinic', 'clinic_address': 'Main Road',
            'city': 'Rajkot', 'state': 'Gujarat', 'available_days': 'Mon-Fri',
            'available_from': '10:00', 'available_to': '16:00', 'slot_duration': 20, 'is_available': 'on',
        })
        self.assertRedirects(res, reverse('doctor:profile'))
        self.doctor.refresh_from_db()
        self.assertEqual((self.doctor.consultation_fee, self.doctor.clinic_name, self.doctor.slot_duration), (850, 'Glow Clinic', 20))
        self.assertEqual(self.doctor.approval_status, 'Approved')  # cannot be changed from the profile form

    def test_doctor_cannot_self_approve_through_profile_post(self):
        pending_user = User.objects.create_user(username='drpend', email='pend@example.com', password='StrongPassword123!')
        pending = Doctor.objects.create(user=pending_user, specialization='ENT', qualification='MS',
                                        consultation_fee=300, approval_status='Pending')
        self.client.force_login(pending_user)  # not allowed in anyway
        self.client.post(reverse('doctor:profile'), {'approval_status': 'Approved'})
        pending.refresh_from_db()
        self.assertEqual(pending.approval_status, 'Pending')

    def test_change_password(self):
        self.client.force_login(self.doctor_user)
        res = self.client.post(reverse('doctor:change_password'), {
            'old_password': 'StrongPassword123!', 'new_password1': 'NewDoctorPass456!', 'new_password2': 'NewDoctorPass456!'})
        self.assertRedirects(res, reverse('doctor:dashboard'))
        self.doctor_user.refresh_from_db()
        self.assertTrue(self.doctor_user.check_password('NewDoctorPass456!'))

    @override_settings(DEBUG=True)
    def test_forgot_and_reset_password(self):
        res = self.client.post(reverse('doctor:forgot_password'), {'email': 'drone@example.com'})
        reset_url = res.context['reset_url']
        self.assertIsNotNone(reset_url)
        done = self.client.post(reset_url, {'new_password1': 'ResetDoctor789!', 'new_password2': 'ResetDoctor789!'})
        self.assertRedirects(done, reverse('doctor:password_reset_success'))
        self.doctor_user.refresh_from_db()
        self.assertTrue(self.doctor_user.check_password('ResetDoctor789!'))

    @override_settings(DEBUG=True)
    def test_doctor_reset_not_issued_for_patient_email(self):
        res = self.client.post(reverse('doctor:forgot_password'), {'email': 'patone@example.com'})
        self.assertIsNone(res.context['reset_url'])
