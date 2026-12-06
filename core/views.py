import hashlib
import logging
import random
from concurrent.futures import ThreadPoolExecutor
from django.conf import settings
from django.contrib.auth.tokens import default_token_generator
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.db import transaction
from django.utils import timezone
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_decode, urlsafe_base64_encode
from rest_framework import status
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import AllowAny
from rest_framework.generics import get_object_or_404
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken

from .models import User, CodingChallenge, SelectedChallenge
from .serializers import (
    RegisterSerializer,
    SelectedChallengeSerializer,
    PasswordResetRequestSerializer,
    PasswordResetConfirmSerializer,
)
from .hub_spot import update_contact
from .throttles import PasswordResetEmailThrottle, ScopedRateThrottle

logger = logging.getLogger(__name__)

RUN_CACHE_TTL = 24 * 60 * 60  # seconds
# Judge0 statuses that reflect the user's code (deterministic): 3 Accepted,
# 4 Wrong Answer, 6 Compilation Error, 7-12 Runtime Errors. Anything else
# (5 Time Limit Exceeded, 13 Internal Error, 14 Exec Format Error, ...) may be
# load- or infrastructure-dependent and is never cached.
CACHEABLE_STATUS_IDS = frozenset({3, 4, 6, 7, 8, 9, 10, 11, 12})


class ThrottledTokenObtainPairView(TokenObtainPairView):
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'login'


class ThrottledTokenRefreshView(TokenRefreshView):
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'refresh'


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def sync_hubspot(user, properties: dict) -> None:
    """Push contact properties to HubSpot. Failures are logged, never raised."""
    if user.hubspot_id is None:
        return
    if not update_contact(user.hubspot_id, properties):
        logger.warning(
            "HubSpot update failed for user %s (hubspot_id=%s): %s",
            user.email, user.hubspot_id, properties,
        )


def clean_stderr(stderr: str) -> str:
    if not stderr or 'SyntaxError' in stderr:
        return stderr
    lines = stderr.strip().split('\n')
    for line in reversed(lines):
        stripped = line.strip()
        if stripped and not stripped.startswith('File ') and not stripped.startswith('Traceback'):
            return stripped
    return stderr


class RegisterView(APIView):
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'register'
    # No authentication: a stale Bearer header must not turn into a 401.
    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        serializer = RegisterSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        user = serializer.save()

        all_challenges = list(CodingChallenge.objects.all())
        if len(all_challenges) < 3:
            return Response(
                {'detail': 'Not enough challenges in the database. Run seed_challenges first.'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        chosen = random.sample(all_challenges, 3)
        selected = []
        for challenge in chosen:
            selected.append(SelectedChallenge(
                applicant=user,
                challenge=challenge,
                submission=challenge.init_temp,
            ))
        SelectedChallenge.objects.bulk_create(selected)

        sync_hubspot(user, {
            'coding_challenge_account_created': timezone.now().date().isoformat(),
            'current_coding_challenge_step': 'Challenge #1',
            'coding_challenge_completed': 'false',
        })

        refresh = RefreshToken.for_user(user)
        return Response({
            'access': str(refresh.access_token),
            'refresh': str(refresh),
        }, status=status.HTTP_201_CREATED)


PASSWORD_RESET_REQUEST_DETAIL = "If an account exists for that email, a reset link has been sent."
PASSWORD_RESET_INVALID_LINK = "This reset link is invalid or has expired."


_reset_mail_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix='pw-reset-mail')


def send_password_reset_email(email: str, link: str) -> None:
    """Send the reset email. Failures are logged, never raised."""
    try:
        send_mail(
            subject='Reset your password',
            message=(
                'We received a request to reset your password.\n\n'
                f'Open this link to choose a new password:\n{link}\n\n'
                'This link expires in 1 hour. If you did not request a reset, '
                'you can ignore this email.'
            ),
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[email],
            fail_silently=False,
        )
    except Exception:
        logger.exception("Failed to send password reset email")


def dispatch_password_reset_email(email: str, link: str) -> None:
    """Queue the send on a small bounded pool so SMTP latency does not reveal
    whether the account exists.

    Tests patch this function to run the helper inline.
    """
    _reset_mail_executor.submit(send_password_reset_email, email, link)


class PasswordResetRequestView(APIView):
    throttle_classes = [ScopedRateThrottle, PasswordResetEmailThrottle]
    throttle_scope = 'password_reset'
    # No authentication: a stale Bearer header must not turn into a 401.
    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        serializer = PasswordResetRequestSerializer(data=request.data)
        if not serializer.is_valid():
            # Format errors say nothing about whether an account exists.
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        email = serializer.validated_data['email']
        active = User.objects.filter(is_active=True)
        user = (
            active.filter(email=email).first()
            or active.filter(email__iexact=email).order_by('pk').first()
        )
        if user is not None:
            uid = urlsafe_base64_encode(force_bytes(user.pk))
            token = default_token_generator.make_token(user)
            base = settings.FRONTEND_URL.rstrip('/')
            link = f'{base}/reset-password?uid={uid}&token={token}'
            dispatch_password_reset_email(user.email, link)

        return Response({'detail': PASSWORD_RESET_REQUEST_DETAIL}, status=status.HTTP_200_OK)


class PasswordResetConfirmView(APIView):
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'password_reset_confirm'
    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        serializer = PasswordResetConfirmSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        data = serializer.validated_data

        invalid = Response(
            {'token': [PASSWORD_RESET_INVALID_LINK]}, status=status.HTTP_400_BAD_REQUEST,
        )
        try:
            pk = urlsafe_base64_decode(data['uid']).decode()
            user = User.objects.get(pk=pk)
        except (ValueError, TypeError, OverflowError, User.DoesNotExist, ValidationError):
            return invalid
        if not user.is_active or not default_token_generator.check_token(user, data['token']):
            return invalid

        with transaction.atomic():
            user.set_password(data['password'])
            user.save()
            # Sign out every existing session. Already-issued access tokens
            # stay valid until they expire (<= 60 min).
            BlacklistedToken.objects.bulk_create(
                [BlacklistedToken(token=t) for t in OutstandingToken.objects.filter(user=user)],
                ignore_conflicts=True,
            )
        return Response({'detail': 'Your password has been reset.'}, status=status.HTTP_200_OK)


class ChallengeListView(APIView):
    def get(self, request):
        # select_related avoids N+1 queries when serializing nested challenge data
        selected = (
            SelectedChallenge.objects
            .filter(applicant=request.user)
            .select_related('challenge')
            .order_by('challenge__order')
        )
        serializer = SelectedChallengeSerializer(selected, many=True)
        return Response(serializer.data)


class SaveSubmissionView(APIView):
    # NOTE: This view intentionally does NOT import or call judge0.py
    def patch(self, request, pk):
        selected = get_object_or_404(
            SelectedChallenge, pk=pk, applicant=request.user
        )
        submission = request.data.get('submission', '')
        selected.submission = submission
        selected.save(update_fields=['submission'])
        return Response({'status': 'saved'})


class RunCodeView(APIView):
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'code_run'

    def post(self, request, pk):
        from . import judge0  # local import enforces Judge0-only-in-run-view rule

        selected = get_object_or_404(
            SelectedChallenge, pk=pk, applicant=request.user
        )

        user_code = request.data.get('submission', selected.submission)
        if not user_code or not user_code.strip():
            return Response(
                {'detail': 'No code submitted.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Save latest submission regardless of pass/fail
        selected.submission = user_code
        selected.save(update_fields=['submission'])

        tests = selected.challenge.tests or {}
        cache_key = 'run:{}:{}:{}'.format(
            selected.id, _sha256(user_code), _sha256(tests.get('test_code', '')),
        )
        try:
            result = cache.get(cache_key)
        except Exception:
            logger.warning("Run cache read failed", exc_info=True)
            result = None
        if result is None:
            try:
                source = judge0.build_source(user_code, tests)
                token = judge0.submit_to_judge0(source)
                result = judge0.poll_result(token)
            except TimeoutError:
                return Response(
                    {'detail': 'Code execution timed out. Please try again.'},
                    status=status.HTTP_504_GATEWAY_TIMEOUT,
                )
            except ConnectionError as e:
                return Response(
                    {'detail': str(e)},
                    status=status.HTTP_502_BAD_GATEWAY,
                )
            if result.get('status_id') in CACHEABLE_STATUS_IDS:
                try:
                    cache.set(cache_key, {
                        'passed': result['passed'],
                        'stdout': result['stdout'],
                        'stderr': result['stderr'],
                    }, RUN_CACHE_TTL)
                except Exception:
                    logger.warning("Run cache write failed", exc_info=True)

        # Only mark passed=True, never revert to False once passed
        if result['passed'] and not selected.passed:
            selected.passed = True
            selected.save(update_fields=['passed'])

            # Challenge number = position (1-3) among the user's challenges by order,
            # matching how ChallengeListView presents them.
            ordered_ids = list(
                SelectedChallenge.objects
                .filter(applicant=request.user)
                .order_by('challenge__order')
                .values_list('id', flat=True)
            )
            position = ordered_ids.index(selected.id) + 1
            next_step = 'Completed' if position >= len(ordered_ids) else f'Challenge #{position + 1}'
            sync_hubspot(request.user, {'current_coding_challenge_step': next_step})

        return Response({
            'passed': selected.passed,
            'stdout': result['stdout'],
            'stderr': clean_stderr(result['stderr']),
        })


class UserCompleteView(APIView):
    def patch(self, request):
        user = request.user
        selected = SelectedChallenge.objects.filter(applicant=user)

        if selected.count() < 3:
            return Response(
                {'detail': 'Challenges not yet assigned.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if selected.filter(passed=False).exists():
            return Response(
                {'detail': 'All challenges must be passed before submitting.'},
                status=status.HTTP_403_FORBIDDEN,
            )

        user.completed = True
        user.save(update_fields=['completed'])
        sync_hubspot(user, {'coding_challenge_completed': 'true'})
        return Response({'detail': 'Application submitted successfully.'})
