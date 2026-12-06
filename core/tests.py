from unittest import mock
from urllib.parse import urlparse, parse_qs

from django.contrib.auth.tokens import default_token_generator
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from rest_framework_simplejwt.token_blacklist.models import OutstandingToken

from .models import User, CodingChallenge
from . import views

GENERIC_DETAIL = "If an account exists for that email, a reset link has been sent."
INVALID_LINK = "This reset link is invalid or has expired."


ORIGINAL_DISPATCH = views.dispatch_password_reset_email


def run_inline(email, link):
    views.send_password_reset_email(email, link)


@override_settings(FRONTEND_URL='http://client.test/')
class PasswordResetRequestTests(TestCase):
    def setUp(self):
        patcher = mock.patch.object(views, 'dispatch_password_reset_email', side_effect=run_inline)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.url = reverse('password_reset')
        self.user = User.objects.create_user(email='Jane@Example.com', password='oldpassword1')

    def post(self, email):
        return self.client.post(self.url, {'email': email}, content_type='application/json')

    def test_unknown_email(self):
        r = self.post('nobody@example.com')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {'detail': GENERIC_DETAIL})
        self.assertEqual(len(mail.outbox), 0)

    def test_inactive_user(self):
        User.objects.create_user(email='off@example.com', password='x' * 8, is_active=False)
        r = self.post('off@example.com')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(mail.outbox), 0)

    def test_send_failure_still_200(self):
        with mock.patch.object(views, 'send_mail', side_effect=OSError('smtp down')):
            with self.assertLogs(views.logger, level='ERROR'):
                r = self.post('Jane@Example.com')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {'detail': GENERIC_DETAIL})

    def test_valid_user_sends_one_mail_with_valid_link(self):
        r = self.post('Jane@Example.com')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(mail.outbox), 1)
        msg = mail.outbox[0]
        self.assertEqual(msg.to, ['Jane@example.com'])
        self.assertIn('1 hour', msg.body)
        link = next(w for w in msg.body.split() if w.startswith('http'))
        parsed = urlparse(link)
        self.assertEqual(f'{parsed.scheme}://{parsed.netloc}{parsed.path}',
                         'http://client.test/reset-password')
        qs = parse_qs(parsed.query)
        self.assertEqual(qs['uid'], [urlsafe_base64_encode(force_bytes(self.user.pk))])
        self.assertTrue(default_token_generator.check_token(self.user, qs['token'][0]))

    def test_case_insensitive_match(self):
        self.post('jane@example.com')
        self.assertEqual(len(mail.outbox), 1)

    def test_identical_response_known_and_unknown(self):
        known = self.post('Jane@Example.com')
        unknown = self.post('ghost@example.com')
        self.assertEqual(known.status_code, unknown.status_code)
        self.assertEqual(known.json(), unknown.json())

    def test_malformed_email_400(self):
        self.assertEqual(self.post('not-an-email').status_code, 400)
        r = self.client.post(self.url, {}, content_type='application/json')
        self.assertEqual(r.status_code, 400)
        self.assertEqual(len(mail.outbox), 0)

    def test_dispatch_submits_to_executor(self):
        with mock.patch.object(views, '_reset_mail_executor') as ex:
            ORIGINAL_DISPATCH('a@b.com', 'http://x')
        ex.submit.assert_called_once_with(views.send_password_reset_email, 'a@b.com', 'http://x')

    def test_stale_bearer_header_ignored(self):
        r = self.client.post(self.url, {'email': 'Jane@Example.com'},
                             content_type='application/json', HTTP_AUTHORIZATION='Bearer garbage')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(mail.outbox), 1)

    def test_no_hubspot_calls(self):
        with mock.patch.object(views, 'update_contact') as uc, \
                mock.patch('core.serializers.get_contact_id_by_email') as gc:
            self.post('Jane@Example.com')
            self.post('ghost@example.com')
        uc.assert_not_called()
        gc.assert_not_called()

    def test_exact_match_preferred_over_case_variant(self):
        User.objects.create_user(email='bob@example.com', password='x' * 8)
        User.objects.create_user(email='BOB@example.com', password='x' * 8)
        self.post('BOB@example.com')
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['BOB@example.com'])
        mail.outbox.clear()
        self.post('Bob@example.com')  # no exact match: deterministic fallback, still one mail
        self.assertEqual(len(mail.outbox), 1)


class PasswordResetConfirmTests(TestCase):
    def setUp(self):
        self.url = reverse('password_reset_confirm')
        self.user = User.objects.create_user(email='jane@example.com', password='oldpassword1')
        self.uid = urlsafe_base64_encode(force_bytes(self.user.pk))
        self.token = default_token_generator.make_token(self.user)

    def confirm(self, **overrides):
        body = {'uid': self.uid, 'token': self.token, 'password': 'newpassword1'}
        body.update(overrides)
        body = {k: v for k, v in body.items() if v is not None}
        return self.client.post(self.url, body, content_type='application/json')

    def login(self, password):
        return self.client.post(reverse('token_obtain_pair'),
                                {'email': 'jane@example.com', 'password': password},
                                content_type='application/json')

    def assert_invalid_link(self, r):
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json(), {'token': [INVALID_LINK]})

    def test_success_changes_password(self):
        r = self.confirm()
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {'detail': 'Your password has been reset.'})
        self.assertEqual(self.login('newpassword1').status_code, 200)
        self.assertEqual(self.login('oldpassword1').status_code, 401)

    def test_reused_token(self):
        self.assertEqual(self.confirm().status_code, 200)
        self.assert_invalid_link(self.confirm(password='another-pass1'))
        self.assertEqual(self.login('newpassword1').status_code, 200)

    def test_tampered_token(self):
        self.assert_invalid_link(self.confirm(token=self.token[:-1] + ('a' if self.token[-1] != 'a' else 'b')))
        self.assertEqual(self.login('oldpassword1').status_code, 200)

    def test_garbage_uid(self):
        self.assert_invalid_link(self.confirm(uid='!!!notbase64'))
        self.assert_invalid_link(self.confirm(uid=urlsafe_base64_encode(b'not-a-uuid')))
        self.assert_invalid_link(self.confirm(uid=urlsafe_base64_encode(b'\xff\xfe')))

    def test_unknown_user_uid(self):
        import uuid
        self.assert_invalid_link(self.confirm(uid=urlsafe_base64_encode(force_bytes(uuid.uuid4()))))

    def test_expired_token(self):
        with override_settings(PASSWORD_RESET_TIMEOUT=-1):
            self.assert_invalid_link(self.confirm())
        self.assertEqual(self.login('oldpassword1').status_code, 200)

    def test_inactive_user_rejected(self):
        self.user.is_active = False
        self.user.save()
        self.assert_invalid_link(self.confirm())

    def test_short_password(self):
        r = self.confirm(password='short')
        self.assertEqual(r.status_code, 400)
        self.assertIn('password', r.json())
        self.assertEqual(self.login('oldpassword1').status_code, 200)

    def test_missing_fields(self):
        for field in ('uid', 'token', 'password'):
            r = self.confirm(**{field: None})
            self.assertEqual(r.status_code, 400)
            self.assertIn(field, r.json())

    def test_stale_bearer_header_ignored(self):
        r = self.client.post(self.url, {'uid': self.uid, 'token': self.token, 'password': 'newpassword1'},
                             content_type='application/json', HTTP_AUTHORIZATION='Bearer garbage')
        self.assertEqual(r.status_code, 200)
        r = self.client.post(self.url, {}, content_type='application/json',
                             HTTP_AUTHORIZATION='Bearer garbage')
        self.assertEqual(r.status_code, 400)

    def test_login_smoke(self):
        r = self.login('oldpassword1')
        self.assertEqual(r.status_code, 200)
        self.assertIn('access', r.json())
        self.assertEqual(self.login('wrong-password').status_code, 401)


class RegisterAuthTests(TestCase):
    def test_register_ignores_stale_bearer(self):
        for i in range(3):
            CodingChallenge.objects.create(
                mini_lesson='l', init_temp='t', tests={'test_code': ''}, order=i)
        with mock.patch('core.serializers.get_contact_id_by_email', return_value=123), \
                mock.patch.object(views, 'update_contact', return_value=True):
            r = self.client.post(reverse('register'),
                                 {'email': 'new@example.com', 'password': 'password123'},
                                 content_type='application/json',
                                 HTTP_AUTHORIZATION='Bearer garbage')
        self.assertEqual(r.status_code, 201)
        self.assertEqual(set(r.json()), {'access', 'refresh'})
        self.assertEqual(OutstandingToken.objects.filter(user__email='new@example.com').count(), 1)


class SessionRevocationTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(email='jane@example.com', password='oldpassword1')

    def login(self, password='oldpassword1'):
        r = self.client.post(reverse('token_obtain_pair'),
                             {'email': 'jane@example.com', 'password': password},
                             content_type='application/json')
        self.assertEqual(r.status_code, 200)
        return r.json()

    def refresh(self, token):
        return self.client.post(reverse('token_refresh'), {'refresh': token},
                                content_type='application/json')

    def reset(self, password='newpassword1'):
        uid = urlsafe_base64_encode(force_bytes(self.user.pk))
        token = default_token_generator.make_token(self.user)
        return self.client.post(reverse('password_reset_confirm'),
                                {'uid': uid, 'token': token, 'password': password},
                                content_type='application/json')

    def test_refresh_unchanged_without_reset(self):
        tokens = self.login()
        self.assertEqual(OutstandingToken.objects.filter(user=self.user).count(), 1)
        r = self.refresh(tokens['refresh'])
        self.assertEqual(r.status_code, 200)
        self.assertIn('access', r.json())

    def test_reset_revokes_all_sessions(self):
        a, b = self.login(), self.login()
        self.assertEqual(self.refresh(a['refresh']).status_code, 200)
        self.assertEqual(self.reset().status_code, 200)
        self.assertEqual(self.refresh(a['refresh']).status_code, 401)
        self.assertEqual(self.refresh(b['refresh']).status_code, 401)

    def test_login_after_reset_works(self):
        self.login()
        self.reset()
        fresh = self.login('newpassword1')
        self.assertEqual(self.refresh(fresh['refresh']).status_code, 200)

    def test_registration_token_revoked_on_reset(self):
        for i in range(3):
            CodingChallenge.objects.create(
                mini_lesson='l', init_temp='t', tests={'test_code': ''}, order=i)
        with mock.patch('core.serializers.get_contact_id_by_email', return_value=1), \
                mock.patch.object(views, 'update_contact', return_value=True):
            r = self.client.post(reverse('register'),
                                 {'email': 'reg@example.com', 'password': 'password123'},
                                 content_type='application/json')
        refresh = r.json()['refresh']
        self.assertEqual(self.refresh(refresh).status_code, 200)
        self.user = User.objects.get(email='reg@example.com')
        self.assertEqual(self.reset().status_code, 200)
        self.assertEqual(self.refresh(refresh).status_code, 401)
