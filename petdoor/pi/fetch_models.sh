#!/bin/sh
# Downloads the two models and checks them. Usage: sh fetch_models.sh [dir]
set -eu
DIR=${1:-/opt/petdoor/models}
mkdir -p "$DIR"
get() {  # url file sha256
  curl -fsSL -o "$DIR/$2.part" "$1"
  echo "$3  $DIR/$2.part" | sha256sum -c - >/dev/null || { echo "checksum mismatch: $2" >&2; rm -f "$DIR/$2.part"; exit 1; }
  mv "$DIR/$2.part" "$DIR/$2"
  echo "ok $2"
}
# EfficientDet-Lite0 (COCO) with box decoding, from the TensorFlow Lite Raspberry Pi example
get https://storage.googleapis.com/download.tensorflow.org/models/tflite/task_library/object_detection/rpi/lite-model_efficientdet_lite0_detection_metadata_1.tflite \
    efficientdet_lite0.tflite 2e04c53bfeac0ac2a30c057c7e2a777594ce39baaac35a92f74fb1e8c4fc4e0b
# MediaPipe image embedder, MobileNetV3-small, version 1
get https://storage.googleapis.com/mediapipe-models/image_embedder/mobilenet_v3_small/float32/1/mobilenet_v3_small.tflite \
    mobilenet_v3_small.tflite bbbb4c51a55a53905af1daec995ca1aae355046f8839bb8c9f5ce9271394bc40
