import os
from django.core.management.base import BaseCommand
from django.core.files import File

from uploads.models import ImageUpload


class Command(BaseCommand):
    help = 'Create a test ImageUpload from a local file (usage: python manage.py test_upload <path>)'

    def add_arguments(self, parser):
        parser.add_argument('filepath', type=str, help='Path to the local image file')

    def handle(self, *args, **options):
        fp = options['filepath']
        if not os.path.exists(fp):
            self.stderr.write(f'File not found: {fp}')
            return

        with open(fp, 'rb') as f:
            obj = ImageUpload.objects.create(image_file=File(f, name=os.path.basename(fp)))

        self.stdout.write(f'Created ImageUpload id={obj.id} status={obj.status}')
