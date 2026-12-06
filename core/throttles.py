import hashlib

from rest_framework.throttling import ScopedRateThrottle, SimpleRateThrottle

# Scoped throttles read ``view.throttle_scope``. ScopedRateThrottle keys on the
# user id when authenticated and on the client IP otherwise (IP is derived
# through DRF's NUM_PROXIES handling).
IPScopedThrottle = ScopedRateThrottle


class PasswordResetEmailThrottle(SimpleRateThrottle):
    """Per-email throttle for the password-reset request.

    The key is the sha256 of the normalized email as submitted. There is no
    User lookup, so the outcome is identical for known and unknown accounts, and
    the raw address is never stored in the cache.
    """

    scope = 'password_reset_email'

    def get_cache_key(self, request, view):
        data = request.data
        email = data.get('email', '') if hasattr(data, 'get') else ''
        if not isinstance(email, str):
            return None
        email = email.strip().lower()
        if not email:
            return None
        digest = hashlib.sha256(email.encode()).hexdigest()
        return self.cache_format % {'scope': self.scope, 'ident': digest}
