# Screenshot timings

Run `.venv\Scripts\python.exe tests/bench_fast.py` after a release build of
`native/fast`. The benchmark alternates the two implementations, discards four
warm-up rounds, and times 60 samples each. It prints a private Qt pattern window
outside the desktop and simulates the JPEG data returned by DevTools.

These measurements used an i7-8665U, a 1920 × 1080 display at 150% scaling,
and a 1440 × 810 output frame. Each cell gives **median / p95 in milliseconds**.
The rows overlap. For example, the last two include capture, resizing, blank
detection, encoding and Base64.

| Operation | Pillow and pywin32 | With acceleration |
|---|---:|---:|
| Bilinear resize | 15.971 / 17.954 | 9.088 / 10.105 |
| Click comparison | 6.279 / 6.716 | 5.242 / 5.741 |
| Settle thumbnail, candidate | 2.202 / 2.470 | 2.087 / 2.363 |
| Blank check, 64 × 36 | 5.280 / 5.463 | 0.949 / 1.020 |
| Blank check, 100 × 70 | 5.795 / 6.031 | 0.638 / 0.672 |
| Browser decode and resize | 26.714 / 28.316 | 19.551 / 21.042 |
| Browser through JPEG and Base64 | 31.702 / 32.694 | 24.010 / 25.299 |
| PrintWindow to RGB | 36.274 / 48.802 | 33.186 / 44.585 |
| PrintWindow, resize and blank check | 57.461 / 78.584 | 35.421 / 49.656 |
| Window through JPEG and Base64 | 69.425 / 89.559 | 48.033 / 66.413 |
| Window through PNG and Base64 | 88.464 / 115.407 | 65.080 / 85.510 |

| Reference operation | Median / p95 in ms |
|---|---:|
| Pack RGBX bytes | 5.431 / 6.914 |
| Score two 96 × 60 thumbnails | 0.036 / 0.037 |
| Browser JPEG decode | 10.153 / 11.307 |
| JPEG encode at quality 80 | 3.953 / 4.803 |
| Base64 and ASCII conversion of the JPEG | 0.704 / 0.843 |
| PNG encode | 33.917 / 50.495 |

Window capture uses a top-down bitmap and scales before copying the result to
Pillow. The browser and display paths use the same SIMD resize. Slight rounding
differences in RGB are expected. Click comparisons use fixed-point grayscale
signatures, falling back to Pillow where its filter order can differ.
Blank detection checks the first four reduced rows for enough variance to
rule out a blank frame, then checks the full frame when needed.

The settle thumbnail saved about 0.1 ms, so the settle gate stays in Pillow.
The codecs and Base64 implementation are unchanged. Live display capture was
excluded for privacy, so the display still uses ImageGrab. Use
`WINDFALL_PYTHON_FAST=1` to force the original paths.
