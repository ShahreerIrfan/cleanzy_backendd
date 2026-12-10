import json
from collections import UserDict

from rest_framework.exceptions import ParseError
from rest_framework.parsers import DataAndFiles, MultiPartParser

from app.accounts.security import MAX_JSON_BYTES, PayloadTooLarge

from .images import MAX_IMAGE_BYTES
from .models import MAX_GALLERY_IMAGES


class ServiceMultipartParser(MultiPartParser):
    def parse(self, stream, media_type=None, parser_context=None):
        parsed = super().parse(stream, media_type, parser_context)
        payloads = parsed.data.getlist("payload")
        image = parsed.files.getlist("image")
        gallery = parsed.files.getlist("gallery")
        if set(parsed.data) != {"payload"} or set(parsed.files) - {"image", "gallery"} or len(payloads) != 1 or len(image) > 1:
            raise ParseError("Send one service payload with optional image files.")
        if len(gallery) > MAX_GALLERY_IMAGES:
            raise ParseError("Upload at most six gallery images.")
        if sum(file.size for file in [*image, *gallery]) > MAX_IMAGE_BYTES:
            raise PayloadTooLarge()
        if len(payloads[0].encode("utf-8")) > MAX_JSON_BYTES:
            raise PayloadTooLarge()
        try:
            payload = json.loads(payloads[0])
        except ValueError:
            raise ParseError("Invalid JSON payload.") from None
        if not isinstance(payload, dict) or {"image", "gallery", "gallery_uploads"} & payload.keys():
            raise ParseError("Invalid service payload.")
        if gallery:
            payload["gallery_uploads"] = gallery
        return DataAndFiles(UserDict(payload), parsed.files)
