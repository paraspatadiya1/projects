from datetime import time, timedelta

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from doctor.models import Doctor
from patient.models import Appointment, PatientProfile
from .models import AccountControl, ActivityLog


def working_day(offset):
    day = timezone.localdate() + timedelta(days=offset)
    while day.weekday() == 6:
        day += timedelta(days=1)
    return day


class AdministratorTests(TestCase):

    def setUp(self):
        cache.clear()
        self.admin = User.objects.create_user(
            username='root', email='root@example.com', password='StrongPassword123!',
            is_staff=True, is_superuser=True)
        self.staff = User.objects.create_user(
            username='staffer', email='staff@example.com', password='StrongPassword123!', is_staff=True)
        self.patient = User.objects.create_user(
            username='patone', email='patone@example.com', password='StrongPassword123!',
            first_name='Ravi', last_name='Kumar')
        self.profile = PatientProfile.objects.create(user=self.patient, phone='9999999999')
        self.doctor_user = User.objects.create_user(
            username='drone', email='drone@example.com', password='StrongPassword123!',
            first_name='Asha', last_name='Rao')
        self.doctor = Doctor.objects.create(
            user=self.doctor_user, specialization='Dermatologist', qualification='MD',
            consultation_fee=700, approval_status='Pending')
        self.appt = Appointment.objects.create(
            patient=self.patient, doctor=self.doctor, appointment_date=working_day(2),
            appointment_time=time(10, 0), reason='Skin rash', status='Pending')

    # ---------------------------------------------------------------- access control
    def test_login_page_links_and_separation(self):
        page = self.client.get(reverse('administrator:login'))
        for name in ['patient:login', 'doctor:login']:
            self.assertContains(page, reverse(name))

    def test_anonymous_is_sent_to_admin_login(self):
        res = self.client.get(reverse('administrator:patients'))
        self.assertRedirects(res, reverse('administrator:login'), fetch_redirect_response=False)

    def test_patient_and_doctor_cannot_use_admin_pages(self):
        for user, back in [(self.patient, 'patient:dashboard'), (self.doctor_user, 'doctor:dashboard')]:
            self.client.force_login(user)
            res = self.client.get(reverse('administrator:home'))
            self.assertEqual(res.status_code, 302)
            self.assertNotIn(reverse('administrator:home'), res['Location'])
            res = self.client.post(reverse('administrator:patient_delete', args=[self.profile.id]))
            self.assertEqual(res.status_code, 302)
            self.assertTrue(PatientProfile.objects.filter(id=self.profile.id).exists())
            self.client.logout()

    def test_patient_cannot_sign_in_to_admin_console(self):
        res = self.client.post(reverse('administrator:login'), {'username': 'patone', 'password': 'StrongPassword123!'})
        self.assertEqual(res.status_code, 200)
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_admin_login_and_logout(self):
        res = self.client.post(reverse('administrator:login'), {'username': 'root', 'password': 'StrongPassword123!'})
        self.assertRedirects(res, reverse('administrator:home'))
        self.assertTrue(ActivityLog.objects.filter(action='Administrator signed in').exists())
        out = self.client.post(reverse('administrator:logout'))
        self.assertRedirects(out, reverse('administrator:login'))

    def test_admin_login_is_throttled_after_repeated_failures(self):
        for _ in range(5):
            self.client.post(reverse('administrator:login'), {'username': 'root', 'password': 'wrong'})
        res = self.client.post(reverse('administrator:login'), {'username': 'root', 'password': 'StrongPassword123!'})
        self.assertEqual(res.status_code, 200)
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_staff_without_permissions_is_read_only(self):
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(reverse('administrator:patients')).status_code, 200)
        self.client.post(reverse('administrator:patient_delete', args=[self.profile.id]))
        self.client.post(reverse('administrator:patient_toggle_block', args=[self.profile.id]))
        self.client.post(reverse('administrator:doctor_action', args=[self.doctor.id]), {'action': 'Approved'})
        self.assertTrue(PatientProfile.objects.filter(id=self.profile.id).exists())
        self.assertFalse(AccountControl.objects.filter(user=self.patient, is_blocked=True).exists())
        self.doctor.refresh_from_db()
        self.assertEqual(self.doctor.approval_status, 'Pending')

    def test_staff_cannot_change_superuser_and_admin_cannot_block_self(self):
        from django.contrib.auth.models import Permission
        self.staff.user_permissions.set(Permission.objects.filter(codename__in=['change_user']))
        self.client.force_login(self.staff)
        self.client.post(reverse('administrator:user_toggle_block', args=[self.admin.id]))
        self.assertFalse(AccountControl.objects.filter(user=self.admin, is_blocked=True).exists())

        self.client.force_login(self.admin)
        self.client.post(reverse('administrator:user_toggle_block', args=[self.admin.id]))
        self.client.post(reverse('administrator:user_toggle_active', args=[self.admin.id]))
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.is_active)
        self.assertFalse(AccountControl.objects.filter(user=self.admin, is_blocked=True).exists())

    # ---------------------------------------------------------------- pages
    def test_every_admin_page_renders(self):
        self.client.force_login(self.admin)
        urls = [
            reverse('administrator:home'), reverse('administrator:patients'),
            reverse('administrator:patients') + '?q=ravi&status=active',
            reverse('administrator:patient_add'),
            reverse('administrator:patient_details', args=[self.profile.id]),
            reverse('administrator:patient_edit', args=[self.profile.id]),
            reverse('administrator:patient_reset_password', args=[self.profile.id]),
            reverse('administrator:doctors'), reverse('administrator:doctors') + '?approval=Pending&specialization=Dermatologist',
            reverse('administrator:doctor_add'),
            reverse('administrator:doctor_details', args=[self.doctor.id]),
            reverse('administrator:doctor_edit', args=[self.doctor.id]),
            reverse('administrator:doctor_reset_password', args=[self.doctor.id]),
            reverse('administrator:appointments'),
            reverse('administrator:appointments') + f'?status=Pending&doctor={self.doctor.id}&patient={self.patient.id}&date=2030-01-01&q=rash',
            reverse('administrator:appointments') + '?date=not-a-date',
            reverse('administrator:appointment_details', args=[self.appt.id]),
            reverse('administrator:appointment_edit', args=[self.appt.id]),
            reverse('administrator:users'), reverse('administrator:users') + '?role=doctor',
            reverse('administrator:settings'),
            reverse('administrator:activity_logs'), reverse('administrator:activity_logs') + '?category=auth&q=x',
        ]
        for url in urls:
            self.assertEqual(self.client.get(url).status_code, 200, url)

    # ---------------------------------------------------------------- doctor approval
    def test_approval_controls_visibility_and_booking(self):
        listing = reverse('patient:doctors')
        self.assertNotContains(self.client.get(listing), 'Asha Rao')

        self.client.force_login(self.admin)
        self.client.post(reverse('administrator:doctor_action', args=[self.doctor.id]), {'action': 'Approved'})
        self.doctor.refresh_from_db()
        self.assertEqual(self.doctor.approval_status, 'Approved')
        self.client.logout()
        self.assertContains(self.client.get(listing), 'Asha Rao')

        self.client.force_login(self.admin)
        self.client.post(reverse('administrator:doctor_action', args=[self.doctor.id]), {'action': 'Rejected'})
        self.client.logout()
        self.assertNotContains(self.client.get(listing), 'Asha Rao')

    def test_blocking_a_user_stops_login_and_unblock_restores_it(self):
        self.client.force_login(self.admin)
        self.client.post(reverse('administrator:patient_toggle_block', args=[self.profile.id]), {'reason': 'test'})
        self.assertTrue(AccountControl.objects.get(user=self.patient).is_blocked)
        self.client.logout()
        self.client.post(reverse('patient:login'), {'username': 'patone', 'password': 'StrongPassword123!'})
        self.assertNotIn('_auth_user_id', self.client.session)

        self.client.force_login(self.admin)
        self.client.post(reverse('administrator:patient_toggle_block', args=[self.profile.id]))
        self.client.logout()
        res = self.client.post(reverse('patient:login'), {'username': 'patone', 'password': 'StrongPassword123!'})
        self.assertRedirects(res, reverse('patient:dashboard'))

    def test_deactivate_patient_blocks_login(self):
        self.client.force_login(self.admin)
        self.client.post(reverse('administrator:patient_toggle_active', args=[self.profile.id]))
        self.patient.refresh_from_db()
        self.assertFalse(self.patient.is_active)
        self.client.logout()
        self.client.post(reverse('patient:login'), {'username': 'patone', 'password': 'StrongPassword123!'})
        self.assertNotIn('_auth_user_id', self.client.session)

    # ---------------------------------------------------------------- patients
    def test_add_and_edit_patient_prevents_duplicates(self):
        self.client.force_login(self.admin)
        data = {
            'full_name': 'New Person', 'username': 'newperson', 'email': 'new@example.com',
            'password1': 'VeryStrongPass123!', 'password2': 'VeryStrongPass123!',
        }
        res = self.client.post(reverse('administrator:patient_add'), data)
        created = PatientProfile.objects.get(user__username='newperson')
        self.assertRedirects(res, reverse('administrator:patient_details', args=[created.id]))
        self.assertTrue(created.user.check_password('VeryStrongPass123!'))
        self.assertNotEqual(created.user.password, 'VeryStrongPass123!')  # hashed

        dup = self.client.post(reverse('administrator:patient_add'), {**data, 'username': 'other', 'email': 'NEW@example.com'})
        self.assertEqual(dup.status_code, 200)
        self.assertEqual(User.objects.filter(email__iexact='new@example.com').count(), 1)

    def test_delete_patient_requires_confirmation_when_history_exists(self):
        self.client.force_login(self.admin)
        url = reverse('administrator:patient_delete', args=[self.profile.id])
        self.client.post(url)
        self.assertTrue(PatientProfile.objects.filter(id=self.profile.id).exists())
        self.client.post(url, {'delete_history': '1'})
        self.assertFalse(PatientProfile.objects.filter(id=self.profile.id).exists())
        self.assertFalse(Appointment.objects.filter(id=self.appt.id).exists())

    def test_reset_patient_password_is_hashed(self):
        self.client.force_login(self.admin)
        res = self.client.post(reverse('administrator:patient_reset_password', args=[self.profile.id]),
                               {'new_password1': 'ResetByAdmin321!', 'new_password2': 'ResetByAdmin321!'})
        self.assertRedirects(res, reverse('administrator:patient_details', args=[self.profile.id]))
        self.patient.refresh_from_db()
        self.assertTrue(self.patient.check_password('ResetByAdmin321!'))

    # ---------------------------------------------------------------- doctors
    def test_add_doctor_and_edit_fee_and_specialization(self):
        self.client.force_login(self.admin)
        res = self.client.post(reverse('administrator:doctor_add'), {
            'full_name': 'Kiran Bhatt', 'username': 'drkiran', 'email': 'kiran@example.com',
            'specialization': 'Neurologist', 'qualification': 'DM', 'experience': 10,
            'consultation_fee': '1200', 'available_days': 'Mon-Fri', 'available_from': '09:00',
            'available_to': '17:00', 'slot_duration': 30, 'approval_status': 'Approved', 'is_available': 'on',
            'password1': 'VeryStrongPass123!', 'password2': 'VeryStrongPass123!',
        })
        new = Doctor.objects.get(user__username='drkiran')
        self.assertRedirects(res, reverse('administrator:doctor_details', args=[new.id]))

        res = self.client.post(reverse('administrator:doctor_edit', args=[new.id]), {
            'full_name': 'Kiran Bhatt', 'email': 'kiran@example.com', 'is_active': 'on',
            'specialization': 'Neurosurgeon', 'qualification': 'MCh', 'experience': 11,
            'consultation_fee': '1500', 'available_days': 'Mon-Fri', 'available_from': '09:00',
            'available_to': '17:00', 'slot_duration': 30, 'approval_status': 'Approved', 'is_available': 'on',
        })
        self.assertRedirects(res, reverse('administrator:doctor_details', args=[new.id]))
        new.refresh_from_db()
        self.assertEqual((new.specialization, new.consultation_fee), ('Neurosurgeon', 1500))

    def test_doctor_with_appointments_cannot_be_deleted(self):
        self.client.force_login(self.admin)
        self.client.post(reverse('administrator:doctor_delete', args=[self.doctor.id]))
        self.assertTrue(Doctor.objects.filter(id=self.doctor.id).exists())

    # ---------------------------------------------------------------- appointments
    def test_status_change_cancel_and_open_redirect_guard(self):
        self.client.force_login(self.admin)
        res = self.client.post(reverse('administrator:appointment_action', args=[self.appt.id]),
                               {'status': 'Confirmed', 'next': 'https://evil.example/'})
        self.assertRedirects(res, reverse('administrator:appointments'), fetch_redirect_response=False)
        self.appt.refresh_from_db()
        self.assertEqual(self.appt.status, 'Confirmed')

        self.client.post(reverse('administrator:appointment_cancel', args=[self.appt.id]))
        self.appt.refresh_from_db()
        self.assertEqual(self.appt.status, 'Cancelled')

    def test_edit_appointment_reassigns_doctor_and_rejects_clashes(self):
        second_user = User.objects.create_user(username='drtwo', email='drtwo@example.com', password='StrongPassword123!')
        second = Doctor.objects.create(user=second_user, specialization='ENT', qualification='MS',
                                       consultation_fee=300, approval_status='Approved')
        self.doctor.approval_status = 'Approved'
        self.doctor.save()
        Appointment.objects.create(patient=self.patient, doctor=second, appointment_date=self.appt.appointment_date,
                                   appointment_time=time(11, 0), reason='Other', status='Confirmed')
        self.client.force_login(self.admin)
        url = reverse('administrator:appointment_edit', args=[self.appt.id])
        base = {'appointment_date': self.appt.appointment_date.isoformat(), 'status': 'Confirmed', 'reason': 'Skin rash'}

        clash = self.client.post(url, {**base, 'doctor': second.id, 'appointment_time': '11:00'})
        self.assertEqual(clash.status_code, 200)
        self.appt.refresh_from_db()
        self.assertEqual(self.appt.doctor_id, self.doctor.id)

        ok = self.client.post(url, {**base, 'doctor': second.id, 'appointment_time': '12:00'})
        self.assertRedirects(ok, reverse('administrator:appointment_details', args=[self.appt.id]))
        self.appt.refresh_from_db()
        self.assertEqual(self.appt.doctor_id, second.id)

    # ---------------------------------------------------------------- settings & logs
    def test_admin_changes_profile_and_password(self):
        self.client.force_login(self.admin)
        res = self.client.post(reverse('administrator:settings'), {
            'form_type': 'profile', 'first_name': 'Root', 'last_name': 'Admin', 'email': 'root2@example.com'})
        self.assertRedirects(res, reverse('administrator:settings'))
        taken = self.client.post(reverse('administrator:settings'), {
            'form_type': 'profile', 'first_name': 'Root', 'last_name': 'Admin', 'email': 'patone@example.com'})
        self.assertEqual(taken.status_code, 200)

        res = self.client.post(reverse('administrator:settings'), {
            'form_type': 'password', 'old_password': 'StrongPassword123!',
            'new_password1': 'AdminNewPass654!', 'new_password2': 'AdminNewPass654!'})
        self.assertRedirects(res, reverse('administrator:settings'))
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.check_password('AdminNewPass654!'))
