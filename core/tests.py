from unittest import mock
from urllib.parse import urlparse, parse_qs

from django.contrib.auth.tokens import default_token_generator
from django.core import mail
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from rest_framework.test import APIClient
from rest_framework.throttling import SimpleRateThrottle
from rest_framework_simplejwt.token_blacklist.models import OutstandingToken

from .models import User, CodingChallenge, SelectedChallenge
from . import views

class CacheClearMixin:
    """Reset throttle counters and the run-result cache before every test.

    Hooked into _pre_setup so it runs even when a test class defines its own
    setUp without calling super().
    """

    def _pre_setup(self):
        super()._pre_setup()
        cache.clear()


GENERIC_DETAIL = "If an account exists for that email, a reset link has been sent."
INVALID_LINK = "This reset link is invalid or has expired."


ORIGINAL_DISPATCH = views.dispatch_password_reset_email


def run_inline(email, link):
    views.send_password_reset_email(email, link)


@override_settings(FRONTEND_URL='http://client.test/')
class PasswordResetRequestTests(CacheClearMixin, TestCase):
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


class PasswordResetConfirmTests(CacheClearMixin, TestCase):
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


class RegisterAuthTests(CacheClearMixin, TestCase):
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


class SessionRevocationTests(CacheClearMixin, TestCase):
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


def low_rates(**rates):
    return mock.patch.dict(SimpleRateThrottle.THROTTLE_RATES, rates)


def make_challenges(n=3, test_code='assert True'):
    for i in range(n):
        CodingChallenge.objects.create(
            mini_lesson='l', init_temp='t', tests={'test_code': test_code}, order=i)


class ThrottleTests(CacheClearMixin, TestCase):
    def post(self, name, data, **extra):
        return self.client.post(reverse(name), data, content_type='application/json', **extra)

    def assert_throttled(self, r):
        self.assertEqual(r.status_code, 429)
        self.assertIn('Retry-After', r)
        self.assertTrue(r['Retry-After'].isdigit())
        self.assertIn('Request was throttled', r.json()['detail'])

    def test_login_throttled(self):
        User.objects.create_user(email='a@example.com', password='password123')
        with low_rates(login='2/min'):
            for _ in range(2):
                r = self.post('token_obtain_pair', {'email': 'a@example.com', 'password': 'nope'})
                self.assertEqual(r.status_code, 401)
            self.assert_throttled(
                self.post('token_obtain_pair', {'email': 'a@example.com', 'password': 'nope'}))

    def test_refresh_throttled(self):
        with low_rates(refresh='2/min'):
            for _ in range(2):
                self.assertEqual(self.post('token_refresh', {'refresh': 'x'}).status_code, 401)
            self.assert_throttled(self.post('token_refresh', {'refresh': 'x'}))

    def test_register_throttled(self):
        with low_rates(register='2/hour'):
            for _ in range(2):
                self.assertEqual(self.post('register', {}).status_code, 400)
            self.assert_throttled(self.post('register', {}))

    def test_password_reset_ip_throttled(self):
        with low_rates(password_reset='2/hour'):
            for i in range(2):
                self.assertEqual(
                    self.post('password_reset', {'email': f'u{i}@example.com'}).status_code, 200)
            self.assert_throttled(self.post('password_reset', {'email': 'u9@example.com'}))

    def test_password_reset_confirm_throttled(self):
        with low_rates(password_reset_confirm='2/hour'):
            for _ in range(2):
                self.assertEqual(self.post('password_reset_confirm', {}).status_code, 400)
            self.assert_throttled(self.post('password_reset_confirm', {}))

    def test_code_run_throttled_per_user(self):
        make_challenges()
        ch = CodingChallenge.objects.first()
        users = [User.objects.create_user(email=f'u{i}@example.com', password='password123')
                 for i in range(2)]
        sel = [SelectedChallenge.objects.create(applicant=u, challenge=ch) for u in users]
        clients = []
        for u in users:
            c = APIClient()
            c.force_authenticate(u)
            clients.append(c)
        fake = {'passed': False, 'stdout': '', 'stderr': 'boom', 'status_id': 11}
        with low_rates(code_run='2/min'), \
                mock.patch('core.judge0.submit_to_judge0', return_value='t'), \
                mock.patch('core.judge0.poll_result', return_value=fake):
            url0 = reverse('challenge_run', args=[sel[0].id])
            url1 = reverse('challenge_run', args=[sel[1].id])
            for _ in range(2):
                self.assertEqual(clients[0].post(url0, {'submission': 'x=1'}, format='json').status_code, 200)
            self.assert_throttled(clients[0].post(url0, {'submission': 'x=1'}, format='json'))
            # A different user has their own bucket.
            self.assertEqual(clients[1].post(url1, {'submission': 'x=1'}, format='json').status_code, 200)

    def test_separate_ips_get_separate_buckets(self):
        with low_rates(register='1/hour'):
            self.assertEqual(self.post('register', {}, REMOTE_ADDR='10.0.0.1').status_code, 400)
            self.assertEqual(self.post('register', {}, REMOTE_ADDR='10.0.0.1').status_code, 429)
            self.assertEqual(self.post('register', {}, REMOTE_ADDR='10.0.0.2').status_code, 400)

    @override_settings(REST_FRAMEWORK={
        **__import__('django.conf').conf.settings.REST_FRAMEWORK, 'NUM_PROXIES': 1})
    def test_spoofed_xff_does_not_change_bucket(self):
        with low_rates(register='1/hour'):
            hdr = {'REMOTE_ADDR': '10.0.0.9'}
            r1 = self.post('register', {}, HTTP_X_FORWARDED_FOR='1.1.1.1, 5.5.5.5', **hdr)
            r2 = self.post('register', {}, HTTP_X_FORWARDED_FOR='2.2.2.2, 5.5.5.5', **hdr)
            self.assertEqual(r1.status_code, 400)
            self.assertEqual(r2.status_code, 429)
            # A different last hop is a different client.
            r3 = self.post('register', {}, HTTP_X_FORWARDED_FOR='1.1.1.1, 6.6.6.6', **hdr)
            self.assertEqual(r3.status_code, 400)

    @override_settings(REST_FRAMEWORK={
        **__import__('django.conf').conf.settings.REST_FRAMEWORK, 'NUM_PROXIES': 0})
    def test_zero_proxies_ignores_xff(self):
        # NUM_PROXIES=0: X-Forwarded-For is ignored, REMOTE_ADDR is the key.
        with low_rates(register='1/hour'):
            hdr = {'REMOTE_ADDR': '10.0.0.7'}
            r1 = self.post('register', {}, HTTP_X_FORWARDED_FOR='1.1.1.1', **hdr)
            r2 = self.post('register', {}, HTTP_X_FORWARDED_FOR='2.2.2.2', **hdr)
            self.assertEqual(r1.status_code, 400)
            self.assertEqual(r2.status_code, 429)

    def test_num_proxies_code_default_is_zero(self):
        import importlib, os
        from api_proj import settings as settings_module
        self.addCleanup(importlib.reload, settings_module)
        with mock.patch.dict(os.environ, clear=False):
            os.environ.pop('NUM_PROXIES', None)
            with mock.patch('dotenv.load_dotenv'):
                reloaded = importlib.reload(settings_module)
            self.assertEqual(reloaded.REST_FRAMEWORK['NUM_PROXIES'], 0)

    def test_run_survives_cache_errors(self):
        make_challenges()
        user = User.objects.create_user(email='c@example.com', password='password123')
        sel = SelectedChallenge.objects.create(applicant=user, challenge=CodingChallenge.objects.first())
        c = APIClient()
        c.force_authenticate(user)
        fake = {'passed': False, 'stdout': '', 'stderr': '', 'status_id': 4}
        with mock.patch('core.judge0.submit_to_judge0', return_value='t'), \
                mock.patch('core.judge0.poll_result', return_value=fake) as poll, \
                mock.patch.object(views, 'cache', **{'get.side_effect': OSError, 'set.side_effect': OSError}):
            with self.assertLogs(views.logger, level='WARNING'):
                r = c.post(reverse('challenge_run', args=[sel.id]), {'submission': 'x=1'}, format='json')
            poll.assert_called_once()
        self.assertEqual(r.status_code, 200)
        self.assertEqual(set(r.json()), {'passed', 'stdout', 'stderr'})

    def test_login_refresh_register_shapes_unchanged(self):
        make_challenges()
        User.objects.create_user(email='a@example.com', password='password123')
        r = self.post('token_obtain_pair', {'email': 'a@example.com', 'password': 'password123'})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(set(r.json()), {'access', 'refresh'})
        r2 = self.post('token_refresh', {'refresh': r.json()['refresh']})
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(set(r2.json()), {'access'})
        with mock.patch('core.serializers.get_contact_id_by_email', return_value=1), \
                mock.patch.object(views, 'update_contact', return_value=True):
            r3 = self.post('register', {'email': 'n@example.com', 'password': 'password123'})
        self.assertEqual(r3.status_code, 201)
        self.assertEqual(set(r3.json()), {'access', 'refresh'})


class PasswordResetEmailThrottleTests(CacheClearMixin, TestCase):
    def setUp(self):
        patcher = mock.patch.object(views, 'dispatch_password_reset_email')
        self.dispatch = patcher.start()
        self.addCleanup(patcher.stop)
        User.objects.create_user(email='known@example.com', password='password123')

    def post(self, email, **extra):
        return self.client.post(reverse('password_reset'), {'email': email},
                                content_type='application/json', **extra)

    def run_sequence(self, email, variants=None):
        out = []
        for i in range(4):
            e = variants[i] if variants else email
            r = self.post(e, REMOTE_ADDR=f'10.1.0.{i}')  # distinct IPs: only the email throttle can fire
            out.append((r.status_code, r.json(), r.has_header('Retry-After')))
        return out

    def test_identical_for_known_and_unknown(self):
        with low_rates(password_reset_email='3/hour', password_reset='100/hour'):
            known = self.run_sequence('known@example.com')
            unknown = self.run_sequence('ghost@example.com')
        self.assertEqual([k[0] for k in known], [200, 200, 200, 429])
        self.assertEqual([k[0] for k in unknown], [200, 200, 200, 429])
        import re
        norm = lambda body: re.sub(r'\d+ seconds', 'N seconds', body['detail'])
        self.assertEqual(norm(known[3][1]), norm(unknown[3][1]))
        self.assertEqual(known[0][1], {'detail': GENERIC_DETAIL})
        self.assertTrue(known[3][2] and unknown[3][2])

    def test_email_normalized(self):
        with low_rates(password_reset_email='3/hour', password_reset='100/hour'):
            res = self.run_sequence(None, ['Known@Example.com', ' known@example.com ',
                                           'KNOWN@EXAMPLE.COM', 'known@example.com'])
        self.assertEqual([r[0] for r in res], [200, 200, 200, 429])

    def test_raw_email_not_stored_in_cache(self):
        with low_rates(password_reset_email='3/hour'):
            self.post('known@example.com')
        from django.db import connection
        with connection.cursor() as c:
            c.execute("SELECT cache_key FROM django_cache")
            keys = ' '.join(row[0] for row in c.fetchall())
        self.assertNotIn('known@example.com', keys)

    def test_missing_email_not_email_throttled(self):
        with low_rates(password_reset_email='1/hour', password_reset='100/hour'):
            for _ in range(3):
                r = self.client.post(reverse('password_reset'), {}, content_type='application/json')
                self.assertEqual(r.status_code, 400)


class RunCacheTests(CacheClearMixin, TestCase):
    def setUp(self):
        make_challenges(test_code='assert f() == 1')
        self.user = User.objects.create_user(
            email='u@example.com', password='password123', hubspot_id='42')
        self.sel = SelectedChallenge.objects.create(
            applicant=self.user, challenge=CodingChallenge.objects.order_by('order').first())
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.url = reverse('challenge_run', args=[self.sel.id])
        self.submit = mock.patch('core.judge0.submit_to_judge0', return_value='tok')
        self.poll = mock.patch('core.judge0.poll_result')
        self.submit_m = self.submit.start()
        self.poll_m = self.poll.start()
        self.sync = mock.patch.object(views, 'sync_hubspot')
        self.sync_m = self.sync.start()
        for p in (self.submit, self.poll, self.sync):
            self.addCleanup(p.stop)

    def run_code(self, code='def f(): return 1'):
        return self.client.post(self.url, {'submission': code}, format='json')

    def result(self, passed=True, status_id=3, stderr=''):
        return {'passed': passed, 'stdout': 'out', 'stderr': stderr, 'status_id': status_id}

    def test_second_identical_run_skips_judge0(self):
        self.poll_m.return_value = self.result()
        r1, r2 = self.run_code(), self.run_code()
        self.assertEqual(self.poll_m.call_count, 1)
        self.assertEqual(r1.json(), r2.json())
        self.assertEqual(set(r2.json()), {'passed', 'stdout', 'stderr'})

    def test_changed_code_calls_judge0(self):
        self.poll_m.return_value = self.result()
        self.run_code('def f(): return 1')
        self.run_code('def f(): return 1  # changed')
        self.assertEqual(self.poll_m.call_count, 2)

    def test_changed_tests_invalidate_cache(self):
        self.poll_m.return_value = self.result()
        self.run_code()
        ch = self.sel.challenge
        ch.tests = {'test_code': 'assert f() == 2'}
        ch.save()
        self.run_code()
        self.assertEqual(self.poll_m.call_count, 2)

    def test_cached_failure_returns_cleaned_stderr_identically(self):
        self.poll_m.return_value = self.result(
            passed=False, status_id=11,
            stderr='Traceback (most recent call last):\n  File "x", line 1\nNameError: boom')
        r1, r2 = self.run_code(), self.run_code()
        self.assertEqual(self.poll_m.call_count, 1)
        self.assertEqual(r1.json(), r2.json())
        self.assertEqual(r2.json()['stderr'], 'NameError: boom')
        self.assertFalse(r2.json()['passed'])

    def test_timeout_not_cached(self):
        self.poll_m.side_effect = TimeoutError('t')
        self.assertEqual(self.run_code().status_code, 504)
        self.assertEqual(self.run_code().status_code, 504)
        self.assertEqual(self.poll_m.call_count, 2)

    def test_connection_error_not_cached(self):
        self.poll_m.side_effect = ConnectionError('c')
        self.assertEqual(self.run_code().status_code, 502)
        self.assertEqual(self.run_code().status_code, 502)
        self.assertEqual(self.poll_m.call_count, 2)

    def test_judge0_internal_error_not_cached(self):
        for sid in (13, 5, 14):
            cache.clear()
            self.poll_m.reset_mock()
            self.poll_m.return_value = self.result(passed=False, status_id=sid)
            self.run_code()
            self.run_code()
            self.assertEqual(self.poll_m.call_count, 2, sid)

    def test_cached_pass_keeps_passed_and_syncs_once(self):
        self.poll_m.return_value = self.result()
        r1 = self.run_code()
        self.assertTrue(r1.json()['passed'])
        self.assertEqual(self.sync_m.call_count, 1)
        r2 = self.run_code()
        self.assertEqual(self.poll_m.call_count, 1)
        self.assertTrue(r2.json()['passed'])
        self.assertEqual(self.sync_m.call_count, 1)
        self.sel.refresh_from_db()
        self.assertTrue(self.sel.passed)

    def test_cached_pass_after_prior_failure_flips_once(self):
        # Pass is cached while the row is not yet passed (e.g. passed reset): the hit still flips it.
        self.poll_m.return_value = self.result()
        self.run_code()
        SelectedChallenge.objects.filter(pk=self.sel.pk).update(passed=False)
        r = self.run_code()
        self.assertEqual(self.poll_m.call_count, 1)
        self.assertTrue(r.json()['passed'])
        self.assertEqual(self.sync_m.call_count, 2)

    def test_later_failing_run_does_not_revert_passed(self):
        self.poll_m.return_value = self.result()
        self.run_code()
        self.poll_m.return_value = self.result(passed=False, status_id=4)
        r = self.run_code('def f(): return 2')
        self.assertTrue(r.json()['passed'])
