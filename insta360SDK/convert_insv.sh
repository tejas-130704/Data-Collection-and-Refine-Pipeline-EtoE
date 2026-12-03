#!/usr/bin/env bash
source "$(dirname "$0")/../script/common.sh"

BIN="./insta360SDK/testSDKDemo"
IN_DIR="./data/insv"
VIDEO_DIR="./data/videos/${SURVEY_DIR}"
DONE_DIR="./data/done_insv/${SURVEY_DIR}"
IGNORED_DIR="./data/ignored/insv/${SURVEY_DIR}"

[ -x "$BIN" ] || { echo "ERROR: converter not found or not executable: $BIN" >&2; exit 1; }
[ -d "$IN_DIR" ] || { echo "No input folder: $IN_DIR"; exit 0; }

shopt -s nullglob
files=("$IN_DIR"/*.insv)
[ ${#files[@]} -eq 0 ] && { echo "No .insv files found in $IN_DIR"; exit 0; }

# Convert into a temp folder so final folders are created only on success
TMP_DIR="$(mktemp -d ./data/.tmp_convert.XXXXXX)"
trap 'rm -rf "$TMP_DIR"' EXIT

ok=0; fail=0
for f in "${files[@]}"; do
  name="$(basename "$f" .insv)"
  tmp_mp4="${TMP_DIR}/${name}.mp4"
  echo "CONVERTING: $f"

  rm -f "$TMP_DIR"/*
  # Success = exit code 0 AND a non-empty mp4
  if "$BIN" -inputs "$f" -output "${TMP_DIR}/" && [ -s "$tmp_mp4" ]; then
    move_to "$tmp_mp4" "$VIDEO_DIR"
    move_to "$f" "$DONE_DIR"
    echo "OK: $name -> $VIDEO_DIR/"
    ok=$((ok + 1))
  else
    move_to "$f" "$IGNORED_DIR"
    echo "FAILED: $name -> $IGNORED_DIR/" >&2
    fail=$((fail + 1))
  fi
done

echo "Conversion summary (${SURVEY_DIR}): ${ok} ok, ${fail} failed"