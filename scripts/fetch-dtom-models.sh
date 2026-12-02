#!/usr/bin/env bash
# Fetch the MediaPipe files the dtom demo needs, pinned by version and SHA-256, into <dest>
# (default apps/dtom/vendor/mediapipe, gitignored). pages.yml runs this at build time so the
# GitHub Pages site serves the library, wasm and models itself: no third-party CDN at runtime.
# The fetch happens on the GitHub runner, never in a visitor's browser. ~36 MB.
set -euo pipefail
DEST="${1:-apps/dtom/vendor/mediapipe}"
V=0.10.14   # must equal VERSION in apps/dtom/index.html
CDN="https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@$V"
GCS="https://storage.googleapis.com/mediapipe-models"
# sha256  path-under-DEST  source-url
FILES="
e77f281f9619150d937023c355bae170e9120e3b9e43f1e23a2a7bee07197669 vision_bundle.mjs $CDN/vision_bundle.mjs
9440cf0cc0cea21800e31581ec32aeedcc5fbf9df4509796bbc7d3f99e52ab9c wasm/vision_wasm_internal.js $CDN/wasm/vision_wasm_internal.js
f82a8e6c05e08a44cc9f9e7ec5f845935bcbb1b1500ebe8c2f4812fb4e2917dc wasm/vision_wasm_internal.wasm $CDN/wasm/vision_wasm_internal.wasm
abe9b6fbeaf86fcb53a5edce3926c82ccb0619e18fed4d9d9ce561ee7f55e054 wasm/vision_wasm_nosimd_internal.js $CDN/wasm/vision_wasm_nosimd_internal.js
38b61feab2fd7934e05cbe9f68baa308978a5e3b7f85c1913bb8ae89b8ef8b97 wasm/vision_wasm_nosimd_internal.wasm $CDN/wasm/vision_wasm_nosimd_internal.wasm
59929e1d1ee95287735ddd833b19cf4ac46d29bc7afddbbf6753c459690d574a models/pose_landmarker_lite.task $GCS/pose_landmarker/pose_landmarker_lite/float16/1/pose_landmarker_lite.task
64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff models/face_landmarker.task $GCS/face_landmarker/face_landmarker/float16/1/face_landmarker.task
4b59100025bea1235a84c1038879a6cccc9f6c49f5e41144e91e74d99e780993 models/efficientdet_lite0.tflite $GCS/object_detector/efficientdet_lite0/float16/1/efficientdet_lite0.tflite
"
echo "$FILES" | while read -r sum rel url; do
  [ -n "$sum" ] || continue
  out="$DEST/$rel"
  if [ -f "$out" ] && echo "$sum  $out" | sha256sum -c --quiet - 2>/dev/null; then continue; fi
  mkdir -p "$(dirname "$out")"
  curl -fsSL --retry 3 -o "$out.part" "$url"
  echo "$sum  $out.part" | sha256sum -c --quiet - || { echo "checksum mismatch: $rel" >&2; rm -f "$out.part"; exit 1; }
  mv "$out.part" "$out"
done
echo "dtom models ready in $DEST"
