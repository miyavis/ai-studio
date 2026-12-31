"""Pika timeline reference entries shared by the formal dialogue route."""


def _pika_ref_item(image_name: str, index: int = 0) -> dict:
  return {
      "index": index, "imageFile": image_name, "fileName": "",
      "type": "input", "subfolder": "",
  }


def _pika_audio_item(audio_name: str, index: int = 0) -> dict:
  return {
      "index": index, "audioFile": audio_name, "fileName": "",
      "type": "input", "subfolder": "",
  }
