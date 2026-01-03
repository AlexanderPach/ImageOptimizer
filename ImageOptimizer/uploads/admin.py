from django.contrib import admin
from .models import ImageUpload
from django.utils.html import format_html

# Register your models here.
@admin.register(ImageUpload)
class ImageUploadAdmin(admin.ModelAdmin):
    list_display = ("id", "status", "preview")

    def preview(self, obj):
        if obj.image_file:
            return format_html(
                '<img src="{}" style="height: 80px;" />',
                obj.image_file.url
            )
        return "No image"
