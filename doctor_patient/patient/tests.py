from datetime import time, timedelta

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from doctor.models import Doctor
from .models import Appointment, Message, Notification, PatientProfile, Review


def working_day(offset):
    """A date `offset` days ahead, moved forward past Sunday (default doctors work Mon-Sat)."""
    day = timezone.localdate() + timedelta(days=offset)
    while day.weekday() == 6:
        day += timedelta(days=1)
    return day


class PortalWorkflowTests(TestCase):

    def setUp(self):
        self.patient_user = User.objects.create_user(
            username='patient_one',
            email='patient1@example.com',
            password='StrongPassword123!',
            first_name='Asha',
            last_name='Verma',
        )
        self.patient_profile = PatientProfile.objects.create(
            user=self.patient_user,
            phone='9876543210',
        )

        self.doctor_user = User.objects.create_user(
            username='doc_one',
            email='doc1@example.com',
            password='StrongPassword123!',
            first_name='Aarav',
            last_name='Shah',
        )
        self.doctor = Doctor.objects.create(
            user=self.doctor_user,
            specialization='Cardiologist',
            qualification='MD Cardiology',
            experience=12,
            consultation_fee=800,
            city='Mumbai',
            state='Maharashtra',
            approval_status='Approved',
            is_available=True,
        )

        self.admin_user = User.objects.create_user(
            username='admin_one',
            email='admin1@example.com',
            password='StrongPassword123!',
            is_staff=True,
            is_superuser=True,
        )

    def test_public_pages_render(self):
        for name in ['patient:home', 'patient:doctors', 'patient:login', 'patient:register', 'patient:forgot_password']:
            res = self.client.get(reverse(name))
            self.assertEqual(res.status_code, 200)

    def test_doctors_search_and_filter(self):
        res = self.client.get(reverse('patient:doctors'), {'q': 'Cardiologist', 'city': 'Mumbai'})
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'Aarav Shah')

        res_empty = self.client.get(reverse('patient:doctors'), {'q': 'Dermatologist'})
        self.assertEqual(res_empty.status_code, 200)
        self.assertNotContains(res_empty, 'Aarav Shah')

    def test_patient_booking_details_reschedule_cancel_and_review(self):
        self.client.force_login(self.patient_user)
        tomorrow = working_day(2)
        later = working_day(5)

        # Book appointment
        book_url = reverse('patient:book_appointment', args=[self.doctor.id])
        res = self.client.post(book_url, {
            'appointment_date': tomorrow.strftime('%Y-%m-%d'),
            'appointment_time': '10:30',
            'reason': 'Routine cardiac checkup',
        })
        self.assertEqual(Appointment.objects.count(), 1)
        appt = Appointment.objects.first()
        self.assertRedirects(res, reverse('patient:appointment_details', args=[appt.id]))

        # Appointment details renders cleanly (fixed template bug)
        details_res = self.client.get(reverse('patient:appointment_details', args=[appt.id]))
        self.assertEqual(details_res.status_code, 200)
        self.assertContains(details_res, 'Routine cardiac checkup')

        # Dashboard shows upcoming count = 1
        dash_res = self.client.get(reverse('patient:dashboard'))
        self.assertEqual(dash_res.context['upcoming_count'], 1)

        # Reschedule appointment
        resched_res = self.client.post(
            reverse('patient:reschedule_appointment', args=[appt.id]),
            {
                'appointment_date': later.strftime('%Y-%m-%d'),
                'appointment_time': '14:30',
                'reason': 'Need afternoon slot',
            },
        )
        self.assertRedirects(resched_res, reverse('patient:appointment_details', args=[appt.id]))
        appt.refresh_from_db()
        self.assertEqual(appt.appointment_date, later)
        self.assertEqual(appt.appointment_time, time(14, 30))

        # Cancel appointment
        cancel_res = self.client.post(reverse('patient:appointment_cancelled', args=[appt.id]))
        self.assertEqual(cancel_res.status_code, 200)
        appt.refresh_from_db()
        self.assertEqual(appt.status, 'Cancelled')

        # Add review & view my_reviews
        rev_res = self.client.post(
            reverse('patient:add_review', args=[self.doctor.id]),
            {'rating': 5, 'comment': 'Very thoughtful and clear consultation.'},
        )
        self.assertRedirects(rev_res, reverse('patient:my_reviews'))
        self.assertEqual(Review.objects.count(), 1)

    def test_messaging_and_notifications(self):
        self.client.force_login(self.patient_user)

        # Send message to doctor
        chat_url = reverse('patient:chat', args=[self.doctor.id])
        res = self.client.post(chat_url, {'message': 'Hello doctor, quick question about fasting.'})
        self.assertRedirects(res, chat_url)
        self.assertEqual(Message.objects.count(), 1)

        # Conversations lists doctor
        conv_res = self.client.get(reverse('patient:conversations'))
        self.assertContains(conv_res, 'Aarav Shah')

        # Doctor replies
        self.client.force_login(self.doctor_user)
        doc_chat_url = reverse('doctor:chat', args=[self.patient_user.id])
        self.client.post(doc_chat_url, {'message': 'Please fast for 8 hours before the visit.'})
        self.assertEqual(Message.objects.count(), 2)

        # Patient receives notification & can mark read
        self.client.force_login(self.patient_user)
        notif_res = self.client.get(reverse('patient:notifications'))
        self.assertContains(notif_res, 'New message from Dr. Aarav Shah')
        self.client.post(reverse('patient:notifications'), {'action': 'mark_all_read'})
        self.assertEqual(Notification.objects.filter(user=self.patient_user, is_read=False).count(), 0)

    @override_settings(DEBUG=True)
    def test_password_reset_and_email_verification_flow(self):
        self.client.force_login(self.patient_user)
        ver_res = self.client.post(reverse('patient:email_verification'))
        self.assertEqual(ver_res.status_code, 200)
        ver_url = ver_res.context['verification_url']
        self.assertIsNotNone(ver_url)
        self.client.get(ver_url)
        self.patient_profile.refresh_from_db()
        self.assertTrue(self.patient_profile.email_verified)

        self.client.logout()
        fp_res = self.client.post(reverse('patient:forgot_password'), {'email': 'patient1@example.com'})
        reset_url = fp_res.context['reset_url']
        self.assertIsNotNone(reset_url)
        rp_res = self.client.post(reset_url, {
            'new_password1': 'BrandNewPass456!',
            'new_password2': 'BrandNewPass456!',
        })
        self.assertRedirects(rp_res, reverse('patient:password_reset_success'))
        self.patient_user.refresh_from_db()
        self.assertTrue(self.patient_user.check_password('BrandNewPass456!'))

    def test_doctor_and_admin_portals(self):
        appt = Appointment.objects.create(
            patient=self.patient_user,
            doctor=self.doctor,
            appointment_date=timezone.localdate() + timedelta(days=1),
            appointment_time=time(11, 0),
            reason='Follow up',
            status='Pending',
        )

        # Doctor confirms appointment
        self.client.force_login(self.doctor_user)
        dash = self.client.get(reverse('doctor:dashboard'))
        self.assertEqual(dash.status_code, 200)
        self.client.post(
            reverse('doctor:update_appointment_status', args=[appt.id]),
            {'status': 'Confirmed'},
        )
        appt.refresh_from_db()
        self.assertEqual(appt.status, 'Confirmed')

        # Admin toggles doctor availability
        self.client.force_login(self.admin_user)
        admin_res = self.client.get(reverse('administrator:home'))
        self.assertEqual(admin_res.status_code, 200)
        self.client.post(
            reverse('administrator:doctor_action', args=[self.doctor.id]),
            {'action': 'toggle_availability'},
        )
        self.doctor.refresh_from_db()
        self.assertFalse(self.doctor.is_available)

    def test_auth_and_profile_edit_flow(self):
        # Register a new patient
        reg_res = self.client.post(reverse('patient:register'), {
            'full_name': 'Riya Kapoor',
            'email': 'riya@example.com',
            'username': 'riya_k',
            'phone': '9988776655',
            'password1': 'ComplexPass987!',
            'password2': 'ComplexPass987!',
        })
        self.assertRedirects(reg_res, reverse('patient:dashboard'))

        # View and update profile
        prof_res = self.client.get(reverse('patient:profile'))
        self.assertEqual(prof_res.status_code, 200)
        edit_res = self.client.post(reverse('patient:edit_profile'), {
            'full_name': 'Riya Kapoor',
            'phone': '9988776655',
            'gender': 'Female',
            'blood_group': 'O+',
            'city': 'Pune',
            'state': 'Maharashtra',
            'pincode': '411001',
            'emergency_contact': '9112233445',
        })
        self.assertRedirects(edit_res, reverse('patient:profile'))

        # Logout & login via email
        self.client.post(reverse('patient:logout'))
        login_res = self.client.post(reverse('patient:login'), {
            'username': 'riya@example.com',
            'password': 'ComplexPass987!',
        })
        self.assertRedirects(login_res, reverse('patient:dashboard'))
