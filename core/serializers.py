from rest_framework import serializers
from .models import User, CodingChallenge, SelectedChallenge
from .hub_spot import get_contact_id_by_email

HUBSPOT_EMAIL_NOT_FOUND = (
    "This email is not found, ensure to use the same email from step 1 of the application"
)


class RegisterSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, min_length=8)

    class Meta:
        model = User
        fields = ('email', 'password')

    def validate_email(self, value):
        # Runs after the model's unique-email validator, so already-registered
        # emails are rejected without calling HubSpot.
        hubspot_id = get_contact_id_by_email(value)
        if hubspot_id is None:
            raise serializers.ValidationError(HUBSPOT_EMAIL_NOT_FOUND)
        self._hubspot_id = hubspot_id
        return value

    def create(self, validated_data):
        user = User.objects.create_user(
            email=validated_data['email'],
            password=validated_data['password'],
            hubspot_id=self._hubspot_id,
        )
        return user


class CodingChallengeSerializer(serializers.ModelSerializer):
    class Meta:
        model = CodingChallenge
        fields = ('id', 'mini_lesson', 'init_temp', 'order')
        # NOTE: 'tests' is intentionally excluded — never sent to client


class SelectedChallengeSerializer(serializers.ModelSerializer):
    challenge = CodingChallengeSerializer(read_only=True)

    class Meta:
        model = SelectedChallenge
        fields = ('id', 'challenge', 'submission', 'passed')


class PasswordResetRequestSerializer(serializers.Serializer):
    email = serializers.EmailField()


class PasswordResetConfirmSerializer(serializers.Serializer):
    uid = serializers.CharField()
    token = serializers.CharField()
    # Same rule as RegisterSerializer (no Django password validators).
    password = serializers.CharField(write_only=True, min_length=8)
