from django.contrib import admin

from . import forms, models


class RunnerVersionInline(admin.TabularInline):
    model = models.RunnerVersion


class RunnerAdmin(admin.ModelAdmin):
    list_display = ("name", "slug", "website")
    form = forms.RunnerForm
    inlines = [RunnerVersionInline]


class RuntimeComponentAdmin(admin.StackedInline):
    model = models.RuntimeComponent
    extra = 0


class RuntimeAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "architecture",
        "enabled",
        "versioned",
        "version",
        "min_version",
        "max_version",
        "created_at",
    )
    model = models.Runtime

    inlines = [
        RuntimeComponentAdmin,
    ]


class LibraryAdmin(admin.ModelAdmin):
    list_display = (
        "soname",
        "version",
        "architecture",
        "source_distribution",
        "source_package",
        "created_at",
    )
    list_filter = ("architecture", "source_distribution")
    search_fields = ("soname", "source_package")


admin.site.register(models.Runner, RunnerAdmin)
admin.site.register(models.Runtime, RuntimeAdmin)
admin.site.register(models.Library, LibraryAdmin)
