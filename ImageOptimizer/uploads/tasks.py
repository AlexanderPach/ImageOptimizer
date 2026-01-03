from celery import shared_task
from django.core.files.base import ContentFile
from PIL import Image
import io
import os
import shutil
import subprocess
import tempfile
import logging

from .models import ImageUpload


@shared_task(bind=True, ignore_result=True)
def optimize_image_task(self, image_upload_id):
    try:
        logger = logging.getLogger(__name__)
        logger.info('optimize_image_task started for id=%s', image_upload_id)
        obj = ImageUpload.objects.get(id=image_upload_id)
        obj.status = ImageUpload.StatusChoices.PROCESSING
        obj.save(update_fields=['status'])

        img = Image.open(obj.image_file.path)

        original_path = obj.image_file.path
        original_size = os.path.getsize(original_path)
        logger.info('original image path=%s size=%d', original_path, original_size)

        img_format = img.format or os.path.splitext(original_path)[1].lstrip('.').upper()

        def save_bytesio(pil_img, fmt, **save_opts):
            b = io.BytesIO()
            pil_img.save(b, format=fmt, **save_opts)
            return b

        optimized_io = None

        if img_format in ("JPEG", "JPG"):
            if img.mode in ("RGBA", "P"):
                img = img.convert("RGB")

            for q in (75, 65, 55):
                b = save_bytesio(img, 'JPEG', quality=q, optimize=True, progressive=True)
                if b.getbuffer().nbytes < original_size:
                    optimized_io = b
                    break
            if optimized_io is None:
                optimized_io = b

        elif img_format == "PNG":
            try:
                p = img.convert('P', palette=Image.ADAPTIVE)
                b = save_bytesio(p, 'PNG', optimize=True)
                if b.getbuffer().nbytes < original_size:
                    optimized_io = b
                else:
                    optimized_io = save_bytesio(img, 'PNG', optimize=True)
            except Exception:
                optimized_io = save_bytesio(img, 'PNG', optimize=True)
        else:
            if img.mode in ("RGBA", "P"):
                img = img.convert("RGB")
            optimized_io = save_bytesio(img, 'JPEG', quality=75, optimize=True, progressive=True)

        optimized_io.seek(0)

        optimized_size = optimized_io.getbuffer().nbytes
        logger.info('Pillow optimized size=%d', optimized_size)

        def try_external_optimizer(in_bytes, ext):
            in_fd = None
            out_fd = None
            try:
                in_fd = tempfile.NamedTemporaryFile(delete=False, suffix=f'.{ext}')
                in_fd.write(in_bytes)
                in_fd.flush()
                in_fd.close()

                out_fd = tempfile.NamedTemporaryFile(delete=False, suffix=f'.{ext}')
                out_fd.close()

                # PNG optimizers
                if ext == 'png':
                    if shutil.which('pngquant'):
                        cmd = ['pngquant', '--quality=65-85', '--output', out_fd.name, '--force', in_fd.name]
                    elif shutil.which('optipng'):
                        cmd = ['optipng', '-o2', '-out', out_fd.name, in_fd.name]
                    else:
                        return None
                else:
                    # JPEG optimizers
                    if shutil.which('jpegtran'):
                        cmd = ['jpegtran', '-copy', 'none', '-optimize', '-progressive', '-outfile', out_fd.name, in_fd.name]
                    elif shutil.which('cjpeg'):
                        cmd = ['cjpeg', '-quality', '75', '-outfile', out_fd.name, in_fd.name]
                    else:
                        return None

                try:
                    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    with open(out_fd.name, 'rb') as f:
                        return f.read()
                except Exception as e:
                    logger.debug('external optimizer failed: %s cmd=%s', e, cmd)
                    return None
            except Exception:
                return None
            finally:
                try:
                    if in_fd and os.path.exists(in_fd.name):
                        os.unlink(in_fd.name)
                    if out_fd and os.path.exists(out_fd.name):
                        os.unlink(out_fd.name)
                except Exception:
                    pass

        final_bytes = optimized_io.getvalue()

        ext_lower = 'jpg' if img_format in ("JPEG", "JPG") else img_format.lower()
        ext_for_tool = 'png' if ext_lower == 'png' else 'jpg'

        ext_optimized = try_external_optimizer(final_bytes, ext_for_tool)
        if ext_optimized and len(ext_optimized) < optimized_size and len(ext_optimized) < original_size:
            final_bytes = ext_optimized
            optimized_size = len(final_bytes)

        def docker_optimize(host_path, ext):
            try:
                host_dir = os.path.dirname(os.path.abspath(host_path))
                base = os.path.basename(host_path)
                out_name = f"tmp_opt_out.{ext}"
                container_cmd = None

                if ext == 'png':
                    container_cmd = (
                        f"apt update -qq && apt install -y pngquant >/dev/null 2>&1 && "
                        f"pngquant --quality=65-85 --output {out_name} --force {base}"
                    )
                else:
                    container_cmd = (
                        f"apt update -qq && apt install -y jpegoptim >/dev/null 2>&1 && "
                        f"jpegoptim --max=75 --stdout {base} > {out_name}"
                    )

                docker_cmd = [
                    'docker', 'run', '--rm',
                    '-v', f"{host_dir}:/work",
                    '-w', '/work',
                    'ubuntu:22.04',
                    'bash', '-lc', container_cmd
                ]

                try:
                    subprocess.run(docker_cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    out_path = os.path.join(host_dir, out_name)
                    if os.path.exists(out_path):
                        with open(out_path, 'rb') as f:
                            data = f.read()
                        try:
                            os.unlink(out_path)
                        except Exception:
                            pass
                        logger.info('docker optimizer produced %s (%d bytes)', out_name, len(data))
                        return data
                except Exception as e:
                    logger.debug('docker optimizer failed: %s', e)
                    return None
            except Exception as e:
                logging.getLogger(__name__).debug('docker_optimize failed: %s', e)
            return None

        if shutil.which('docker'):
            docker_bytes = docker_optimize(original_path, ext_for_tool)
                if docker_bytes and len(docker_bytes) < optimized_size and len(docker_bytes) < original_size:
                    logger.info('docker optimized size=%d (better than pillow=%d original=%d)', len(docker_bytes), optimized_size, original_size)
                    final_bytes = docker_bytes
                    optimized_size = len(final_bytes)
                else:
                    if docker_bytes:
                        logger.info('docker optimization did not improve size (docker=%d pillow=%d original=%d)', len(docker_bytes), optimized_size, original_size)

        # Only save optimized file if it's smaller than original
        if optimized_size < original_size:
            ext = 'jpg' if final_bytes[:2] == b'\xff\xd8' else (ext_lower or 'bin')
            filename = f"optimized_{obj.pk}.{ext}"
            obj.optimized_image.save(filename, ContentFile(final_bytes), save=False)
        else:
            with open(original_path, 'rb') as f:
                obj.optimized_image.save(os.path.basename(original_path), ContentFile(f.read()), save=False)
        obj.status = ImageUpload.StatusChoices.COMPLETED
        obj.save(update_fields=['optimized_image', 'status'])
    except ImageUpload.DoesNotExist:
        return
    except Exception:
        try:
            obj.status = ImageUpload.StatusChoices.FAILED
            obj.save(update_fields=['status'])
        except Exception:
            pass
        raise
