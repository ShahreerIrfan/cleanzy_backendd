from io import BytesIO

from django.core.files.base import ContentFile
from PIL import Image, ImageOps, UnidentifiedImageError
from rest_framework.exceptions import ValidationError

MAX_IMAGE_BYTES = 4 * 1024 * 1024


def prepare_cover(file):
    if file.size > MAX_IMAGE_BYTES:
        raise ValidationError("Images must be 4 MB or smaller.")
    try:
        with Image.open(file) as image:
            if image.format not in {"JPEG", "PNG", "WEBP"} or getattr(image, "is_animated", False):
                raise ValidationError("Upload a still JPEG, PNG or WebP image.")
            if image.width * image.height > 16_000_000:
                raise ValidationError("Image must be 16 megapixels or smaller.")
            normalized = ImageOps.exif_transpose(image)
            normalized.thumbnail((2200, 2200))
            output = BytesIO()
            normalized.convert("RGB").save(output, "WEBP", quality=85)
    except (OSError, ValueError, Image.DecompressionBombError, UnidentifiedImageError):
        raise ValidationError("The file could not be read as an image.") from None
    return ContentFile(output.getvalue(), name="cover.webp")
