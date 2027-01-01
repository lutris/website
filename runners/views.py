# pylint: disable=missing-docstring, too-many-ancestors, no-member
import os

from django.conf import settings
from django.core.exceptions import ValidationError
from django.http import Http404
from django.utils import timezone
from rest_framework import filters, generics, status, views
from rest_framework.exceptions import APIException
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response

from common.permissions import IsAdminOrReadOnly
from hardware.models import get_hardware_features
from runners.models import (
    NO_VERSION_LIMIT,
    Library,
    Runner,
    RunnerRuntime,
    RunnerVersion,
    Runtime,
    RuntimeComponent,
)
from runners.serializers import (
    CLIENT_VERSION_CONTEXT,
    LibrarySerializer,
    RunnerSerializer,
    RunnerVersionSerializer,
    RuntimeDetailSerializer,
    RuntimeSerializer,
)

# Query parameter for the Vulkan version of the client, like 1.3.290
VULKAN_VERSION_PARAM = "vulkan_version"
# Major and minor numbers of the Vulkan version current DXVK and VKD3D need
MODERN_VULKAN_VERSION = (1, 3)


class ClientTooOld(APIException):
    status_code = 426
    default_detail = "Your Lutris client is out of date. Please upgrade."
    default_code = "client_out_of_date"


class RunnerListView(generics.ListAPIView):
    serializer_class = RunnerSerializer
    queryset = Runner.objects.all()
    filter_backends = (filters.SearchFilter,)
    search_fields = ("name",)

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context[CLIENT_VERSION_CONTEXT] = get_request_client_version_number(self.request)
        return context


class RunnerDetailView(generics.RetrieveUpdateAPIView):
    serializer_class = RunnerSerializer
    lookup_field = "slug"
    queryset = Runner.objects.all()

    def get(self, request, slug):  # pylint: disable=W0221
        try:
            runner = Runner.objects.get(slug=slug)
        except Runner.DoesNotExist:
            return Response(status=404)
        serializer = RunnerSerializer(
            runner,
            context={CLIENT_VERSION_CONTEXT: get_request_client_version_number(request)},
        )
        return Response(serializer.data)


class RunnerUploadView(generics.CreateAPIView):
    serializer_class = RunnerSerializer
    lookup_field = "slug"
    queryset = Runner.objects.all()
    parser_classes = (MultiPartParser, FormParser)
    permission_classes = (IsAdminOrReadOnly,)

    # Optional fields: the runtime the build is made for, and the first client
    # version it is delivered to
    RUNTIME_FIELD = "runtime"
    MIN_CLIENT_VERSION_FIELD = "min_client_version"

    @staticmethod
    def upload(request):
        """Handles the file upload

        Return:
            The runner's public URL
        """
        uploaded_file = request.data["file"]
        runner_dir = os.path.join(settings.FILES_ROOT, "runners/")
        if not os.path.isdir(runner_dir):
            os.makedirs(runner_dir)
        dest_file_path = os.path.join(runner_dir, uploaded_file.name)

        with open(dest_file_path, "wb") as runner_file:
            for chunk in uploaded_file.chunks():
                runner_file.write(chunk)

        return settings.FILES_URL + "runners/" + uploaded_file.name

    def post(self, request, slug, *args, **kwargs):  # pylint: disable=arguments-differ
        try:
            runner = Runner.objects.get(slug=slug)
        except Runner.DoesNotExist:
            return Response(status=404)
        serializer = RunnerSerializer(runner)
        if "url" in request.data:
            url = request.data["url"]
        else:
            url = self.upload(request)
        runtime = request.data.get(self.RUNTIME_FIELD, RunnerRuntime.HOST)
        if runtime not in RunnerRuntime.values:
            return Response(
                {self.RUNTIME_FIELD: f"Unknown runtime '{runtime}'"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        min_version = NO_VERSION_LIMIT
        min_client_version = request.data.get(self.MIN_CLIENT_VERSION_FIELD)
        if min_client_version:
            try:
                min_version = get_version_number(min_client_version)
            except ValueError:
                return Response(
                    {self.MIN_CLIENT_VERSION_FIELD: "Expected a client version like 0.5.23"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        runner_version = RunnerVersion.objects.create(
            runner=runner,
            version=request.data["version"],
            architecture=request.data["architecture"],
            url=url,
            runtime=runtime,
            min_version=min_version,
        )
        runner_version.save()
        if min_version:
            # A client can't tell two builds of the same version apart: the ones made
            # for older clients are no longer delivered to the clients that get this one.
            runner.runner_versions.filter(
                version=runner_version.version, architecture=runner_version.architecture
            ).exclude(pk=runner_version.pk).stop_before(min_version)

        return Response(serializer.data, status=status.HTTP_201_CREATED)


class RunnerDefaultView(views.APIView):
    """Make a build the default one of its runner, for the clients it is delivered to"""

    parser_classes = (MultiPartParser, FormParser)
    permission_classes = (IsAdminOrReadOnly,)

    VERSION_FIELD = "version"
    ARCHITECTURE_FIELD = "architecture"
    # Optional: builds run on the host unless stated otherwise
    RUNTIME_FIELD = RunnerUploadView.RUNTIME_FIELD

    def post(self, request, slug):
        missing_fields = {
            field: "This field is required."
            for field in (self.VERSION_FIELD, self.ARCHITECTURE_FIELD)
            if not request.data.get(field)
        }
        if missing_fields:
            return Response(missing_fields, status=status.HTTP_400_BAD_REQUEST)
        runner_version = RunnerVersion.objects.filter(
            runner__slug=slug,
            version=request.data[self.VERSION_FIELD],
            architecture=request.data[self.ARCHITECTURE_FIELD],
            runtime=request.data.get(self.RUNTIME_FIELD, RunnerRuntime.HOST),
        ).first()
        if not runner_version:
            raise Http404
        runner_version.make_default()
        return Response(RunnerVersionSerializer(runner_version).data)


def get_version_number(version):
    """Return a decimal conversion of a version string"""
    version_parts = version.split(".")
    if len(version_parts) < 3:
        raise ValueError
    if len(version_parts) == 3:
        version_parts.append(0)
    release, major, minor, patch = version_parts[:4]
    return int(release) * 100000000 + int(major) * 1000000 + int(minor) * 1000 + int(patch)


def get_client_version_number(user_agent):
    """Return the version number of the Lutris client sending the request,
    or 0 if the request doesn't come from Lutris"""
    if not user_agent.startswith("Lutris"):
        return 0
    # The client sends "Lutris 0.5.22"; accept "Lutris/0.5.22" as well
    user_agent_parts = user_agent.replace("/", " ").split()
    try:
        return get_version_number(user_agent_parts[1])
    except (IndexError, ValueError) as ex:
        raise ClientTooOld from ex


def get_request_client_version_number(request):
    """Return the version number of the Lutris client sending the request,
    or 0 if the request doesn't identify itself as a Lutris client"""
    return get_client_version_number(request.META.get("HTTP_USER_AGENT", ""))


class RuntimeListView(generics.ListCreateAPIView):
    serializer_class = RuntimeSerializer
    parser_classes = (MultiPartParser, FormParser)
    permission_classes = (IsAdminOrReadOnly,)

    def get_queryset(self):
        """Match lutris games against service appids"""
        try:
            user_agent = self.request.META["HTTP_USER_AGENT"]
        except KeyError:
            return Response("Invalid request", status=status.HTTP_403_FORBIDDEN)
        version_number = get_client_version_number(user_agent)
        if version_number and version_number < 5011000:
            raise ClientTooOld

        queryset = Runtime.objects.for_client(version_number)
        filter_enabled = self.request.GET.get("enabled")
        if filter_enabled:
            return queryset.filter(enabled=True)
        return queryset

    def get(self, request):  # pylint: disable=W0221
        queryset = self.get_queryset()
        serializer = RuntimeSerializer(queryset, many=True)
        return Response(serializer.data)

    def post(self, request):  # pylint: disable=W0221
        runtime, created = Runtime.objects.get_or_create(
            name=request.data["name"], url=request.data["url"]
        )
        runtime.created_at = timezone.now()
        runtime.save()
        serializer = RuntimeSerializer(runtime)

        if created:
            response_status = status.HTTP_201_CREATED
        else:
            response_status = status.HTTP_200_OK

        return Response(serializer.data, status=response_status)


class RuntimeDetailView(generics.RetrieveAPIView):
    """View the details of a runtime item with all its indiviual components"""

    serializer_class = RuntimeDetailSerializer
    queryset = Runtime.objects.all()
    lookup_field = "name"
    permission_classes = (IsAdminOrReadOnly,)

    def get_object(self):
        """Several runtimes can share a name (e.g. DXVK 1.x and 2.x), use the most recent one"""
        runtime = self.get_queryset().filter(name=self.kwargs[self.lookup_field]).first()
        if not runtime:
            raise Http404
        self.check_object_permissions(self.request, runtime)
        return runtime

    def post(self, request, name):
        """POST creates a new component in the current runtime item"""
        runtime = Runtime.objects.filter(name=name).first()
        if not runtime:
            return Response(status=status.HTTP_400_BAD_REQUEST)

        url = request.data.get("url")
        filename = request.data.get("filename")
        if not url or not filename:
            return Response(status=status.HTTP_400_BAD_REQUEST)
        component, _created = RuntimeComponent.objects.get_or_create(
            runtime=runtime, filename=filename
        )
        component.url = url
        component.save()
        return Response("", status=status.HTTP_201_CREATED)


class RuntimeUpdateView(views.APIView):
    """Point a runtime at the archive of a new version. Clients are given the
    new archive right away."""

    parser_classes = (MultiPartParser, FormParser)
    permission_classes = (IsAdminOrReadOnly,)

    URL_FIELD = "url"
    # Optional: runtimes that aren't versioned keep theirs for reference only
    VERSION_FIELD = "version"

    def patch(self, request, pk):
        runtime = Runtime.objects.filter(pk=pk).first()
        if not runtime:
            raise Http404
        url = request.data.get(self.URL_FIELD)
        if not url:
            return Response(
                {self.URL_FIELD: "This field is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        runtime.url = url
        if self.VERSION_FIELD in request.data:
            runtime.version = request.data[self.VERSION_FIELD]
        try:
            runtime.full_clean()
        except ValidationError as ex:
            return Response(ex.message_dict, status=status.HTTP_400_BAD_REQUEST)
        runtime.save()
        return Response(RuntimeSerializer(runtime).data)


def parse_vulkan_version(version):
    """Return the major and minor numbers of a Vulkan version like 1.3.290,
    None if it isn't one"""
    try:
        major, minor = version.split(".")[:2]
        return int(major), int(minor)
    except ValueError:
        return None


def get_hardware_support(vulkan_version, gpus):
    """Return the graphics APIs the client can use. The Vulkan version it reports
    is the one its drivers expose: it decides alone. Its GPUs are only looked up
    without one, and many are missing from the hardware database: what can't be
    told is considered supported."""
    if vulkan_version:
        return {
            "vulkan": True,
            "vulkan_1_3": vulkan_version >= MODERN_VULKAN_VERSION,
            "directx_11": True,
            "directx_12": True,
        }
    hw_support = {
        "vulkan": None,
        "vulkan_1_3": None,
        "directx_11": None,
        "directx_12": None,
    }
    # An API is supported as soon as one of the GPUs supports it
    for gpu_info in gpus.values():
        if not gpu_info.get("features"):
            continue
        apis = [feature.split()[0] for feature in gpu_info["features"]]
        versioned_apis = [" ".join(feature.split()[0:2]) for feature in gpu_info["features"]]
        if not hw_support["vulkan"]:
            hw_support["vulkan"] = "Vulkan" in apis
        if not hw_support["vulkan_1_3"]:
            hw_support["vulkan_1_3"] = "Vulkan 1.3" in versioned_apis
        if not hw_support["directx_11"]:
            hw_support["directx_11"] = "Direct3D 11" in versioned_apis
        if not hw_support["directx_12"]:
            hw_support["directx_12"] = hw_support["directx_11"] = "Direct3D 12" in versioned_apis
    return {api: supported is not False for api, supported in hw_support.items()}


class RuntimeVersions(views.APIView):
    def get(self, request):
        response = {
            "client_version": settings.CLIENT_VERSION,
            "gpus": {},
            "apis": {},
            "runtimes": {},
            "runners": {},
        }
        try:
            user_agent = request.META["HTTP_USER_AGENT"]
        except KeyError:
            return Response("Invalid request", status=status.HTTP_403_FORBIDDEN)
        client_version_number = get_client_version_number(user_agent)

        for pci_id in request.GET.get("pci_ids", "").lower().split(","):
            try:
                response["gpus"][pci_id] = get_hardware_features(pci_id)
            except ValueError:
                continue
        vulkan_version = parse_vulkan_version(request.GET.get(VULKAN_VERSION_PARAM, ""))
        hw_support = get_hardware_support(vulkan_version, response["gpus"])
        response["hw_support"] = hw_support
        for runner in Runner.objects.all():
            response["runners"][runner.slug] = [
                {
                    "name": runner.slug,
                    "version": version.version,
                    "url": version.url,
                    "architecture": version.architecture,
                    "runtime": version.runtime,
                }
                for version in runner.runner_versions.filter(default=True).for_client(
                    client_version_number
                )
            ]
        for runtime in Runtime.objects.filter(enabled=True).for_client(client_version_number):
            if (not hw_support["vulkan"] or not hw_support["directx_11"]) and (
                runtime.name.startswith("dxvk") or runtime.name == "vkd3d"
            ):
                continue
            if not hw_support["directx_12"] and runtime.name == "vkd3d":
                continue
            if not hw_support["vulkan_1_3"]:
                if runtime.name == "dxvk" and int(runtime.version.strip("v")[0]) > 1:
                    continue
                if runtime.name == "vkd3d" and runtime.version != "v2.6":
                    continue
            else:
                if runtime.name == "dxvk" and int(runtime.version.strip("v")[0]) == 1:
                    continue
                if runtime.name == "vkd3d" and runtime.version == "v2.6":
                    continue
            response["runtimes"][runtime.name] = {
                "name": runtime.name,
                "created_at": runtime.created_at,
                "architecture": runtime.architecture,
                "url": runtime.url,
                "version": runtime.version,
                "versioned": runtime.versioned,
            }
        return Response(response)


class LibraryListView(generics.ListAPIView):
    """List the shared libraries available to installers. Filter with a comma
    separated list of sonames and an architecture; for a given soname and
    architecture, the most recent build comes first."""

    SONAME_PARAM = "soname"
    ARCHITECTURE_PARAM = "architecture"
    SONAME_SEPARATOR = ","

    serializer_class = LibrarySerializer
    pagination_class = None

    def get_queryset(self):
        queryset = Library.objects.all()
        sonames = self.request.GET.get(self.SONAME_PARAM)
        if sonames:
            queryset = queryset.filter(soname__in=sonames.split(self.SONAME_SEPARATOR))
        architecture = self.request.GET.get(self.ARCHITECTURE_PARAM)
        if architecture:
            queryset = queryset.filter(architecture=architecture)
        return queryset
