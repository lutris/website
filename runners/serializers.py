# pylint: disable=missing-docstring,too-few-public-methods
from rest_framework import serializers

from .models import Library, Runner, RunnerVersion, Runtime, RuntimeComponent

CLIENT_VERSION_CONTEXT = "client_version_number"


class RunnerVersionSerializer(serializers.ModelSerializer):
    class Meta:
        model = RunnerVersion
        fields = ("version", "architecture", "url", "default", "runtime")


class RunnerSerializer(serializers.ModelSerializer):
    versions = serializers.SerializerMethodField()

    class Meta:
        model = Runner
        fields = ("name", "slug", "icon", "website", "versions")

    def get_versions(self, runner):
        versions = runner.get_versions(self.context.get(CLIENT_VERSION_CONTEXT, 0))
        return RunnerVersionSerializer(versions, many=True).data


class RuntimeSerializer(serializers.ModelSerializer):
    class Meta:
        model = Runtime
        fields = ("id", "name", "created_at", "architecture", "url", "version", "versioned")


class RuntimeComponentSerializer(serializers.ModelSerializer):
    class Meta:
        model = RuntimeComponent
        fields = ("filename", "url", "modified_at")


class RuntimeDetailSerializer(serializers.ModelSerializer):
    components = RuntimeComponentSerializer(many=True)

    class Meta:
        model = Runtime
        fields = ("id", "name", "created_at", "components")


class LibrarySerializer(serializers.ModelSerializer):
    class Meta:
        model = Library
        fields = ("soname", "version", "architecture", "url", "sha256")
