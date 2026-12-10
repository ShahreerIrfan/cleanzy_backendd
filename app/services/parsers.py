import json
from collections import UserDict

from rest_framework.exceptions import ParseError
from rest_framework.parsers import DataAndFiles, MultiPartParser

from app.accounts.security import MAX_JSON_BYTES, PayloadTooLarge


class ServiceMultipartParser(MultiPartParser):
    def parse(self, stream, media_type=None, parser_context=None):
        parsed = super().parse(stream, media_type, parser_context)
        payloads = parsed.data.getlist("payload")
        image = parsed.files.getlist("image")
        if set(parsed.data) != {"payload"} or set(parsed.files) - {"image"} or len(payloads) != 1 or len(image) > 1:
            raise ParseError("Send one payload and at most one image.")
        if len(payloads[0].encode("utf-8")) > MAX_JSON_BYTES:
            raise PayloadTooLarge()
        try:
            payload = json.loads(payloads[0])
        except ValueError:
            raise ParseError("Invalid JSON payload.") from None
        if not isinstance(payload, dict) or "image" in payload:
            raise ParseError("Invalid service payload.")
        return DataAndFiles(UserDict(payload), parsed.files)
