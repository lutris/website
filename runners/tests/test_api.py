import json
import os
from urllib.parse import urlencode

from django.test import TestCase
from django.urls import reverse

from common.util import create_admin
from hardware.models import Device, Feature, Generation, Vendor
from runners import models
from runners.views import ClientTooOld, get_client_version_number


class TestApi(TestCase):
    def setUp(self):
        self.admin = create_admin()
        self.runner = models.Runner(name="Wine", slug="wine")
        self.runner.save()
        self.runner_url = reverse("runner_detail", kwargs={"slug": "wine"})
        self.runner_upload_url = reverse("runner_upload", kwargs={"slug": "wine"})

        self.runner_version_data = {"version": "1.7.48", "architecture": "i386"}
        self.test_file_path = "/tmp/lutris-runner.dummy"
        with open(self.test_file_path, "w") as test_file:
            test_file.write("dummy file for lutris tests")

    def tearDown(self):
        if os.path.exists(self.test_file_path):
            os.remove(self.test_file_path)

    def test_can_get_runner_details(self):
        response = self.client.get(self.runner_url)
        response = json.loads(response.content.decode())
        self.assertEqual(response["name"], "Wine")

    def test_anomymous_user_cant_upload_runners(self):
        response = self.client.put(
            self.runner_upload_url, json.dumps(self.runner_version_data), format="multipart"
        )
        self.assertEqual(response.status_code, 401)

    def test_can_upload_a_new_version(self):
        authenticated = self.client.login(username="admin", password="admin")
        self.assertTrue(authenticated)
        with open(self.test_file_path, "r") as fp:
            self.runner_version_data["file"] = fp
            response = self.client.post(
                self.runner_upload_url,
                self.runner_version_data,
                format="multipart",
            )
        self.assertEqual(response.status_code, 201)
        response_data = json.loads(response.content.decode())
        self.assertIn("lutris-runner.dummy", response_data["versions"][0]["url"])
        self.assertEqual(response_data["versions"][0]["runtime"], models.RunnerRuntime.HOST)

    def upload_build(self, **fields):
        self.assertTrue(self.client.login(username="admin", password="admin"))
        data = {**self.runner_version_data, "url": "https://example.com/wine.tar.xz", **fields}
        return self.client.post(self.runner_upload_url, data, format="multipart")

    def test_can_upload_a_build_for_a_runtime(self):
        response = self.upload_build(runtime="steamrt4", min_client_version="0.5.24")
        self.assertEqual(response.status_code, 201)
        version = models.RunnerVersion.objects.get(runner=self.runner)
        self.assertEqual(version.runtime, models.RunnerRuntime.STEAMRT4)
        self.assertEqual(version.min_version, 5024000)
        self.assertFalse(version.default)

    def test_unknown_runtimes_are_rejected(self):
        response = self.upload_build(runtime="scout")
        self.assertEqual(response.status_code, 400)
        self.assertFalse(models.RunnerVersion.objects.exists())

    def test_invalid_client_versions_are_rejected(self):
        response = self.upload_build(min_client_version="next")
        self.assertEqual(response.status_code, 400)
        self.assertFalse(models.RunnerVersion.objects.exists())

    def get_builds(self, user_agent):
        response = self.client.get(self.runner_url, HTTP_USER_AGENT=user_agent)
        return sorted(
            (version["version"], version["architecture"], version["runtime"])
            for version in response.json()["versions"]
        )

    def test_a_build_for_newer_clients_replaces_the_older_build_of_the_version(self):
        version = self.runner_version_data["version"]
        host = models.RunnerRuntime.HOST.value
        for other_version, architecture in (
            (version, "i386"),
            ("1.6", "i386"),
            (version, "x86_64"),
        ):
            models.RunnerVersion.objects.create(
                runner=self.runner, version=other_version, architecture=architecture
            )
        response = self.upload_build(runtime="steamrt4", min_client_version="0.6.0")
        self.assertEqual(response.status_code, 201)
        other_builds = [("1.6", "i386", host), (version, "x86_64", host)]
        self.assertEqual(
            self.get_builds("Lutris 0.6.0"),
            sorted([*other_builds, (version, "i386", models.RunnerRuntime.STEAMRT4.value)]),
        )
        self.assertEqual(
            self.get_builds("Lutris 0.5.23"), sorted([*other_builds, (version, "i386", host)])
        )

    def test_builds_for_every_client_leave_the_other_builds_alone(self):
        models.RunnerVersion.objects.create(runner=self.runner, **self.runner_version_data)
        self.assertEqual(self.upload_build().status_code, 201)
        self.assertFalse(
            models.RunnerVersion.objects.exclude(max_version=models.NO_VERSION_LIMIT).exists()
        )


class TestRunnerDefaultApi(TestCase):
    ARCHITECTURE = "x86_64"
    OLD_CLIENT = "Lutris 0.5.23"
    NEW_CLIENT = "Lutris 0.6.0"
    NEW_CLIENT_VERSION = 6000000

    def setUp(self):
        create_admin()
        self.runner = models.Runner.objects.create(name="MAME", slug="mame")
        self.default_url = reverse("runner_default", kwargs={"slug": "mame"})
        self.old_default = self.create_build("0.258", default=True)
        self.new_build = self.create_build(
            "0.289", runtime=models.RunnerRuntime.STEAMRT4, min_version=self.NEW_CLIENT_VERSION
        )

    def create_build(self, version, **fields):
        return models.RunnerVersion.objects.create(
            runner=self.runner,
            version=version,
            **{"architecture": self.ARCHITECTURE, "url": "https://example.com/mame", **fields},
        )

    def make_default(self, build, **fields):
        self.assertTrue(self.client.login(username="admin", password="admin"))
        data = {
            "version": build.version,
            "architecture": build.architecture,
            "runtime": build.runtime,
            **fields,
        }
        return self.client.post(self.default_url, data, format="multipart")

    def get_defaults(self, user_agent):
        response = self.client.get(reverse("runtime_versions"), HTTP_USER_AGENT=user_agent)
        return sorted(
            (version["version"], version["architecture"], version["runtime"])
            for version in response.json()["runners"]["mame"]
        )

    def test_anonymous_users_cant_change_the_default(self):
        data = {"version": self.new_build.version, "architecture": self.ARCHITECTURE}
        response = self.client.post(self.default_url, data, format="multipart")
        self.assertEqual(response.status_code, 401)
        self.new_build.refresh_from_db()
        self.assertFalse(self.new_build.default)

    def test_older_clients_keep_their_default(self):
        other_architecture = self.create_build("0.258", architecture="i386", default=True)
        response = self.make_default(self.new_build)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["default"])
        host = models.RunnerRuntime.HOST.value
        i386_default = (other_architecture.version, "i386", host)
        self.assertEqual(
            self.get_defaults(self.NEW_CLIENT),
            sorted(
                [i386_default, ("0.289", self.ARCHITECTURE, models.RunnerRuntime.STEAMRT4.value)]
            ),
        )
        self.assertEqual(
            self.get_defaults(self.OLD_CLIENT),
            sorted([i386_default, ("0.258", self.ARCHITECTURE, host)]),
        )

    def test_the_previous_default_of_the_same_clients_is_no_longer_one(self):
        previous = self.create_build(
            "0.280",
            runtime=models.RunnerRuntime.STEAMRT4,
            min_version=self.NEW_CLIENT_VERSION,
            default=True,
        )
        self.assertEqual(self.make_default(self.new_build).status_code, 200)
        previous.refresh_from_db()
        self.assertFalse(previous.default)
        self.assertEqual(previous.max_version, models.NO_VERSION_LIMIT)
        self.assertEqual(
            self.get_defaults(self.NEW_CLIENT),
            [("0.289", self.ARCHITECTURE, models.RunnerRuntime.STEAMRT4.value)],
        )

    def test_a_default_for_every_client_replaces_the_other_one(self):
        build = self.create_build("0.260")
        self.assertEqual(self.make_default(build).status_code, 200)
        self.old_default.refresh_from_db()
        self.assertFalse(self.old_default.default)
        self.assertEqual(self.old_default.max_version, models.NO_VERSION_LIMIT)

    def test_the_build_of_another_runtime_is_not_found(self):
        response = self.make_default(self.new_build, runtime=models.RunnerRuntime.HOST.value)
        self.assertEqual(response.status_code, 404)
        self.new_build.refresh_from_db()
        self.assertFalse(self.new_build.default)

    def test_version_and_architecture_are_required(self):
        self.assertTrue(self.client.login(username="admin", password="admin"))
        response = self.client.post(self.default_url, {}, format="multipart")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(sorted(response.json()), ["architecture", "version"])


class TestRuntimeApi(TestCase):
    def setUp(self):
        models.Runtime.objects.create(name="dxvk", version="v1.10.3")
        self.latest_dxvk = models.Runtime.objects.create(name="dxvk", version="v2.7")

    def test_runtime_detail_with_duplicate_names_returns_latest(self):
        response = self.client.get(reverse("runtime_detail", kwargs={"name": "dxvk"}))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["id"], self.latest_dxvk.id)

    def test_unknown_runtime_detail_returns_404(self):
        response = self.client.get(reverse("runtime_detail", kwargs={"name": "nope"}))
        self.assertEqual(response.status_code, 404)

    def test_runtime_list_exposes_versions(self):
        response = self.client.get(reverse("runtime_list"), HTTP_USER_AGENT="lutris-buildbot")
        runtimes = {runtime["id"]: runtime for runtime in response.json()}
        self.assertEqual(runtimes[self.latest_dxvk.id]["version"], "v2.7")
        self.assertFalse(runtimes[self.latest_dxvk.id]["versioned"])


class TestRuntimeUpdateApi(TestCase):
    NEW_URL = "https://example.com/dxvk-v3.0.tar.xz"

    def setUp(self):
        create_admin()
        self.legacy_dxvk = models.Runtime.objects.create(name="dxvk", version="v1.10.3")
        self.dxvk = models.Runtime.objects.create(
            name="dxvk", version="v2.7", versioned=True, url="https://example.com/dxvk-v2.7.tar.xz"
        )
        self.update_url = reverse("runtime_update", kwargs={"pk": self.dxvk.id})

    def update(self, data, url=None):
        self.assertTrue(self.client.login(username="admin", password="admin"))
        return self.client.patch(
            url or self.update_url,
            urlencode(data),
            content_type="application/x-www-form-urlencoded",
        )

    def test_anonymous_users_cant_update_runtimes(self):
        response = self.client.patch(
            self.update_url,
            urlencode({"url": self.NEW_URL}),
            content_type="application/x-www-form-urlencoded",
        )
        self.assertIn(response.status_code, (401, 403))
        self.dxvk.refresh_from_db()
        self.assertEqual(self.dxvk.version, "v2.7")

    def test_can_point_a_runtime_at_a_new_version(self):
        created_at = self.dxvk.created_at
        response = self.update({"url": self.NEW_URL, "version": "v3.0"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["version"], "v3.0")
        self.dxvk.refresh_from_db()
        self.assertEqual(self.dxvk.url, self.NEW_URL)
        self.assertEqual(self.dxvk.version, "v3.0")
        self.assertTrue(self.dxvk.versioned)
        # Clients compare this date with their copy of runtimes that aren't versioned
        self.assertGreater(self.dxvk.created_at, created_at)

    def test_other_runtimes_of_the_same_name_are_left_alone(self):
        self.update({"url": self.NEW_URL, "version": "v3.0"})
        self.legacy_dxvk.refresh_from_db()
        self.assertEqual(self.legacy_dxvk.version, "v1.10.3")

    def test_version_is_kept_when_not_given(self):
        response = self.update({"url": self.NEW_URL})
        self.assertEqual(response.status_code, 200)
        self.dxvk.refresh_from_db()
        self.assertEqual(self.dxvk.version, "v2.7")

    def test_url_is_required(self):
        response = self.update({"version": "v3.0"})
        self.assertEqual(response.status_code, 400)
        self.dxvk.refresh_from_db()
        self.assertEqual(self.dxvk.version, "v2.7")

    def test_invalid_urls_are_rejected(self):
        response = self.update({"url": "not a url", "version": "v3.0"})
        self.assertEqual(response.status_code, 400)
        self.dxvk.refresh_from_db()
        self.assertEqual(self.dxvk.version, "v2.7")

    def test_unknown_runtime_returns_404(self):
        response = self.update(
            {"url": self.NEW_URL}, url=reverse("runtime_update", kwargs={"pk": self.dxvk.id + 100})
        )
        self.assertEqual(response.status_code, 404)


class TestRuntimeClientVersionLimits(TestCase):
    OLD_CLIENT = "Lutris 0.5.22"
    CUTOFF_CLIENT = "Lutris 0.5.23"
    NEW_CLIENT = "Lutris 0.5.24"

    def setUp(self):
        cutoff = get_client_version_number(self.CUTOFF_CLIENT)
        models.Runtime.objects.create(name="unlimited")
        models.Runtime.objects.create(name="legacy", max_version=cutoff)
        models.Runtime.objects.create(name="modern", min_version=cutoff)

    def get_listed_names(self, user_agent):
        response = self.client.get(reverse("runtime_list"), HTTP_USER_AGENT=user_agent)
        self.assertEqual(response.status_code, 200)
        return {runtime["name"] for runtime in response.json()}

    def get_version_names(self, user_agent):
        response = self.client.get(reverse("runtime_versions"), HTTP_USER_AGENT=user_agent)
        self.assertEqual(response.status_code, 200)
        return set(response.json()["runtimes"])

    def test_old_clients_keep_legacy_runtimes(self):
        expected = {"unlimited", "legacy"}
        self.assertEqual(self.get_listed_names(self.OLD_CLIENT), expected)
        self.assertEqual(self.get_version_names(self.OLD_CLIENT), expected)

    def test_limits_are_inclusive(self):
        expected = {"unlimited", "legacy", "modern"}
        self.assertEqual(self.get_listed_names(self.CUTOFF_CLIENT), expected)
        self.assertEqual(self.get_version_names(self.CUTOFF_CLIENT), expected)

    def test_new_clients_dont_get_legacy_runtimes(self):
        expected = {"unlimited", "modern"}
        self.assertEqual(self.get_listed_names(self.NEW_CLIENT), expected)
        self.assertEqual(self.get_version_names(self.NEW_CLIENT), expected)

    def test_other_user_agents_get_everything(self):
        expected = {"unlimited", "legacy", "modern"}
        self.assertEqual(self.get_listed_names("curl/8.9.1"), expected)
        self.assertEqual(self.get_version_names("curl/8.9.1"), expected)


class TestRuntimeHardwareSupport(TestCase):
    """Old GPUs get the last DXVK and VKD3D that run without Vulkan 1.3"""

    USER_AGENT = "Lutris 0.5.23"
    LEGACY_VERSIONS = {"dxvk": "v1.10.3", "vkd3d": "v2.6"}
    MODERN_VERSIONS = {"dxvk": "v3.2.1", "vkd3d": "v3.2"}
    LEGACY_GPU = "10de:1180 10de:0969"
    MODERN_GPU = "1002:744c 1002:0e3b"
    UNKNOWN_GPU = "8086:0412 8086:0412"

    def setUp(self):
        for versions in (self.LEGACY_VERSIONS, self.MODERN_VERSIONS):
            for name, version in versions.items():
                models.Runtime.objects.create(name=name, version=version, versioned=True)
        self.create_gpu(self.LEGACY_GPU, ("Vulkan 1.2", "Direct3D 12"))
        self.create_gpu(self.MODERN_GPU, ("Vulkan 1.3", "Direct3D 11", "Direct3D 12"))

    @staticmethod
    def create_gpu(pci_id, features):
        vendor_id, device_id = pci_id.split()[0].split(":")
        vendor = Vendor.objects.create(vendor_id=vendor_id, name=vendor_id)
        generation = Generation.objects.create(vendor=vendor, name=device_id, year=2012)
        for feature in features:
            name, version = feature.rsplit(maxsplit=1)
            generation.features.add(Feature.objects.create(name=name, version=version))
        Device.objects.create(vendor=vendor, device_id=device_id, generation=generation)

    def get_versions(self, **params):
        response = self.client.get(
            reverse("runtime_versions"), params, HTTP_USER_AGENT=self.USER_AGENT
        )
        self.assertEqual(response.status_code, 200)
        return {name: runtime["version"] for name, runtime in response.json()["runtimes"].items()}

    def test_vulkan_1_3_gets_the_modern_versions(self):
        self.assertEqual(self.get_versions(vulkan_version="1.3.290"), self.MODERN_VERSIONS)
        self.assertEqual(self.get_versions(vulkan_version="1.4.0"), self.MODERN_VERSIONS)

    def test_older_vulkan_gets_the_legacy_versions(self):
        self.assertEqual(self.get_versions(vulkan_version="1.2.175"), self.LEGACY_VERSIONS)

    def test_vulkan_version_prevails_over_pci_ids(self):
        self.assertEqual(
            self.get_versions(vulkan_version="1.3.290", pci_ids=self.LEGACY_GPU),
            self.MODERN_VERSIONS,
        )
        self.assertEqual(
            self.get_versions(vulkan_version="1.2.175", pci_ids=self.MODERN_GPU),
            self.LEGACY_VERSIONS,
        )

    def test_pci_ids_decide_without_a_vulkan_version(self):
        self.assertEqual(self.get_versions(pci_ids=self.LEGACY_GPU), self.LEGACY_VERSIONS)
        self.assertEqual(self.get_versions(pci_ids=self.MODERN_GPU), self.MODERN_VERSIONS)
        self.assertEqual(
            self.get_versions(vulkan_version="unknown", pci_ids=self.LEGACY_GPU),
            self.LEGACY_VERSIONS,
        )

    def test_one_capable_gpu_is_enough(self):
        pci_ids = ",".join((self.LEGACY_GPU, self.MODERN_GPU))
        self.assertEqual(self.get_versions(pci_ids=pci_ids), self.MODERN_VERSIONS)

    def test_unknown_hardware_gets_the_modern_versions(self):
        self.assertEqual(self.get_versions(), self.MODERN_VERSIONS)
        self.assertEqual(self.get_versions(pci_ids=self.UNKNOWN_GPU), self.MODERN_VERSIONS)


class TestRunnerVersionClientVersionLimits(TestCase):
    OLD_CLIENT = "Lutris 0.5.22"
    CUTOFF_CLIENT = "Lutris 0.5.23"
    NEW_CLIENT = "Lutris 0.5.24"
    LEGACY_BUILD = "1.0"
    MODERN_BUILD = "2.0"

    def setUp(self):
        cutoff = get_client_version_number(self.CUTOFF_CLIENT)
        after_cutoff = get_client_version_number(self.NEW_CLIENT)
        runner = models.Runner.objects.create(name="Dolphin", slug="dolphin")
        models.RunnerVersion.objects.create(
            runner=runner, version=self.LEGACY_BUILD, default=True, max_version=cutoff
        )
        models.RunnerVersion.objects.create(
            runner=runner, version=self.MODERN_BUILD, default=True, min_version=after_cutoff
        )

    def get_default_versions(self, user_agent):
        response = self.client.get(reverse("runtime_versions"), HTTP_USER_AGENT=user_agent)
        self.assertEqual(response.status_code, 200)
        return [version["version"] for version in response.json()["runners"]["dolphin"]]

    def get_detail_versions(self, user_agent):
        response = self.client.get(
            reverse("runner_detail", kwargs={"slug": "dolphin"}), HTTP_USER_AGENT=user_agent
        )
        self.assertEqual(response.status_code, 200)
        return [version["version"] for version in response.json()["versions"]]

    def get_listed_versions(self, user_agent):
        response = self.client.get(reverse("runner_list"), HTTP_USER_AGENT=user_agent)
        self.assertEqual(response.status_code, 200)
        (runner,) = response.json()["results"]
        return [version["version"] for version in runner["versions"]]

    def test_old_clients_keep_legacy_builds(self):
        for user_agent in (self.OLD_CLIENT, self.CUTOFF_CLIENT):
            self.assertEqual(self.get_default_versions(user_agent), [self.LEGACY_BUILD])
            self.assertEqual(self.get_detail_versions(user_agent), [self.LEGACY_BUILD])
            self.assertEqual(self.get_listed_versions(user_agent), [self.LEGACY_BUILD])

    def test_new_clients_only_get_modern_builds(self):
        self.assertEqual(self.get_default_versions(self.NEW_CLIENT), [self.MODERN_BUILD])
        self.assertEqual(self.get_detail_versions(self.NEW_CLIENT), [self.MODERN_BUILD])
        self.assertEqual(self.get_listed_versions(self.NEW_CLIENT), [self.MODERN_BUILD])

    def test_other_user_agents_get_everything(self):
        everything = [self.LEGACY_BUILD, self.MODERN_BUILD]
        self.assertEqual(self.get_detail_versions("curl/8.9.1"), everything)
        self.assertEqual(self.get_detail_versions(""), everything)


class TestRunnerVersionRuntime(TestCase):
    USER_AGENT = "Lutris 0.5.24"

    def setUp(self):
        self.runner = models.Runner.objects.create(name="Dolphin", slug="dolphin")

    def get_default_version(self):
        response = self.client.get(reverse("runtime_versions"), HTTP_USER_AGENT=self.USER_AGENT)
        (version,) = response.json()["runners"]["dolphin"]
        return version

    def test_builds_run_on_the_host_unless_stated_otherwise(self):
        models.RunnerVersion.objects.create(runner=self.runner, version="1.0", default=True)
        self.assertEqual(self.get_default_version()["runtime"], models.RunnerRuntime.HOST)

    def test_build_runtime_is_exposed(self):
        models.RunnerVersion.objects.create(
            runner=self.runner,
            version="2.0",
            default=True,
            runtime=models.RunnerRuntime.STEAMRT4,
        )
        self.assertEqual(self.get_default_version()["runtime"], models.RunnerRuntime.STEAMRT4)
        response = self.client.get(reverse("runner_detail", kwargs={"slug": "dolphin"}))
        (version,) = response.json()["versions"]
        self.assertEqual(version["runtime"], models.RunnerRuntime.STEAMRT4)


class TestLibraryApi(TestCase):
    PNG = "libpng12.so.0"
    GCRYPT = "libgcrypt.so.11"
    OLD_PNG_VERSION = "1.2.50"
    NEW_PNG_VERSION = "1.2.54"

    def setUp(self):
        for soname, version, architecture in (
            (self.PNG, self.OLD_PNG_VERSION, "i386"),
            (self.PNG, self.NEW_PNG_VERSION, "i386"),
            (self.PNG, self.NEW_PNG_VERSION, "x86_64"),
            (self.GCRYPT, "1.5.3", "i386"),
        ):
            models.Library.objects.create(
                soname=soname,
                version=version,
                architecture=architecture,
                url=f"https://example.com/{architecture}/{version}/{soname}",
                sha256="0" * 64,
            )

    def get_libraries(self, **params):
        response = self.client.get(reverse("library_list"), params)
        self.assertEqual(response.status_code, 200)
        return response.json()

    def test_lists_all_libraries(self):
        self.assertEqual(len(self.get_libraries()), 4)

    def test_filters_by_sonames_and_architecture(self):
        libraries = self.get_libraries(soname=f"{self.PNG},{self.GCRYPT}", architecture="i386")
        self.assertEqual({lib["architecture"] for lib in libraries}, {"i386"})
        self.assertEqual([lib["soname"] for lib in libraries], [self.GCRYPT, self.PNG, self.PNG])

    def test_most_recent_build_comes_first(self):
        libraries = self.get_libraries(soname=self.PNG, architecture="i386")
        self.assertEqual(
            [lib["version"] for lib in libraries], [self.NEW_PNG_VERSION, self.OLD_PNG_VERSION]
        )

    def test_unknown_soname_returns_nothing(self):
        self.assertEqual(self.get_libraries(soname="libnope.so.1"), [])


class TestClientVersion(TestCase):
    def test_client_user_agent(self):
        self.assertEqual(get_client_version_number("Lutris 0.5.22"), 5022000)

    def test_slash_separated_user_agent(self):
        self.assertEqual(get_client_version_number("Lutris/0.5.22"), 5022000)

    def test_other_user_agents_have_no_version(self):
        self.assertEqual(get_client_version_number("curl/8.9.1"), 0)

    def test_lutris_user_agent_without_version_is_too_old(self):
        with self.assertRaises(ClientTooOld):
            get_client_version_number("Lutris")

    def test_runtime_versions_accepts_slash_separated_user_agent(self):
        response = self.client.get(reverse("runtime_versions"), HTTP_USER_AGENT="Lutris/0.5.22")
        self.assertEqual(response.status_code, 200)
