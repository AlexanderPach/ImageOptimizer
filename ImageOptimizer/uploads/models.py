from django.db import models
from PIL import Image
from django.db.models.signals import post_save
from django.dispatch import receiver

class ImageUpload(models.Model):

    class StatusChoices(models.TextChoices):
        PENDING = 'pending', 'Pending'
        PROCESSING = 'processing', 'Processing'
        COMPLETED = 'completed', 'Completed'
        FAILED = 'failed', 'Failed'

    status = models.CharField(
        max_length=20,
        choices=StatusChoices,
        default='pending')    

    image_file = models.ImageField(
        upload_to='uploads/')
    
    optimized_image = models.ImageField(
        upload_to='optimized/',
        null=True,
        blank=True)
    
    def __str__(self):
        return f"ImageUpload(id={self.id}, status={self.status})"


@receiver(post_save, sender=ImageUpload)
def enqueue_optimize_on_create(sender, instance, created, **kwargs):
    if created and instance.image_file:
        from .tasks import optimize_image_task
        try:
            optimize_image_task.delay(instance.id)
        except Exception:
            pass