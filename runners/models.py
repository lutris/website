# pylint: disable=missing-docstring,too-few-public-methods,no-member
import re

from django.db import models

ARCH_CHOICES = (
    ("i386", "32 bit"),
    ("x86_64", "64 bit"),
    ("armv7", "ARM"),
    ("aarch64", "ARM 64 bit"),
    ("all", "All"),
)


NO_VERSION_LIMIT = 0


class ClientVersionQuerySet(models.QuerySet):
    """Queryset for models delivered to a range of client versions,
    bounded by their min_version and max_version fields."""

    def for_client(self, version_number):
        """Restrict to the items delivered to a client of the given version number.
        Requests that don't come from a Lutris client (version 0) get everything."""
        if not version_number:
            return self
        return self.filter(min_version__lte=version_number).filter(
            models.Q(max_version=NO_VERSION_LIMIT) | models.Q(max_version__gte=version_number)
        )

    def stop_before(self, version_number):
        """Stop delivering the items to clients of the given version number and later.
        Items that are only delivered from that version on are left alone."""
        return (
            self.for_client(version_number)
            .filter(min_version__lt=version_number)
            .update(max_version=version_number - 1)
        )


class Runner(models.Model):
    """Model definition for the runners"""

    name = models.CharField(max_length=127)
    slug = models.SlugField(unique=True)
    website = models.CharField(max_length=127, blank=True)
    icon = models.ImageField(upload_to="runners/icons", blank=True)
    platforms = models.ManyToManyField("platforms.Platform", related_name="runners")

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return str(self.name)

    @staticmethod
    def autocomplete_search_fields():
        return ("name__icontains",)

    @property
    def icon_url(self):
        if self.icon:
            return self.icon.url
        return ""

    @property
    def versions(self):
        return self.get_versions()

    def get_versions(self, client_version_number=0):
        """Return the versions delivered to a client, sorted by version number"""

        def version_key(runner_version):
            version = runner_version.version
            version_match = re.search(r"(\d[\d\.]+\d)", version)
            if not version_match:
                return []
            version_number = version_match.groups()[0]
            prefix = version[0 : version_match.span()[0]]
            suffix = version[version_match.span()[1] :]
            version = [int(p) for p in version_number.split(".")]
            version = version + [0] * (10 - len(version))
            version.append(prefix)
            version.append(suffix)
            return version

        return sorted(self.runner_versions.for_client(client_version_number), key=version_key)


class RunnerRuntime(models.TextChoices):
    """Environments a runner build is made to run in"""

    HOST = "host", "Host system"
    STEAMRT3 = "steamrt3", "Steam Linux Runtime 3 (sniper)"
    STEAMRT4 = "steamrt4", "Steam Linux Runtime 4"


class RunnerVersion(models.Model):
    runner = models.ForeignKey(Runner, related_name="runner_versions", on_delete=models.CASCADE)
    version = models.CharField(max_length=32)
    architecture = models.CharField(max_length=8, choices=ARCH_CHOICES, default="x86_64")
    url = models.URLField(blank=True)
    default = models.BooleanField(default=False)
    runtime = models.CharField(
        max_length=16, choices=RunnerRuntime.choices, default=RunnerRuntime.HOST
    )
    # Restrict versions to clients at or above the given version
    min_version = models.IntegerField(default=NO_VERSION_LIMIT)
    # Restrict versions to clients up to and including the given version
    max_version = models.IntegerField(default=NO_VERSION_LIMIT)

    objects = ClientVersionQuerySet.as_manager()

    class Meta:
        ordering = ("version", "architecture")

    def __str__(self):
        return f"{self.runner.name} {self.version} ({self.architecture})"

    @property
    def full_version(self):
        return f"{self.version}-{self.architecture}"

    def make_default(self):
        """Make this build the default one of its runner for the clients it is
        delivered to. The defaults it replaces remain the defaults of older clients."""
        self.default = True
        self.save()
        other_defaults = self.runner.runner_versions.filter(
            default=True, architecture=self.architecture
        ).exclude(pk=self.pk)
        if self.min_version:
            # A client can't choose between two defaults: older clients keep theirs,
            # which is no longer delivered to the clients that get this one.
            other_defaults.stop_before(self.min_version)
        other_defaults.for_client(self.min_version).update(default=False)


class Runtime(models.Model):
    """Model class for runtime components"""

    name = models.CharField(max_length=32)
    created_at = models.DateTimeField(auto_now=True)
    architecture = models.CharField(max_length=8, choices=ARCH_CHOICES, default="all")
    url = models.URLField(blank=True)
    enabled = models.BooleanField(default=True)
    version = models.CharField(max_length=32, default="", blank=True)
    versioned = models.BooleanField(default=False)  # Store each version in its own folder
    # Restrict runtimes to clients at or above the given version
    min_version = models.IntegerField(default=NO_VERSION_LIMIT)
    # Restrict runtimes to clients up to and including the given version
    max_version = models.IntegerField(default=NO_VERSION_LIMIT)

    objects = ClientVersionQuerySet.as_manager()

    class Meta:
        ordering = ("-created_at",)

    def __str__(self):
        return f"{self.name} runtime (uploaded on {self.created_at})"


class RuntimeComponent(models.Model):
    """Individual file from a runtime"""

    runtime = models.ForeignKey(Runtime, related_name="components", on_delete=models.CASCADE)
    filename = models.CharField(max_length=512)
    url = models.URLField()
    modified_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("filename",)

    def __str__(self):
        return str(self.filename)


class Library(models.Model):
    """Shared library that installers can request for a game"""

    soname = models.CharField(max_length=128)
    version = models.CharField(max_length=64)
    architecture = models.CharField(max_length=8, choices=ARCH_CHOICES)
    url = models.URLField()
    sha256 = models.CharField(max_length=64)
    # Distribution package the file was extracted from
    source_distribution = models.CharField(max_length=64, blank=True)
    source_package = models.CharField(max_length=128, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("soname", "architecture", "-created_at")
        verbose_name_plural = "libraries"
        constraints = [
            models.UniqueConstraint(
                fields=("soname", "version", "architecture"), name="unique_library_build"
            )
        ]

    def __str__(self):
        return f"{self.soname} {self.version} ({self.architecture})"
