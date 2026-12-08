from __future__ import annotations

from rest_framework import serializers


class IdentitySignalSerializer(serializers.Serializer):
    type = serializers.CharField(max_length=48)
    value = serializers.CharField(max_length=2048, allow_blank=True, required=False, default="")
    source = serializers.CharField(max_length=48, allow_blank=True, required=False, default="")
    read_status = serializers.CharField(max_length=32, allow_blank=True, required=False, default="ok")


class DeviceMetadataSerializer(serializers.Serializer):
    manufacturer = serializers.CharField(max_length=120, allow_blank=True, required=False, default="")
    model = serializers.CharField(max_length=120, allow_blank=True, required=False, default="")
    product = serializers.CharField(max_length=120, allow_blank=True, required=False, default="")
    android_release = serializers.CharField(max_length=40, allow_blank=True, required=False, default="")
    android_sdk = serializers.IntegerField(required=False, allow_null=True, min_value=1, max_value=100)
    build_fingerprint = serializers.CharField(max_length=300, allow_blank=True, required=False, default="")
    display_name = serializers.CharField(max_length=200, allow_blank=True, required=False, default="")
    install_metadata = serializers.DictField(required=False, default=dict)


class ChallengeSerializer(serializers.Serializer):
    installation_id = serializers.UUIDField()
    public_key = serializers.CharField(max_length=8192)
    algorithm = serializers.ChoiceField(choices=["ECDSA_P256", "RSA_2048"])
    key_protection = serializers.ChoiceField(choices=["hardware_backed", "keystore", "software"])


class ActivationSerializer(serializers.Serializer):
    request_id = serializers.UUIDField()
    action = serializers.ChoiceField(choices=["activate", "request_reactivation"])
    activation_code = serializers.CharField(max_length=64, trim_whitespace=True, write_only=True)
    installation_id = serializers.UUIDField()
    public_key = serializers.CharField(max_length=8192)
    algorithm = serializers.ChoiceField(choices=["ECDSA_P256", "RSA_2048"])
    key_protection = serializers.ChoiceField(choices=["hardware_backed", "keystore", "software"])
    challenge_id = serializers.UUIDField()
    nonce_signature = serializers.CharField(max_length=2048)
    app_version_name = serializers.CharField(max_length=40, allow_blank=True)
    app_version_code = serializers.IntegerField(min_value=1)
    device_time_utc = serializers.DateTimeField(required=False, allow_null=True)
    identity_signals = IdentitySignalSerializer(many=True, required=False, default=list)
    device_metadata = DeviceMetadataSerializer(required=False, default=dict)
    reactivation_reason = serializers.CharField(max_length=500, allow_blank=True, required=False, default="")
    previous_activation_id = serializers.UUIDField(required=False, allow_null=True)


class NotificationAckSerializer(serializers.Serializer):
    notification_id = serializers.UUIDField()
    received_at = serializers.DateTimeField(required=False, allow_null=True)
    read_at = serializers.DateTimeField(required=False, allow_null=True)


class SyncSerializer(serializers.Serializer):
    request_id = serializers.UUIDField()
    installation_id = serializers.UUIDField()
    activation_id = serializers.UUIDField()
    challenge_id = serializers.UUIDField()
    nonce_signature = serializers.CharField(max_length=2048)
    app_version_name = serializers.CharField(max_length=40, allow_blank=True)
    app_version_code = serializers.IntegerField(min_value=1)
    trigger = serializers.ChoiceField(
        choices=["launch", "foreground", "connectivity", "periodic", "after_boot", "warning", "manual"]
    )
    device_time_utc = serializers.DateTimeField(required=False, allow_null=True)
    last_applied_entitlement_serial = serializers.IntegerField(min_value=0, default=0)
    clock_anomaly = serializers.BooleanField(default=False)
    changed_identity_signals = IdentitySignalSerializer(many=True, required=False, default=list)
    changed_device_metadata = DeviceMetadataSerializer(required=False, default=dict)
    notification_acks = NotificationAckSerializer(many=True, required=False, default=list)
    update_state = serializers.DictField(required=False, default=dict)
    local_sync_failures = serializers.ListField(child=serializers.DictField(), required=False, default=list)
